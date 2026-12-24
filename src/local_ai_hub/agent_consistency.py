"""Deterministic, soft consistency checks for agent task context.

The guard deliberately keeps repository evidence separate from suggestions.  It
does not mutate task state, remove history, or treat model output as proof.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import math
import re
import sqlite3
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable, Mapping

from .agent_tasks import GoalContract
from .context_phases import ContextPhase
from .monotonic_deadline import current_resident_relevance_deadline
from .process_utils import canonical_root
from .repo_tools import RepositoryTools


_MAX_TEXT = 1200
_MAX_ITEMS = 64
_MAX_MEMORY_VALUE_ITEMS = 16
_MEMORY_RETENTION_SECONDS = 30 * 86400
_METRIC_KEYS = (
    "reuse_candidates",
    "reuse_accepted",
    "reuse_rejected",
    "warning_info",
    "warning_warning",
    "warning_boundary",
    "warning_high",
    "warning_critical",
    "unknown_claims",
    "contract_mismatches",
    "duplicate_context_reuse",
    "degraded_local_model_fallback",
)
_IDENTIFIER = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
_PUBLIC_SYMBOL = re.compile(r"^\+\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|const|let|type|interface)\s+([A-Za-z_]\w*)")
_DIFF_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_GOAL_DRIFT_SOURCE_SUFFIXES = frozenset({
    ".c", ".cc", ".cpp", ".cs", ".go", ".h", ".hpp", ".java", ".js",
    ".jsx", ".kt", ".mjs", ".php", ".py", ".pyi", ".rb", ".rs", ".ts", ".tsx",
})
_HTTP_ENDPOINT = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+([/A-Za-z0-9_{}:$.-]+)")
_HTTP_METHOD_NAMES = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
_OPENAPI_OPERATION_ID = re.compile(
    r"(?i)\boperation[_ ]?id\s*[:=]\s*[\"']?([A-Za-z_][A-Za-z0-9_.-]*)"
)
_DTO_TYPE_DECLARATION = re.compile(
    r"\b(?:type|interface|class|struct|record)\s+([A-Z][A-Za-z0-9_]*)\b"
)
_TYPE_REFERENCE = re.compile(r"\b[A-Z][A-Za-z0-9_]*\b")
_IMPORT_MODULE = re.compile(
    r"(?m)\bfrom\s+(?:[\"']([^\"']+)[\"']|([A-Za-z_][\w./]*))\s+import"
    r"|\bimport\s+(?:type\s+)?(?:[^;\n]*?\s+from\s*)?[\"']([^\"']+)[\"']"
)
_FIELD = re.compile(r"\b([A-Za-z_]\w*)\s*:\s*([A-Za-z_][\w<>\[\]| ]*)(?=[,;}\n]|$)")
_MEMORY_SECRET_RE = re.compile(r"(?i)\b(api[_-]?key|token|password|secret|credential)\s*([=:])\s*[^\s,;]+")
_MEMORY_AUTH_RE = re.compile(
    r"(?i)\b(authorization)\s*([=:])\s*(?:(bearer|basic)\s+)?[^\r\n]*"
    r"(?:\r?\n[ \t]+[^\r\n]*)*"
)
_MEMORY_PROMPT_RE = re.compile(r"(?is)\bprompt\s*([=:])\s*.*$")


def normalize_context_phase(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("phase must be a string")
    normalized = value.strip().lower()
    if not normalized:
        return ""
    try:
        return ContextPhase(normalized).value
    except ValueError as exc:
        accepted = ", ".join(item.value for item in ContextPhase)
        raise ValueError(f"phase must be one of: {accepted}") from exc


def _text(value: Any, limit: int = _MAX_TEXT) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        rendered = value.replace("\x00", "")
    else:
        try:
            rendered = str(value).replace("\x00", "")
        except Exception:
            rendered = "<unserializable>"
    rendered = rendered.replace("\x00", "")
    try:
        cap = max(0, int(limit))
    except Exception:
        cap = _MAX_TEXT
    return rendered[:cap]


def _tuple(value: Any, limit: int = _MAX_ITEMS, *, item_limit: int = 240) -> tuple[str, ...]:
    if isinstance(value, str):
        cleaned = _text(value, item_limit).strip()
        return (cleaned,) if cleaned else ()
    else:
        try:
            values = itertools.islice(iter(value), limit)
        except TypeError:
            values = ()
    output: list[str] = []
    for item in values:
        if item is not None:
            cleaned = _text(item, item_limit).strip()
            if cleaned:
                output.append(cleaned)
    return tuple(output[:limit])


def _repository_relative_path(root: str, value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} paths must be strings")
    raw = value.strip().replace("\\", "/")
    windows_path = PureWindowsPath(value.strip())
    project_rooted = raw.startswith("/") and not raw.startswith("//")
    if project_rooted:
        raw = raw[1:]
    if (
        not raw or len(raw) > 240 or not raw.isprintable() or raw.startswith("/")
        or (windows_path.is_absolute() and not project_rooted) or windows_path.drive
        or any(part == ".." for part in raw.split("/"))
    ):
        raise ValueError(f"{field} paths must be repository-relative")
    parts = [part for part in raw.split("/") if part not in {"", "."}]
    if not parts:
        raise ValueError(f"{field} paths must name a repository path")
    normalized = "/".join(parts)
    base = Path(root).expanduser().resolve(strict=False)
    current = base
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"{field} paths cannot traverse symlinks")
    try:
        current.resolve(strict=False).relative_to(base)
    except (OSError, ValueError) as exc:
        raise ValueError(f"{field} paths must remain inside the repository root") from exc
    return normalized


def _repository_relative_paths(root: str, value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ValueError(f"{field} must be a list of paths")
    result: list[str] = []
    seen: set[str] = set()
    for item in value[:64]:
        normalized = _repository_relative_path(root, item, field)
        if normalized.casefold() not in seen:
            result.append(normalized)
            seen.add(normalized.casefold())
    return tuple(result)


def _repository_relative_hints(root: str, value: Any) -> tuple[dict[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError("path_hints must be a list")
    result: list[dict[str, str]] = []
    allowed = {"path", "purpose", "scope", "evidence_id", "provenance", "repository_revision", "config_digest", "expires_at"}
    for hint in value[:64]:
        if not isinstance(hint, Mapping):
            raise ValueError("path_hints entries must be objects")
        if not isinstance(hint.get("path"), str):
            raise ValueError("path_hints entries require a string path")
        normalized = {"path": _repository_relative_path(root, hint["path"], "path_hints")}
        for key in allowed - {"path"}:
            item = hint.get(key)
            if item is None:
                continue
            if not isinstance(item, str):
                raise ValueError(f"path_hints.{key} must be a string")
            text = _text(item, 240).strip()
            if text:
                normalized[key] = text
        result.append(normalized)
    return tuple(result)


def _bounded_sequence(value: Any, limit: int = _MAX_ITEMS) -> tuple[Any, ...]:
    if value is None or isinstance(value, (str, bytes, Mapping)):
        return ()
    try:
        cap = max(0, int(limit))
        return tuple(itertools.islice(iter(value), cap))
    except Exception:
        return ()


def _safe_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"", "0", "false", "no", "off", "none", "null"}:
            return False
        if normalized in {"1", "true", "yes", "on"}:
            return True
    try:
        return bool(value)
    except Exception:
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except Exception:
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except Exception:
        return default


def _json_value(value: Any, depth: int = 0, seen: set[int] | None = None) -> Any:
    seen = seen if seen is not None else set()
    if depth > 3:
        return _text(value, 240)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else 0.0
    identity = id(value)
    if identity in seen:
        return "<cycle>"
    if isinstance(value, Mapping):
        seen.add(identity)
        output: dict[str, Any] = {}
        try:
            items = itertools.islice(value.items(), _MAX_ITEMS)
            for key, item in items:
                output[_text(key, 80)] = _json_value(item, depth + 1, seen)
        except Exception:
            pass
        seen.discard(identity)
        return output
    if isinstance(value, (tuple, list, set)):
        seen.add(identity)
        output: list[Any] = []
        try:
            for item in itertools.islice(iter(value), _MAX_ITEMS):
                output.append(_json_value(item, depth + 1, seen))
        except Exception:
            pass
        seen.discard(identity)
        return output
    return _text(value, 240)


def _normalise_authority_label(value: Any) -> str:
    raw = unicodedata.normalize("NFKC", _text(value, 240)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", raw).strip()


def _redact_memory_text(value: Any, limit: int = 240) -> str:
    text = _text(value, limit)
    text = _MEMORY_PROMPT_RE.sub(r"prompt\1[redacted]", text)
    # Authorization credentials can span several tokens (for example Digest).
    # Redact the header and continuations, retaining only a known scheme.
    # Running before generic secrets keeps already-redacted Bearer values stable.
    text = _MEMORY_AUTH_RE.sub(
        lambda match: f"{match[1]}{match[2]} "
        + (f"{match[3].title()} " if match[3] else "") + "[REDACTED]",
        text,
    )
    text = _MEMORY_SECRET_RE.sub(r"\1\2[redacted]", text)
    return text[: max(0, int(limit))]


def _is_local_model_evidence(item: Mapping[str, Any]) -> bool:
    labels = []
    for key in ("source", "provider", "provider_name", "model", "model_name"):
        if item.get(key) is not None:
            labels.append(_normalise_authority_label(item.get(key)))
    blocked = {"local", "model", "llm", "generated", "local model", "local model output", "local inference", "ollama"}
    model_family = ("qwen", "llama", "mistral", "gemma", "phi", "deepseek", "granite", "llm")
    for label in labels:
        compact = label.replace(" ", "")
        tokens = set(label.split())
        if label in blocked or tokens.intersection({"model", "llm", "generated", "ollama"}) or "ollama" in compact:
            return True
        if "local" in label and any(token in label for token in ("model", "inference", "llm", "ai")):
            return True
        if any(compact.startswith(prefix) for prefix in model_family):
            return True
    return False


def _memory_value(value: Any, depth: int = 0, seen: set[int] | None = None) -> Any:
    """Keep evidence memory compact and exclude source/prompt-shaped fields."""
    seen = seen if seen is not None else set()
    if depth > 2:
        return _text(value, 240)
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else 0.0
    if isinstance(value, str):
        return _text(value, 240)
    identity = id(value)
    if identity in seen:
        return "<cycle>"
    if isinstance(value, Mapping):
        seen.add(identity)
        output: dict[str, Any] = {}
        try:
            for key, item in itertools.islice(value.items(), _MAX_MEMORY_VALUE_ITEMS):
                name = _text(key, 80)
                lowered = name.casefold()
                if any(token in lowered for token in (
                    "raw", "source", "prompt", "output", "content", "text",
                    "chat", "transcript", "message", "conversation",
                )):
                    continue
                if any(token in lowered for token in ("reason", "claim", "stable_key")):
                    output[name] = _redact_memory_text(item)
                else:
                    output[name] = _memory_value(item, depth + 1, seen)
        finally:
            seen.discard(identity)
        return output
    if isinstance(value, (tuple, list, set, frozenset)):
        seen.add(identity)
        try:
            return [_memory_value(item, depth + 1, seen) for item in itertools.islice(iter(value), _MAX_MEMORY_VALUE_ITEMS)]
        finally:
            seen.discard(identity)
    return _text(value, 240)


@dataclass(frozen=True)
class ConsistencyRequest:
    root: str
    task_id: str = ""
    query: str = ""
    phase: str = ""
    focus: tuple[str, ...] = ()
    workspace: str = ""
    preload_profile: str = ""
    token_budget: int = 2400
    changed_paths: tuple[str, ...] = ()
    path_hints: tuple[dict[str, str], ...] = ()
    directory_hints: tuple[str, ...] = ()
    exclude_paths: tuple[str, ...] = ()
    force_include_paths: tuple[str, ...] = ()
    base: str = "HEAD"
    staged: bool = False
    memory_revision: str = ""
    session_id: str = ""
    project_config_digest: str = ""
    override_reason: str = ""
    approval: str | bool = ""
    enforce_guard: bool = True
    memory_revision_resolved: bool = False
    memory_revision_unavailable: bool = False

    def __post_init__(self) -> None:
        if type(self.root) is not str or not self.root.strip() or "\x00" in self.root or len(self.root) > 400:
            raise ValueError("root must be a nonempty string without null bytes, at most 400 characters")
        object.__setattr__(self, "task_id", _text(self.task_id, 160))
        object.__setattr__(self, "query", _text(self.query, 800))
        object.__setattr__(self, "phase", normalize_context_phase(self.phase))
        object.__setattr__(self, "focus", _tuple(self.focus, 16, item_limit=512))
        object.__setattr__(self, "workspace", _text(self.workspace, 160))
        object.__setattr__(self, "preload_profile", _text(self.preload_profile, 120))
        object.__setattr__(self, "token_budget", max(128, min(_safe_int(self.token_budget, 2400), 20000)))
        object.__setattr__(self, "changed_paths", _tuple(self.changed_paths, 64))
        object.__setattr__(self, "path_hints", _repository_relative_hints(self.root, self.path_hints))
        object.__setattr__(self, "directory_hints", _repository_relative_paths(self.root, self.directory_hints, "directory_hints"))
        object.__setattr__(self, "exclude_paths", _repository_relative_paths(self.root, self.exclude_paths, "exclude_paths"))
        object.__setattr__(self, "force_include_paths", _repository_relative_paths(self.root, self.force_include_paths, "force_include_paths"))
        object.__setattr__(self, "base", _text(self.base, 160) or "HEAD")
        object.__setattr__(self, "staged", _safe_bool(self.staged))
        object.__setattr__(self, "memory_revision", _text(self.memory_revision, 200))
        object.__setattr__(self, "session_id", _text(self.session_id, 160))
        digest = self.project_config_digest if isinstance(self.project_config_digest, str) else ""
        digest = digest.strip().lower()
        if digest and (
            len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)
        ):
            digest = ""
        object.__setattr__(self, "project_config_digest", digest)
        object.__setattr__(self, "override_reason", _text(self.override_reason, 500))
        if type(self.enforce_guard) is not bool:
            raise ValueError("enforce_guard must be boolean")
        if type(self.memory_revision_resolved) is not bool or type(self.memory_revision_unavailable) is not bool:
            raise ValueError("memory revision state must be boolean")
        if self.memory_revision_unavailable and not self.memory_revision_resolved:
            raise ValueError("unavailable memory revision must have been resolved")
        if not isinstance(self.approval, bool):
            object.__setattr__(self, "approval", _text(self.approval, 240))

    def has_changed_paths(self) -> bool:
        return bool(self.changed_paths)

    def has_override(self) -> bool:
        return bool(self.override_reason.strip())

    def is_approved(self) -> bool:
        return self.approval is True or (isinstance(self.approval, str) and bool(self.approval.strip()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root, "task_id": self.task_id, "query": self.query,
            "phase": self.phase, "focus": list(self.focus), "workspace": self.workspace,
            "preload_profile": self.preload_profile, "token_budget": self.token_budget,
            "changed_paths": list(self.changed_paths), "path_hints": list(self.path_hints),
            "directory_hints": list(self.directory_hints),
            "exclude_paths": list(self.exclude_paths), "force_include_paths": list(self.force_include_paths),
            "base": self.base, "staged": self.staged,
            "memory_revision": self.memory_revision, "session_id": self.session_id,
            "project_config_digest": self.project_config_digest,
            "override_reason": self.override_reason, "approval": self.approval,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ConsistencyRequest:
        if not isinstance(data, Mapping):
            raise TypeError("consistency request data must be a mapping")
        if "tenant" in data or "tenant_key" in data:
            raise ValueError("retired consistency request identity field")
        return cls(
            root=data.get("root", ""),
            task_id=data.get("task_id", ""),
            query=data.get("query", ""),
            phase=data.get("phase", ""),
            focus=data.get("focus", ()),
            workspace=data.get("workspace", ""),
            preload_profile=data.get("preload_profile", ""),
            token_budget=data.get("token_budget", 2400),
            changed_paths=data.get("changed_paths", ()),
            path_hints=data.get("path_hints", ()),
            directory_hints=data.get("directory_hints", ()),
            exclude_paths=data.get("exclude_paths", ()),
            force_include_paths=data.get("force_include_paths", ()),
            base=data.get("base", "HEAD"),
            staged=data.get("staged", False),
            memory_revision=data.get("memory_revision", ""),
            session_id=data.get("session_id", ""),
            project_config_digest=data.get("project_config_digest", ""),
            override_reason=data.get("override_reason", ""),
            approval=data.get("approval", ""),
        )


@dataclass(frozen=True)
class ReuseCandidate:
    candidate_id: str
    kind: str
    path: str
    symbol: str = ""
    line: int = 0
    score: float = 0.0
    reason: str = ""
    evidence_ids: tuple[str, ...] = ()
    suitable: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidate_id", _text(self.candidate_id, 160))
        object.__setattr__(self, "kind", _text(self.kind, 80))
        object.__setattr__(self, "path", _text(self.path, 400))
        object.__setattr__(self, "symbol", _text(self.symbol, 160))
        object.__setattr__(self, "line", max(0, _safe_int(self.line)))
        object.__setattr__(self, "score", round(_safe_float(self.score), 3))
        object.__setattr__(self, "reason", _text(self.reason, 400))
        object.__setattr__(self, "evidence_ids", _tuple(self.evidence_ids))
        object.__setattr__(self, "suitable", _safe_bool(self.suitable, True))

    def has_evidence(self) -> bool:
        return bool(self.evidence_ids)

    def to_dict(self) -> dict[str, Any]:
        return _json_value({
            "candidate_id": self.candidate_id, "kind": self.kind, "path": self.path,
            "symbol": self.symbol, "line": self.line, "score": self.score,
            "reason": self.reason, "evidence_ids": list(self.evidence_ids), "suitable": self.suitable,
        })

    @classmethod
    def from_dict(cls, data: Any) -> ReuseCandidate:
        if not isinstance(data, Mapping):
            return cls(candidate_id="", kind="", path="")
        return cls(
            candidate_id=data.get("candidate_id", ""),
            kind=data.get("kind", ""),
            path=data.get("path", ""),
            symbol=data.get("symbol", ""),
            line=data.get("line", 0),
            score=data.get("score", 0.0),
            reason=data.get("reason", ""),
            evidence_ids=data.get("evidence_ids", ()),
            suitable=data.get("suitable", True),
        )


@dataclass(frozen=True)
class ContractMapping:
    kind: str
    endpoint: str = ""
    backend_path: str = ""
    frontend_path: str = ""
    backend_symbol: str = ""
    frontend_symbol: str = ""
    backend_fields: tuple[str, ...] = ()
    frontend_fields: tuple[str, ...] = ()
    backend_error_identifiers: tuple[str, ...] = ()
    frontend_error_identifiers: tuple[str, ...] = ()
    loading_state: str = ""
    empty_state: str = ""
    error_state: str = ""
    test_paths: tuple[str, ...] = ()
    status: str = "matched"
    evidence_ids: tuple[str, ...] = ()
    mismatches: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("kind", "endpoint", "backend_path", "frontend_path", "backend_symbol", "frontend_symbol", "loading_state", "empty_state", "error_state", "status"):
            object.__setattr__(self, name, _text(getattr(self, name), 240))
        for name in ("backend_fields", "frontend_fields", "backend_error_identifiers", "frontend_error_identifiers", "test_paths", "evidence_ids", "mismatches"):
            object.__setattr__(self, name, _tuple(getattr(self, name)))

    def is_matched(self) -> bool:
        return self.status == "matched" and not self.mismatches

    def has_mismatches(self) -> bool:
        return self.status == "mismatch" or bool(self.mismatches)

    def to_dict(self) -> dict[str, Any]:
        return _json_value({name: value for name, value in {
            "kind": self.kind, "endpoint": self.endpoint, "backend_path": self.backend_path,
            "frontend_path": self.frontend_path, "backend_symbol": self.backend_symbol,
            "frontend_symbol": self.frontend_symbol, "backend_fields": self.backend_fields,
            "frontend_fields": self.frontend_fields, "backend_error_identifiers": self.backend_error_identifiers,
            "frontend_error_identifiers": self.frontend_error_identifiers, "loading_state": self.loading_state,
            "empty_state": self.empty_state, "error_state": self.error_state, "test_paths": self.test_paths,
            "status": self.status, "evidence_ids": self.evidence_ids, "mismatches": self.mismatches,
        }.items()})

    @classmethod
    def from_dict(cls, data: Any) -> ContractMapping:
        if not isinstance(data, Mapping):
            return cls(kind="")
        return cls(
            kind=data.get("kind", ""),
            endpoint=data.get("endpoint", ""),
            backend_path=data.get("backend_path", ""),
            frontend_path=data.get("frontend_path", ""),
            backend_symbol=data.get("backend_symbol", ""),
            frontend_symbol=data.get("frontend_symbol", ""),
            backend_fields=data.get("backend_fields", ()),
            frontend_fields=data.get("frontend_fields", ()),
            backend_error_identifiers=data.get("backend_error_identifiers", ()),
            frontend_error_identifiers=data.get("frontend_error_identifiers", ()),
            loading_state=data.get("loading_state", ""),
            empty_state=data.get("empty_state", ""),
            error_state=data.get("error_state", ""),
            test_paths=data.get("test_paths", ()),
            status=data.get("status", "matched"),
            evidence_ids=data.get("evidence_ids", ()),
            mismatches=data.get("mismatches", ()),
        )


@dataclass(frozen=True)
class GuardWarning:
    severity: str
    code: str = ""
    message: str = ""
    evidence_ids: tuple[str, ...] = ()
    affected_paths: tuple[str, ...] = ()
    recommended_action: str = ""
    requires_approval: bool = False
    kind: str = ""
    criterion: str = ""

    def __post_init__(self) -> None:
        code = _text(self.code or self.kind, 100)
        object.__setattr__(self, "severity", _text(self.severity, 40))
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "kind", _text(self.kind or code, 100))
        object.__setattr__(self, "message", _text(self.message, _MAX_TEXT))
        object.__setattr__(self, "evidence_ids", _tuple(self.evidence_ids))
        object.__setattr__(self, "affected_paths", _tuple(self.affected_paths))
        object.__setattr__(self, "recommended_action", _text(self.recommended_action, 500))
        object.__setattr__(self, "requires_approval", _safe_bool(self.requires_approval))
        object.__setattr__(self, "criterion", _text(self.criterion, 512))

    def is_blocking(self) -> bool:
        return self.requires_approval or self.severity in {"boundary", "high", "critical"}

    def has_evidence(self) -> bool:
        return bool(self.evidence_ids)

    def to_dict(self) -> dict[str, Any]:
        value = {
            "severity": self.severity, "code": self.code, "kind": self.kind, "message": self.message,
            "evidence_ids": list(self.evidence_ids), "affected_paths": list(self.affected_paths),
            "recommended_action": self.recommended_action, "requires_approval": self.requires_approval,
        }
        if self.criterion:
            value["criterion"] = self.criterion
        return _json_value(value)

    @classmethod
    def from_dict(cls, data: Any) -> GuardWarning:
        if not isinstance(data, Mapping):
            return cls(severity="")
        return cls(
            severity=data.get("severity", ""),
            code=data.get("code", ""),
            message=data.get("message", ""),
            evidence_ids=data.get("evidence_ids", ()),
            affected_paths=data.get("affected_paths", ()),
            recommended_action=data.get("recommended_action", ""),
            requires_approval=data.get("requires_approval", False),
            kind=data.get("kind", ""),
        )


@dataclass(frozen=True)
class AdaptiveContextPack:
    contract: GoalContract | None = None
    reuse_candidates: tuple[ReuseCandidate, ...] = ()
    mappings: tuple[ContractMapping, ...] = ()
    warnings: tuple[GuardWarning, ...] = ()
    evidence: tuple[dict[str, Any], ...] = ()
    repo_revision: str = ""
    changed_paths: tuple[str, ...] = ()
    stale: bool = False
    context_id: str = ""
    phase: str = ""
    focus: tuple[str, ...] = ()
    preload_profile: str = ""
    memory_revision: str = ""
    model_warnings: tuple[GuardWarning, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "reuse_candidates", _bounded_sequence(self.reuse_candidates))
        object.__setattr__(self, "mappings", _bounded_sequence(self.mappings))
        object.__setattr__(self, "warnings", _bounded_sequence(self.warnings))
        object.__setattr__(self, "evidence", _bounded_sequence(self.evidence))
        object.__setattr__(self, "repo_revision", _text(self.repo_revision, 200))
        object.__setattr__(self, "changed_paths", _tuple(self.changed_paths, 64))
        object.__setattr__(self, "stale", _safe_bool(self.stale))
        object.__setattr__(self, "context_id", _text(self.context_id, 200))
        object.__setattr__(self, "phase", _text(self.phase, 80))
        object.__setattr__(self, "focus", _tuple(self.focus, 16))
        object.__setattr__(self, "preload_profile", _text(self.preload_profile, 120))
        object.__setattr__(self, "memory_revision", _text(self.memory_revision, 200))
        object.__setattr__(self, "model_warnings", _bounded_sequence(self.model_warnings))

    def has_warnings(self) -> bool:
        return bool(self.warnings or self.model_warnings)

    def has_reuse_candidates(self) -> bool:
        return bool(self.reuse_candidates)

    def warning_count(self) -> int:
        return len(self.warnings) + len(self.model_warnings)

    def to_dict(self) -> dict[str, Any]:
        try:
            contract = self.contract.to_dict() if self.contract else None
        except Exception:
            contract = {"goal": "<unserializable>"}
        def nested(value: Any) -> Any:
            try:
                converter = getattr(value, "to_dict", None)
                return converter() if callable(converter) else value
            except Exception:
                return "<unserializable>"

        return _json_value({
            "contract": contract,
            "reuse_candidates": [nested(item) for item in self.reuse_candidates[:_MAX_ITEMS]],
            "mappings": [nested(item) for item in self.mappings[:_MAX_ITEMS]],
            "warnings": [nested(item) for item in self.warnings[:_MAX_ITEMS]],
            "evidence": [_json_value(item) for item in self.evidence[:_MAX_ITEMS]],
            "repo_revision": _text(self.repo_revision, 200), "changed_paths": list(_tuple(self.changed_paths)),
            "stale": bool(self.stale), "context_id": _text(self.context_id, 200),
            "phase": _text(self.phase, 80), "focus": list(_tuple(self.focus, 16)),
            "preload_profile": _text(self.preload_profile, 120),
            "memory_revision": _text(self.memory_revision, 200),
            "model_warnings": [nested(item) for item in self.model_warnings[:_MAX_ITEMS]],
        })

    @classmethod
    def from_dict(cls, data: Any) -> AdaptiveContextPack:
        if not isinstance(data, Mapping):
            return cls()
        contract_data = data.get("contract")
        contract = None
        if isinstance(contract_data, Mapping):
            try:
                contract = GoalContract.from_dict(contract_data)
            except Exception:
                contract = None
        elif isinstance(contract_data, GoalContract):
            contract = contract_data

        def _make_candidates(items: Any) -> tuple[ReuseCandidate, ...]:
            if not isinstance(items, (list, tuple)):
                return ()
            res = []
            for item in items:
                if isinstance(item, ReuseCandidate):
                    res.append(item)
                elif isinstance(item, Mapping):
                    res.append(ReuseCandidate.from_dict(item))
            return tuple(res)

        def _make_mappings(items: Any) -> tuple[ContractMapping, ...]:
            if not isinstance(items, (list, tuple)):
                return ()
            res = []
            for item in items:
                if isinstance(item, ContractMapping):
                    res.append(item)
                elif isinstance(item, Mapping):
                    res.append(ContractMapping.from_dict(item))
            return tuple(res)

        def _make_warnings(items: Any) -> tuple[GuardWarning, ...]:
            if not isinstance(items, (list, tuple)):
                return ()
            res = []
            for item in items:
                if isinstance(item, GuardWarning):
                    res.append(item)
                elif isinstance(item, Mapping):
                    res.append(GuardWarning.from_dict(item))
            return tuple(res)

        return cls(
            contract=contract,
            reuse_candidates=_make_candidates(data.get("reuse_candidates")),
            mappings=_make_mappings(data.get("mappings")),
            warnings=_make_warnings(data.get("warnings")),
            evidence=_bounded_sequence(data.get("evidence", ())),
            repo_revision=data.get("repo_revision", ""),
            changed_paths=_tuple(data.get("changed_paths", ())),
            stale=data.get("stale", False),
            context_id=data.get("context_id", ""),
            phase=data.get("phase", ""),
            focus=_tuple(data.get("focus", ())),
            preload_profile=data.get("preload_profile", ""),
            memory_revision=data.get("memory_revision", ""),
            model_warnings=_make_warnings(data.get("model_warnings")),
        )


class AgentConsistencyGuard:
    """Compose bounded repository evidence into soft consistency findings."""

    def __init__(self, repository_tools: RepositoryTools | Mapping[str, Any] | None = None, *, task_store: Any = None, memory_store: Any = None, verification_store: Any = None, code_index: Any = None, max_candidates: int = 24) -> None:
        if isinstance(repository_tools, Mapping):
            repository_tools = RepositoryTools(dict(repository_tools))
        self.repository_tools = repository_tools or RepositoryTools({})
        self.task_store = task_store
        self.memory_store = memory_store
        self.verification_store = verification_store
        self.code_index = code_index
        self.max_candidates = max(1, min(_safe_int(max_candidates, 24), 64))
        self._metrics_lock = threading.RLock()
        self._metrics = {key: 0 for key in _METRIC_KEYS}

    @staticmethod
    def _request_from_metadata(
        request: ConsistencyRequest | Mapping[str, Any] | None,
        *,
        root: str = "",
        task_id: str = "",
        phase: str = "",
        changed_paths: Iterable[str] = (),
    ) -> ConsistencyRequest | None:
        if isinstance(request, ConsistencyRequest):
            return request
        if isinstance(request, Mapping):
            try:
                return ConsistencyRequest(**dict(request))
            except Exception:
                return None
        normalized_paths = _tuple(changed_paths, 64)
        if root or task_id or phase or normalized_paths:
            return ConsistencyRequest(root=root, task_id=task_id, phase=phase, changed_paths=normalized_paths)
        return None

    def _revision(self, request: ConsistencyRequest | None, explicit: str = "") -> str:
        if explicit:
            return _text(explicit, 200)
        if request is not None and request.memory_revision:
            return _text(request.memory_revision, 200)
        if request is not None:
            try:
                return _text(self.repository_tools.git_snapshot(request.root).revision, 200)
            except Exception:
                pass
        return ""

    @staticmethod
    def _memory_store_enabled(store: Any) -> bool:
        if store is None or not callable(getattr(store, "record", None)):
            return False
        state_store = getattr(store, "state_store", None)
        return getattr(store, "enabled", True) is not False and getattr(state_store, "enabled", True) is not False

    def _record_memory(
        self,
        kind: Any,
        request: ConsistencyRequest | Mapping[str, Any] | None,
        *,
        stable_key: str,
        value: Any,
        evidence_ids: Iterable[str] = (),
        repository_revision: str = "",
        revision_resolved: bool = False,
        path_refs: Iterable[str] = (),
        symbol_refs: Iterable[str] = (),
        related_task: str = "",
        confidence: float = 1.0,
        retention_seconds: float | None = None,
        actor: str = "consistency_guard",
        root: str = "",
        task_id: str = "",
        phase: str = "",
    ) -> Any:
        store = self.memory_store
        if not self._memory_store_enabled(store):
            return None
        if isinstance(request, Mapping) and ("tenant" in request or "tenant_key" in request):
            return None
        request_obj = self._request_from_metadata(request, root=root, task_id=task_id, phase=phase, changed_paths=path_refs)
        revision = repository_revision if revision_resolved else self._revision(request_obj, repository_revision)
        try:
            from .agent_identity import AgentScope
            from .agent_memory import MemoryKind, MemoryRecord, MemoryStatus

            memory_kind = kind if isinstance(kind, MemoryKind) else MemoryKind(str(kind).lower())
            bounded_evidence = tuple(dict.fromkeys(_text(item, 200) for item in _tuple(evidence_ids, 24) if _text(item, 200)))[:24]
            bounded_paths = tuple(dict.fromkeys(_text(item, 240) for item in _tuple(path_refs, 24) if _text(item, 240)))[:24]
            bounded_symbols = tuple(dict.fromkeys(_text(item, 200) for item in _tuple(symbol_refs, 24) if _text(item, 200)))[:24]
            task = _text(related_task or (request_obj.task_id if request_obj else ""), 160)
            repository_root = canonical_root(request_obj.root if request_obj else root) if (request_obj and request_obj.root) or root else ""
            if not repository_root:
                return None
            if not task:
                return None
            root_token = hashlib.sha256(repository_root.encode("utf-8", "replace")).hexdigest()[:16]
            stable = _redact_memory_text(stable_key, 240) or hashlib.sha256(
                json.dumps(_memory_value(value), sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()[:16]
            revision_token = revision or "unrevisioned"
            record_key = f"consistency:{memory_kind.value}:{root_token}:{stable}:{revision_token}"
            now = time.time()
            retention = float(_MEMORY_RETENTION_SECONDS) if retention_seconds is None else max(1.0, _safe_float(retention_seconds, float(_MEMORY_RETENTION_SECONDS)))
            expires_at = now + min(retention, float(_MEMORY_RETENTION_SECONDS))
            provenance = {
                "root": repository_root[:400],
                "task_id": task,
                "guard": "agent_consistency",
                "phase": _text(request_obj.phase if request_obj else phase, 80),
                "stable_key": stable,
            }
            approved_decision = (
                memory_kind is MemoryKind.DECISION
                and isinstance(value, Mapping)
                and value.get("approved") is True
            )
            record = MemoryRecord.create(
                kind=memory_kind,
                scope=AgentScope.TASK,
                scope_id=task,
                key=record_key,
                value=_memory_value(value),
                confidence=max(0.0, min(1.0, _safe_float(confidence, 1.0))),
                status=MemoryStatus.CONFIRMED if approved_decision else MemoryStatus.CANDIDATE,
                source="consistency_guard",
                evidence_ids=bounded_evidence,
                provenance=provenance,
                expires_at=expires_at,
                repository_revision=revision,
                path_refs=bounded_paths,
                symbol_refs=bounded_symbols,
                related_task=task or None,
            )
            idempotency_key = f"{record_key}:{revision_token}"
            return store.record(record, actor=actor, idempotency_key=idempotency_key)
        except (OSError, ValueError, TypeError, RuntimeError, sqlite3.DatabaseError) as exc:
            logging.getLogger(__name__).warning(
                "Consistency memory persistence unavailable (%s)", type(exc).__name__,
            )
            return None
        except Exception as exc:
            logging.getLogger(__name__).error(
                "Unexpected consistency memory persistence failure (%s)", type(exc).__name__,
            )
            return None

    def record_finding(
        self,
        request: ConsistencyRequest | Mapping[str, Any] | None = None,
        finding: Any = None,
        *,
        evidence_ids: Iterable[str] = (),
        repository_revision: str = "",
        path_refs: Iterable[str] = (),
        symbol_refs: Iterable[str] = (),
        related_task: str = "",
        confidence: float = 1.0,
        stable_key: str = "",
        retention_seconds: float | None = None,
        root: str = "",
        task_id: str = "",
        phase: str = "",
    ) -> Any:
        if not isinstance(request, (ConsistencyRequest, Mapping)) and finding is None:
            finding, request = request, None
        evidence_ids = _tuple(evidence_ids, 24)
        path_refs = _tuple(path_refs, 24)
        symbol_refs = _tuple(symbol_refs, 24)
        evidence_token = ":".join(_text(item, 120) for item in evidence_ids if item)
        refs_token = ":".join((*(_text(item, 160) for item in path_refs if item), *(_text(item, 160) for item in symbol_refs if item)))
        stable = stable_key or _text((finding.get("stable_key") or finding.get("code") or finding.get("kind")) if isinstance(finding, Mapping) else "", 160)
        stable = stable or (f"evidence:{evidence_token}:{refs_token}" if evidence_token or refs_token else _text(finding, 160))
        return self._record_memory(
            "finding", request, stable_key=stable or "finding", value=finding or {}, evidence_ids=evidence_ids,
            repository_revision=repository_revision, path_refs=path_refs, symbol_refs=symbol_refs,
            related_task=related_task, confidence=confidence, retention_seconds=retention_seconds,
            root=root, task_id=task_id, phase=phase,
        )

    def record_reuse_decision(
        self,
        request: ConsistencyRequest | Mapping[str, Any] | None = None,
        *,
        candidate_id: str = "",
        decision: str = "",
        reason: str = "",
        evidence_ids: Iterable[str] = (),
        repository_revision: str = "",
        path_refs: Iterable[str] = (),
        symbol_refs: Iterable[str] = (),
        confidence: float = 1.0,
        stable_key: str = "",
        root: str = "",
        task_id: str = "",
        phase: str = "",
    ) -> Any:
        normalized = _text(decision, 80).casefold()
        self.record_metric("reuse_accepted" if normalized in {"accept", "accepted", "reuse", "used"} else "reuse_rejected" if normalized in {"reject", "rejected", "new"} else "reuse_candidates")
        return self._record_memory(
            "reusable_candidate", request,
            stable_key=stable_key or candidate_id or "reuse-decision",
            value={"candidate_id": _text(candidate_id, 160), "decision": normalized, "reason": _text(reason, 240)},
            evidence_ids=evidence_ids, repository_revision=repository_revision, path_refs=path_refs,
            symbol_refs=symbol_refs, confidence=confidence, root=root, task_id=task_id, phase=phase,
        )

    def record_decision(
        self,
        request: ConsistencyRequest | Mapping[str, Any] | None = None,
        *,
        decision: str = "",
        reason: str = "",
        approved: bool = False,
        evidence_ids: Iterable[str] = (),
        repository_revision: str = "",
        path_refs: Iterable[str] = (),
        confidence: float = 1.0,
        stable_key: str = "",
        root: str = "",
        task_id: str = "",
        phase: str = "",
    ) -> Any:
        if type(approved) is not bool:
            raise ValueError("approved must be a boolean")
        return self._record_memory(
            "decision", request,
            stable_key=stable_key or decision or "decision",
            value={"decision": _text(decision, 120), "approved": approved, "reason": _text(reason, 240)},
            evidence_ids=evidence_ids, repository_revision=repository_revision, path_refs=path_refs,
            confidence=confidence, root=root, task_id=task_id, phase=phase,
        )

    def record_rejected_approach(
        self,
        request: ConsistencyRequest | Mapping[str, Any] | None = None,
        *,
        approach: str = "",
        reason: str = "",
        evidence_ids: Iterable[str] = (),
        repository_revision: str = "",
        path_refs: Iterable[str] = (),
        symbol_refs: Iterable[str] = (),
        confidence: float = 1.0,
        stable_key: str = "",
        root: str = "",
        task_id: str = "",
        phase: str = "",
    ) -> Any:
        return self._record_memory(
            "rejected_approach", request,
            stable_key=stable_key or approach or "rejected-approach",
            value={"approach": _text(approach, 160), "reason": _text(reason, 240)},
            evidence_ids=evidence_ids, repository_revision=repository_revision, path_refs=path_refs,
            symbol_refs=symbol_refs, confidence=confidence, root=root, task_id=task_id, phase=phase,
        )

    def record_unknown(
        self,
        request: ConsistencyRequest | Mapping[str, Any] | None = None,
        *,
        claim: str = "",
        evidence_ids: Iterable[str] = (),
        repository_revision: str = "",
        path_refs: Iterable[str] = (),
        confidence: float = 0.0,
        stable_key: str = "",
        root: str = "",
        task_id: str = "",
        phase: str = "",
    ) -> Any:
        self.record_metric("unknown_claims")
        return self._record_memory(
            "unknown", request,
            stable_key=stable_key or claim or "unknown-claim",
            value={"claim": _text(claim, 240), "status": "unsupported"},
            evidence_ids=evidence_ids, repository_revision=repository_revision, path_refs=path_refs,
            confidence=confidence, root=root, task_id=task_id, phase=phase,
        )

    def record_validation(
        self,
        request: ConsistencyRequest | Mapping[str, Any] | None = None,
        *,
        criterion: str = "",
        passed: bool = True,
        verifier: Any | None = None,
        evidence_ids: Iterable[str] = (),
        command_id: str = "",
        repository_revision: str = "",
        path_refs: Iterable[str] = (),
        confidence: float = 1.0,
        stable_key: str = "",
        root: str = "",
        task_id: str = "",
        phase: str = "",
        details: Mapping[str, Any] | None = None,
    ) -> Any:
        evidence_ids = _tuple(evidence_ids, 24)
        if verifier is not None:
            try:
                passed = bool(verifier())
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "validation verifier failed (%s)", type(exc).__name__
                )
                passed = False
        path_refs = _tuple(path_refs, 24)
        request_obj = self._request_from_metadata(request, root=root, task_id=task_id, phase=phase, changed_paths=path_refs)
        should_record_receipt = (
            request_obj is not None
            and bool(request_obj.task_id)
            and self.verification_store is not None
            and callable(getattr(self.verification_store, "record", None))
        )
        command_id = _text(command_id, 200)
        if should_record_receipt:
            from .agent_verification import VerificationReceipt
            receipt = VerificationReceipt.create(
                request_obj.task_id, _text(criterion, 200), passed=passed,
                evidence_id=next(iter(evidence_ids), ""), command_id=command_id,
                repository_revision=self._revision(request_obj, repository_revision),
                evidence_type="test" if verifier is not None else "source_review",
                details={"kind": "consistency_validation"},
            )
            self.verification_store.record(receipt)
        saved = self._record_memory(
            "validation", request_obj,
            stable_key=stable_key or criterion or "validation",
            value={"criterion": _text(criterion, 200), "passed": bool(passed), "details": _memory_value(details or {})},
            evidence_ids=evidence_ids, repository_revision=repository_revision, path_refs=path_refs,
            confidence=confidence, root=root, task_id=task_id, phase=phase,
        )
        return saved

    def record_metric(self, category: str, amount: int = 1, *, severity: str = "") -> int:
        key = _text(category, 80).casefold()
        if key == "warning":
            level = _text(severity, 40).casefold() or "warning"
            if level == "high-risk":
                level = "high"
            key = f"warning_{level}" if level in {"info", "warning", "boundary", "high", "critical"} else "warning_warning"
        if key not in _METRIC_KEYS:
            return 0
        increment = max(0, min(_safe_int(amount, 0), 100000))
        with self._metrics_lock:
            self._metrics[key] += increment
            return self._metrics[key]

    def reset_metrics(self) -> None:
        with self._metrics_lock:
            for key in _METRIC_KEYS:
                self._metrics[key] = 0

    def metrics_snapshot(self) -> dict[str, int]:
        with self._metrics_lock:
            return {key: int(self._metrics[key]) for key in _METRIC_KEYS}

    @property
    def metrics(self) -> dict[str, int]:
        return self.metrics_snapshot()

    get_metrics = metrics_snapshot

    def build_contract(self, request: ConsistencyRequest) -> GoalContract:
        if self.task_store is not None and request.task_id:
            getter = getattr(self.task_store, "get", None) or getattr(self.task_store, "get_task", None)
            if not callable(getter):
                raise ValueError("bound task contract cannot be loaded")
            try:
                state = getter(request.task_id)
            except Exception as exc:
                raise ValueError("bound task contract cannot be loaded") from exc
            contract = state.get("contract") if isinstance(state, Mapping) else getattr(state, "contract", None)
            if isinstance(contract, GoalContract):
                return contract
            if not isinstance(contract, Mapping):
                raise ValueError("bound task contract is unavailable")
            if set(contract) != set(GoalContract.__dataclass_fields__):
                raise ValueError("bound task contract is not canonical")
            try:
                return GoalContract.from_dict(contract)
            except ValueError as exc:
                raise ValueError("bound task contract is not canonical") from exc
        # Guarded context can be requested for a lifecycle phase before a
        # durable task exists.  Keep that request valid without inventing
        # repository facts; derive a bounded synthetic goal from caller intent.
        goal = _text(request.query, 800).strip()
        if not goal:
            focus = ", ".join(_text(item, 120).strip() for item in request.focus if _text(item, 120).strip())
            goal = focus or f"Repository context: {_text(request.phase, 80).strip() or 'unspecified phase'}"
        return GoalContract(goal=goal, scope="task")

    @staticmethod
    def _evidence_id(item: Mapping[str, Any]) -> str:
        explicit = item.get("evidence_id") or item.get("id")
        if explicit:
            return _text(explicit, 200)
        raw = _text(item.get("raw") or item.get("text"), 1600)
        path = _text(item.get("path"), 400)
        return "ev-" + hashlib.sha256(f"{path}\n{raw}".encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _synthetic_claim_evidence_id(claim: str, requested_ids: tuple[str, ...], inspected_ids: tuple[str, ...]) -> str:
        payload = "\0".join((_text(claim, 400), *sorted(requested_ids), *sorted(inspected_ids)))
        return "synthetic-claim-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _synthetic_drift_evidence_id(request: ConsistencyRequest, paths: tuple[str, ...], revision: str, diff_fingerprint: str) -> str:
        payload = "\0".join((request.task_id, request.phase, request.base, str(request.staged), _text(revision, 200), _text(diff_fingerprint, 200), *sorted(paths)))
        return "synthetic-drift-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _synthetic_decision_evidence_id(request: ConsistencyRequest, candidate_id: str, action: str, context_ids: tuple[str, ...], revision: str) -> str:
        payload = "\0".join((request.task_id, _text(candidate_id, 200), _text(action, 80), _text(revision, 200), *sorted(context_ids)))
        return "synthetic-decision-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _raw(item: Mapping[str, Any]) -> str:
        return _text(item.get("raw") or item.get("text") or item.get("content"), 5000)

    def structured_evidence(self, evidence: Iterable[Mapping[str, Any]] | Mapping[str, Any], *, limit: int = 24) -> tuple[dict[str, Any], ...]:
        """Project deterministic evidence to metadata safe for local-model input."""
        if isinstance(evidence, Mapping):
            evidence = evidence.get("evidence") or evidence.get("results") or ()
        projected: list[dict[str, Any]] = []
        for item in _bounded_sequence(evidence, min(max(1, int(limit)), _MAX_ITEMS)):
            if not isinstance(item, Mapping) or _is_local_model_evidence(item):
                continue
            evidence_id = self._evidence_id(item)
            row: dict[str, Any] = {
                "evidence_id": evidence_id,
                "authority": "deterministic",
                "path": _text(item.get("path"), 240),
                "start_line": max(0, _safe_int(item.get("start_line"))),
                "end_line": max(0, _safe_int(item.get("end_line"))),
            }
            for key in ("kind", "source_kind", "repository_revision", "revision"):
                value = _text(item.get(key), 200)
                if value:
                    row[key] = value
            if item.get("semantic") is True:
                row["semantic"] = True
            projected.append(row)
        return tuple(projected[: min(max(1, int(limit)), _MAX_ITEMS)])

    def postprocess_model_claims(
        self,
        evidence: Iterable[Mapping[str, Any]] | Mapping[str, Any],
        claims: Iterable[Any],
        request: ConsistencyRequest | None = None,
    ) -> dict[str, Any]:
        """Keep only claims backed by current deterministic evidence IDs."""
        if isinstance(evidence, Mapping):
            evidence = evidence.get("evidence") or evidence.get("results") or ()
        bounded_evidence = _bounded_sequence(evidence, _MAX_ITEMS)
        authoritative = self._current_claim_evidence(bounded_evidence, request)
        accepted: list[dict[str, Any]] = []
        unknowns: list[str] = []
        warnings: list[GuardWarning] = []
        for claim in _bounded_sequence(claims, _MAX_ITEMS):
            if not isinstance(claim, Mapping):
                text, ids = _text(claim, 400), ()
            else:
                text, ids = _text(claim.get("claim") or claim.get("text"), 400), _tuple(claim.get("evidence_ids"))
            valid = bool(text and ids and all(evidence_id in authoritative for evidence_id in ids))
            if valid:
                cited = [authoritative[evidence_id] for evidence_id in dict.fromkeys(ids)]
                paths = tuple(_text(item.get("path"), 400).casefold() for item in cited)
                if len(set(paths)) > 1:
                    valid = all(paths) and any(
                        self._contract_association(
                            left,
                            right,
                            _text(left.get("raw") or left.get("text") or left.get("content"), 12000),
                            _text(right.get("raw") or right.get("text") or right.get("content"), 12000),
                        )
                        or self._contract_association(
                            right,
                            left,
                            _text(right.get("raw") or right.get("text") or right.get("content"), 12000),
                            _text(left.get("raw") or left.get("text") or left.get("content"), 12000),
                        )
                        for index, left in enumerate(cited)
                        for right in cited[index + 1:]
                    )
            if valid:
                accepted_claim = {"claim": text, "evidence_ids": list(ids)}
                criterion = claim.get("criterion") if isinstance(claim, Mapping) else None
                focus = getattr(request, "focus", ()) if request else ()
                if isinstance(criterion, str) and criterion in focus:
                    accepted_claim["criterion"] = criterion
                accepted.append(accepted_claim)
                continue
            unknowns.append(text or "<empty model claim>")
            self.record_metric("unknown_claims")
            check = self.check_claims(bounded_evidence, [{"claim": text, "evidence_ids": list(ids)}], request=request)
            if check:
                warning = check[0]
                warnings.append(GuardWarning(
                    warning.severity,
                    "unsupported_model_claim",
                    warning.message,
                    warning.evidence_ids,
                    warning.affected_paths,
                    warning.recommended_action,
                    False,
                    "unsupported_claim",
                ))
            else:
                synthetic = self._synthetic_claim_evidence_id(text, ids, tuple(self._evidence_id(item) for item in bounded_evidence if isinstance(item, Mapping)))
                warnings.append(GuardWarning(
                    "warning", "unsupported_model_claim", "model claim has no current deterministic evidence",
                    (synthetic,), (), "verify the claim with deterministic repository evidence", False, "unsupported_claim",
                ))
        return {
            "claims": tuple(accepted[:_MAX_ITEMS]),
            "unknowns": tuple(unknowns[:_MAX_ITEMS]),
            "warnings": tuple(warnings[:_MAX_ITEMS]),
            "authoritative_evidence_ids": tuple(authoritative.keys())[:_MAX_ITEMS],
        }

    def _current_claim_evidence(self, evidence: tuple[Any, ...], request: ConsistencyRequest | None, revision: str | None = None) -> dict[str, Mapping[str, Any]]:
        """Return only deterministic evidence verified against this checkout."""
        # Without a request there is no trusted repository root or revision to
        # verify caller-supplied paths and hashes against.
        deadline = current_resident_relevance_deadline()
        if request is None or (deadline is not None and deadline.is_expired):
            return {}
        if revision is None:
            revision = ""
            try:
                snapshot = self.repository_tools.git_snapshot(request.root)
                if deadline is not None and getattr(snapshot, "degraded", False):
                    return {}
                revision = _text(snapshot.revision, 200)
            except Exception:
                pass
        if deadline is not None and (deadline.is_expired or not revision):
            return {}
        records: list[Mapping[str, Any]] = []
        by_id: dict[str, Mapping[str, Any]] = {}
        for item in evidence:
            if not isinstance(item, Mapping) or _is_local_model_evidence(item):
                continue
            evidence_id = self._evidence_id(item)
            if deadline is not None and evidence_id in by_id:
                return {}  # ambiguous ID cannot carry warm authority
            by_id[evidence_id] = item
            if item.get("path") and item.get("file_sha256"):
                records.append(item)
        statuses: dict[str, str] = {}
        if records:
            try:
                checked = self.repository_tools.verify_evidence(request.root, list(records),
                    **({"deadline": deadline} if deadline is not None else {}))
                checked_rows = _bounded_sequence(checked.get("checked", ()), _MAX_ITEMS) if isinstance(checked, Mapping) else ()
                if deadline is not None and (deadline.is_expired or not isinstance(checked, Mapping)
                        or checked.get("success") is not True or len(checked_rows) != len(records)
                        or any(not isinstance(row, Mapping) or row.get("path") != item.get("path")
                               for item, row in zip(records, checked_rows))):
                    return {}
                for item, row in zip(records, checked_rows):
                    if isinstance(row, Mapping):
                        statuses[self._evidence_id(item)] = _text(row.get("status"), 40).casefold()
            except Exception:
                statuses = {}
        current: dict[str, Mapping[str, Any]] = {}
        root_text = _text(request.root, 400)
        try:
            root_text = _text(Path(request.root).resolve(), 400)
        except Exception:
            pass
        for evidence_id, item in by_id.items():
            if _safe_bool(item.get("stale")):
                continue
            evidence_root = item.get("root") or item.get("repository_root")
            if evidence_root:
                try:
                    if _text(Path(_text(evidence_root, 400)).resolve(), 400) != root_text:
                        continue
                except Exception:
                    continue
            item_revision = _text(item.get("repository_revision") or item.get("revision"), 200)
            if item_revision and (not revision or item_revision != revision):
                continue
            status = statuses.get(evidence_id, "")
            if status == "current":
                current[evidence_id] = item
        return {} if deadline is not None and deadline.is_expired else current

    def find_reuse_candidates(self, request: ConsistencyRequest, contract: GoalContract) -> tuple[ReuseCandidate, ...]:
        query = " ".join(x for x in (request.query, contract.goal, *contract.constraints, *request.focus) if x)
        if request.changed_paths:
            result = self.repository_tools.search_paths(request.root, query, list(request.changed_paths), top_k=self.max_candidates, context_lines=3)
        else:
            result = self.repository_tools.search(request.root, query, limit=self.max_candidates, context_lines=3)
        if not result.get("success"):
            return ()
        candidates: list[ReuseCandidate] = []
        for item in _bounded_sequence(result.get("results", ()), self.max_candidates):
            path = _text(item.get("path"), 400)
            raw = self._raw(item)
            if path and not raw:
                try:
                    exact = self.repository_tools.file_slice(
                        request.root,
                        path,
                        int(item.get("start_line", 1) or 1),
                        int(item.get("end_line", item.get("start_line", 1)) or 1),
                        max_chars=2400,
                    )
                    raw = _text(exact.get("text"), 2400) if exact.get("success") else ""
                except Exception:
                    raw = ""
            symbols = re.findall(r"\b(?:class|def|function|interface|type|const)\s+([A-Za-z_]\w*)", raw)
            symbol = symbols[0] if symbols else Path(path).stem
            kind = "frontend" if any(token in path.lower() for token in ("frontend", "client", ".ts", ".tsx", "component")) else "backend"
            reinvention = bool(re.search(r"(?:^|[/_.-])(new|reinvent|duplicate|copy)(?:[/_.-]|$)", f"{path.lower()}"))
            score = _safe_float(item.get("score", 0.0)) + (2.0 if symbol.lower() in query.lower() else 0.0)
            if reinvention:
                score = max(0.0, score - 3.0)
            evidence_id = self._evidence_id(item)
            candidate_id = "reuse-" + hashlib.sha256(f"{path}:{item.get('start_line', 0)}:{symbol}".encode("utf-8")).hexdigest()[:16]
            candidates.append(ReuseCandidate(candidate_id, kind, path, symbol, _safe_int(item.get("start_line", 0)), score, "deterministic repository match", (evidence_id,), not reinvention))
        candidates.sort(key=lambda item: (-int(item.suitable), -item.score, item.path, item.line, item.candidate_id))
        bounded = tuple(candidates[: self.max_candidates])
        self.record_metric("reuse_candidates", len(bounded))
        return bounded

    def build_contract_mappings(self, request: ConsistencyRequest, evidence: Iterable[Mapping[str, Any]] | Mapping[str, Any]) -> tuple[tuple[ContractMapping, ...], tuple[GuardWarning, ...]]:
        if isinstance(evidence, Mapping):
            evidence = evidence.get("evidence") or evidence.get("results") or ()
        items = [dict(item) for item in _bounded_sequence(evidence, _MAX_ITEMS) if isinstance(item, Mapping) and not _is_local_model_evidence(item)]
        # Contract comparison requires an actual frontend/backend pair.  Treat
        # tests and ordinary Python client modules as neutral evidence; the old
        # inverse heuristic classified them as frontend and emitted false state
        # warnings for unrelated repository queries.
        front = [item for item in items if self._is_frontend(item)]
        back = [item for item in items if not self._is_frontend(item) and not self._is_test(item)]
        tests = [str(item.get("path")) for item in items if self._is_test(item)]
        if not back or not front:
            return (), (self._insufficient_contract_evidence(items),)
        linked_pair = None
        for backend_item in back:
            for frontend_item in front:
                backend_raw, frontend_raw = self._raw(backend_item), self._raw(frontend_item)
                association = self._contract_association(
                    backend_item,
                    frontend_item,
                    backend_raw,
                    frontend_raw,
                )
                if association is not None:
                    linked_pair = (backend_item, frontend_item, backend_raw, frontend_raw, association)
                    break
            if linked_pair is not None:
                break
        if linked_pair is None:
            return (), (self._insufficient_contract_evidence(items),)
        b, f, braw, fraw, (association_kind, association_value) = linked_pair
        be_id, fe_id = self._evidence_id(b), self._evidence_id(f)
        endpoint = association_value if association_kind == "endpoint" else ""
        bfields = tuple(sorted(set(name for name, _ in _FIELD.findall(braw))))
        ffields = tuple(sorted(set(name for name, _ in _FIELD.findall(fraw))))
        berr = tuple(sorted(set(_IDENTIFIER.findall(braw)) - _HTTP_METHOD_NAMES))
        ferr = tuple(sorted(set(_IDENTIFIER.findall(fraw)) - _HTTP_METHOD_NAMES))
        mappings: list[ContractMapping] = []
        warnings: list[GuardWarning] = []
        pair_ids = (be_id, fe_id)
        mappings.append(
            ContractMapping(
                f"association_{association_kind}",
                association_value,
                str(b.get("path", "")),
                str(f.get("path", "")),
                evidence_ids=pair_ids,
                test_paths=tuple(tests),
            )
        )
        missing = tuple(sorted(set(bfields) - set(ffields)))
        nullable_backend = {name for name, typ in _FIELD.findall(braw) if "null" in typ or "None" in typ}
        nullable_frontend = {name for name, typ in _FIELD.findall(fraw) if "null" in typ or "undefined" in typ or "?" in typ}
        mismatches = list(missing)
        if missing or nullable_backend != nullable_frontend:
            mappings.append(ContractMapping("response", endpoint, str(b.get("path", "")), str(f.get("path", "")), backend_fields=bfields, frontend_fields=ffields, status="mismatch", evidence_ids=pair_ids, mismatches=tuple(mismatches or ("nullable markers",))))
            warnings.append(GuardWarning("warning", "response_schema_mismatch", "backend and frontend response schemas differ", pair_ids, (str(b.get("path", "")), str(f.get("path", ""))), "align response fields and nullable markers"))
        else:
            mappings.append(ContractMapping("response", endpoint, str(b.get("path", "")), str(f.get("path", "")), backend_fields=bfields, frontend_fields=ffields, evidence_ids=pair_ids))
        error_diff = tuple(sorted(set(berr) - set(ferr)))
        if error_diff:
            mappings.append(ContractMapping("error", endpoint, str(b.get("path", "")), str(f.get("path", "")), backend_error_identifiers=berr, frontend_error_identifiers=ferr, status="mismatch", evidence_ids=pair_ids, mismatches=error_diff))
            warnings.append(GuardWarning("warning", "error_identifier_mismatch", "backend error identifiers are not handled by the frontend", pair_ids, (str(b.get("path", "")), str(f.get("path", ""))), "map backend error codes to the frontend error model"))
        else:
            mappings.append(ContractMapping("error", endpoint, str(b.get("path", "")), str(f.get("path", "")), backend_error_identifiers=berr, frontend_error_identifiers=ferr, evidence_ids=pair_ids))
        for state, markers in (("loading", ("loading", "isloading")), ("empty", ("empty", "no results")), ("error", ("error", "catch"))):
            if not any(marker in fraw.lower() for marker in markers):
                warnings.append(GuardWarning("warning", f"{state}_state_missing", f"frontend {state} state is not visible in bounded evidence", (fe_id,), (str(f.get("path", "")),), f"add or verify the frontend {state} state"))
        for warning in warnings[:_MAX_ITEMS]:
            if "mismatch" in warning.code or warning.kind == "contract_mismatch":
                self.record_metric("contract_mismatches")
            self.record_metric("warning", severity=warning.severity)
        return tuple(mappings[:_MAX_ITEMS]), tuple(warnings[:_MAX_ITEMS])

    def _insufficient_contract_evidence(self, items: list[Mapping[str, Any]]) -> GuardWarning:
        evidence_ids = tuple(self._evidence_id(item) for item in items if self._evidence_id(item))
        paths = tuple(str(item.get("path", "")) for item in items if item.get("path"))
        return GuardWarning(
            "info",
            "insufficient_evidence",
            "no concrete frontend/backend API contract link was found in bounded evidence",
            evidence_ids,
            paths,
            "provide shared method and endpoint, operation ID, DTO type, or explicit import evidence",
        )

    @staticmethod
    def _contract_association(
        backend_item: Mapping[str, Any],
        frontend_item: Mapping[str, Any],
        backend_raw: str,
        frontend_raw: str,
    ) -> tuple[str, str] | None:
        backend_routes = set(_HTTP_ENDPOINT.findall(backend_raw))
        frontend_routes = set(_HTTP_ENDPOINT.findall(frontend_raw))
        shared_routes = sorted(backend_routes.intersection(frontend_routes))
        if shared_routes:
            method, endpoint = shared_routes[0]
            return "endpoint", f"{method} {endpoint}"

        backend_operations = set(_OPENAPI_OPERATION_ID.findall(backend_raw))
        frontend_operations = set(_OPENAPI_OPERATION_ID.findall(frontend_raw))
        shared_operations = sorted(backend_operations.intersection(frontend_operations))
        if shared_operations:
            return "operation_id", shared_operations[0]

        backend_types = set(_DTO_TYPE_DECLARATION.findall(backend_raw))
        frontend_types = set(_DTO_TYPE_DECLARATION.findall(frontend_raw))
        shared_types = sorted(backend_types.intersection(frontend_types))
        if shared_types:
            return "dto", shared_types[0]

        backend_referenced = set(_TYPE_REFERENCE.findall(backend_raw))
        frontend_referenced = set(_TYPE_REFERENCE.findall(frontend_raw))
        linked_types = sorted(
            (backend_types.intersection(frontend_referenced))
            | (frontend_types.intersection(backend_referenced))
        )
        if linked_types:
            return "dto", linked_types[0]

        backend_stem = PurePosixPath(str(backend_item.get("path", ""))).stem.casefold()
        for match in _IMPORT_MODULE.finditer(frontend_raw):
            module = next((group for group in match.groups() if group), "")
            module = module.replace("\\", "/").casefold().removesuffix(".py").removesuffix(".ts")
            if backend_stem and backend_stem in {part for part in module.split("/") if part not in {".", ".."}}:
                return "import", module
        return None

    @staticmethod
    def _is_frontend(item: Mapping[str, Any]) -> bool:
        path = str(item.get("path", "")).replace("\\", "/").lower()
        parts = {part for part in path.split("/") if part}
        suffix = Path(path).suffix
        frontend_dirs = {"frontend", "web", "ui", "components"}
        backend_dirs = {"backend", "server", "api", "routes", "controllers", "handlers"}
        if parts.intersection(frontend_dirs):
            return True
        if parts.intersection(backend_dirs):
            return False
        if suffix in {".jsx", ".vue", ".svelte", ".tsx"}:
            return True
        return suffix == ".ts" and bool(
            re.search(r"(?i)\b(?:fetch\s*\(|axios\.|use[A-Z][A-Za-z0-9_]*\s*\()", _text(item.get("text") or item.get("content"), 24000))
        )

    @staticmethod
    def _is_test(item: Mapping[str, Any]) -> bool:
        path = str(item.get("path", "")).lower()
        return "/test" in f"/{path}" or path.startswith("test_") or "_test" in path

    def check_claims(self, evidence: Iterable[Mapping[str, Any]] | Mapping[str, Any], claims: Iterable[Any], request: ConsistencyRequest | None = None) -> tuple[GuardWarning, ...]:
        if isinstance(evidence, Mapping):
            evidence = evidence.get("evidence") or evidence.get("results") or ()
        bounded_claims = _bounded_sequence(claims, _MAX_ITEMS)
        if not bounded_claims:
            return ()
        bounded_evidence = _bounded_sequence(evidence, _MAX_ITEMS)
        inspected_ids = tuple(
            dict.fromkeys(
                self._evidence_id(item)
                for item in bounded_evidence
                if isinstance(item, Mapping)
            )
        )[:_MAX_ITEMS]
        referenced_ids = {
            evidence_id for claim in bounded_claims if isinstance(claim, Mapping)
            for evidence_id in _tuple(claim.get("evidence_ids"))
        }
        relevant_evidence = tuple(
            item for item in bounded_evidence
            if isinstance(item, Mapping) and self._evidence_id(item) in referenced_ids
        )
        revision = ""
        if request is not None and (relevant_evidence or self.memory_store is not None):
            try:
                revision = _text(self.repository_tools.git_snapshot(request.root).revision, 200)
            except Exception:
                pass
        authoritative = self._current_claim_evidence(relevant_evidence, request, revision)
        warnings: list[GuardWarning] = []
        for claim in bounded_claims:
            if isinstance(claim, Mapping):
                text = _text(claim.get("claim") or claim.get("text"), 400)
                ids = _tuple(claim.get("evidence_ids"))
            else:
                text, ids = _text(claim, 400), ()
            if not ids or any(evidence_id not in authoritative for evidence_id in ids):
                synthetic_id = self._synthetic_claim_evidence_id(text, ids, inspected_ids)
                warning_ids = (synthetic_id,)
                warnings.append(GuardWarning("warning", "unknown_claim", f"unsupported claim: {text}; synthetic claim-evidence reference: {synthetic_id}", warning_ids, (), "verify the claim with deterministic repository evidence"))
                self.record_metric("unknown_claims")
                self._persist_claim_decision(request, text, warning_ids, "unknown", revision)
            else:
                self._persist_claim_decision(request, text, ids, "evidence_linked", revision)
        return tuple(warnings)

    def _unmapped_goal_drift_paths(
        self, root: str, paths: list[str], raw_diff: Any, execution: Mapping[str, Any],
    ) -> tuple[str, ...]:
        code_paths = [path for path in paths if Path(path).suffix.lower() in _GOAL_DRIFT_SOURCE_SUFFIXES]
        if not code_paths:
            return ()
        if (not isinstance(raw_diff, str) or len(raw_diff) > 12_000
                or self.code_index is None):
            return tuple(code_paths)
        changes: dict[str, dict[str, Any]] = {}
        current_path = ""
        in_hunk = False
        new_line = 0
        for line in raw_diff.splitlines():
            if line.startswith("diff --git "):
                current_path, in_hunk = "", False
            elif line.startswith("--- a/") and not in_hunk:
                current_path = line[6:]
            elif line.startswith("+++ b/") and not in_hunk:
                current_path = line[6:]
            elif line.startswith("+++ ") and not in_hunk:
                current_path = ""
            elif match := _DIFF_HUNK.match(line):
                in_hunk = True
                new_line = int(match.group(1))
                if current_path:
                    changes.setdefault(current_path, {"added": set(), "removed": False})
            elif in_hunk and current_path:
                bucket = changes.setdefault(current_path, {"added": set(), "removed": False})
                if line.startswith("+"):
                    bucket["added"].add(new_line)
                    new_line += 1
                elif line.startswith("-"):
                    bucket["removed"] = True
                elif line.startswith(" "):
                    new_line += 1
                elif not line.startswith("\\"):
                    in_hunk = False
        if any(path not in changes or not changes[path]["added"] for path in code_paths):
            return tuple(code_paths)
        try:
            impact = self.code_index.impact(root, code_paths, max_symbols=512, max_dependents=1)
            coverage = impact.get("coverage") if isinstance(impact, Mapping) else None
            truncation = impact.get("truncation") if isinstance(impact, Mapping) else None
            symbols = impact.get("changed_symbols") if isinstance(impact, Mapping) else None
            canonical = canonical_root(root)
            current_only = {
                **impact, "likely_dependents": [], "suggested_tests": [],
            } if isinstance(impact, Mapping) else None
            freshness = self.code_index.verify_impact_freshness(root, code_paths, current_only)
            if (not isinstance(impact, Mapping) or impact.get("success") is not True
                    or impact.get("root") != canonical
                    or not isinstance(coverage, Mapping) or coverage.get("complete") is not True
                    or coverage.get("changed_files_count") != len(code_paths)
                    or coverage.get("indexed_changed_files") != len(code_paths)
                    or not isinstance(truncation, Mapping) or truncation.get("changed_symbols") is not False
                    or not isinstance(symbols, list)
                    or not isinstance(freshness, Mapping)
                    or freshness.get("status") != "verified_current"
                    or freshness.get("checked_paths") != len(code_paths)
                    or freshness.get("verified_count") != len(code_paths)
                    or freshness.get("stale_count") != 0 or freshness.get("unknown_count") != 0):
                return tuple(code_paths)
        except (OSError, RuntimeError, TypeError, ValueError, AttributeError):
            return tuple(code_paths)
        units = execution.get("units")
        if not isinstance(units, Mapping):
            return tuple(code_paths)
        targets = {
            (item["path"], item["name_path"])
            for metadata in units.values()
            if isinstance(metadata, Mapping)
            for item in metadata.get("symbols", ())
            if isinstance(item, Mapping)
        }
        unmapped: set[str] = set()
        for path in code_paths:
            bucket = changes[path]
            if bucket["removed"]:
                unmapped.add(path)
                continue
            indexed = []
            for item in symbols:
                if (not isinstance(item, Mapping) or type(item.get("path")) is not str
                        or type(item.get("name_path")) is not str
                        or type(item.get("line")) is not int
                        or type(item.get("end_line")) is not int
                        or item["end_line"] < item["line"]):
                    return tuple(code_paths)
                if item["path"] == path:
                    indexed.append(item)
            for line_number in bucket["added"]:
                matches = [item for item in indexed if item["line"] <= line_number <= item["end_line"]]
                symbol = min(matches, key=lambda item: item["end_line"] - item["line"]) if matches else None
                name_path = symbol["name_path"] if symbol is not None else "<module>"
                if (path, name_path) not in targets:
                    unmapped.add(path)
                    break
        return tuple(path for path in code_paths if path in unmapped)

    def _persist_claim_decision(self, request: ConsistencyRequest | None, claim: str, evidence_ids: tuple[str, ...], status: str, revision: str) -> None:
        """Use existing stores when supplied; never create a parallel persistence layer."""
        if request is None or self.memory_store is None:
            return
        if not evidence_ids:
            evidence_ids = (self._synthetic_claim_evidence_id(claim, (), (revision,) if revision else ()),)
        compact_claim = _text(claim, 240)
        key_digest = hashlib.sha256(f"{request.task_id}:{status}:{compact_claim}:{','.join(evidence_ids)}".encode("utf-8")).hexdigest()[:16]
        linked = status == "evidence_linked"
        self._record_memory(
            "finding" if linked else "unknown", request,
            stable_key=f"claim:{key_digest}",
            value={"status": "evidence_linked" if linked else "unsupported", "claim": compact_claim},
            evidence_ids=evidence_ids, repository_revision=revision, revision_resolved=True,
            path_refs=request.changed_paths, confidence=1.0 if linked else 0.0,
        )

    def check_drift(
        self,
        request: ConsistencyRequest,
        contract: GoalContract,
        changed_paths: Iterable[str],
        diff: Mapping[str, Any] | None,
        *,
        reuse_candidates: Iterable[ReuseCandidate] | None = None,
    ) -> tuple[GuardWarning, ...]:
        warnings: list[GuardWarning] = []
        paths = list(_bounded_sequence(_tuple(changed_paths), _MAX_ITEMS))
        if diff is None:
            try:
                diff = self.repository_tools.git_diff(request.root, base=request.base, staged=request.staged, max_tokens=request.token_budget)
            except Exception as exc:
                diff = {"success": False, "paths_complete": False, "error": _text(exc, 240)}
        diff_data: Mapping[str, Any] = diff if isinstance(diff, Mapping) else {}
        diff_unavailable = not self._valid_diff_mapping(diff)
        if diff_unavailable:
            evidence_id = self._synthetic_drift_evidence_id(
                request, (), "", "scope-unavailable",
            )
            return (GuardWarning(
                "warning",
                "scope_unverified",
                "repository change scope is unavailable or incomplete",
                (evidence_id,),
                (),
                "capture a complete repository diff before assessing change scope",
            ),)
        reported_path_lists = [
            tuple(diff_data[key])
            for key in ("changed_paths", "changed_files")
            if key in diff_data
        ]
        diff_paths = reported_path_lists[0] if reported_path_lists else ()
        paths_conflict = (
            len(diff_paths) > _MAX_ITEMS
            or len(set(diff_paths)) != len(diff_paths)
            or any(not set(items).issubset(diff_paths) or len(items) != len(set(items))
                   for items in reported_path_lists[1:])
            or (bool(paths) and (set(paths) != set(diff_paths) or len(paths) != len(set(paths))))
        )
        if paths_conflict:
            revision = _text(diff_data.get("revision") or diff_data.get("repository_revision"), 200)
            diff_fingerprint = hashlib.sha256(
                _text(diff_data.get("diff"), 12000).encode("utf-8")
            ).hexdigest()
            evidence_id = self._synthetic_drift_evidence_id(request, (), revision, diff_fingerprint)
            return (GuardWarning(
                "warning",
                "scope_unverified",
                "supplied changed paths disagree with the complete repository diff",
                (evidence_id,),
                (),
                "reconcile the supplied paths with the complete repository diff",
                True,
            ),)
        if not paths:
            paths = list(diff_paths)
        if not paths:
            try:
                paths = list(_bounded_sequence(self.repository_tools.git_snapshot(request.root).changed_paths, _MAX_ITEMS))
            except Exception:
                paths = []
        if paths and not diff_data.get("impact") and not diff_unavailable:
            try:
                impact = self.repository_tools.impact_analysis(request.root, base=request.base, staged=request.staged)
                if isinstance(impact, Mapping) and impact.get("success"):
                    diff_data = {**diff_data, "impact": impact}
            except Exception:
                pass
        try:
            revision = _text(diff_data.get("revision") or diff_data.get("repository_revision"), 200)
            if not revision:
                revision = _text(self.repository_tools.git_snapshot(request.root).revision, 200)
        except Exception:
            revision = ""
        raw_diff = diff_data.get("diff", "")
        content_hash = hashlib.sha256(_text(raw_diff, 12000).encode("utf-8")).hexdigest()
        supplied_hash = _text(diff_data.get("diff_sha256"), 200)
        diff_fingerprint = f"{supplied_hash}:{content_hash}" if supplied_hash else content_hash
        synthetic_drift_id = self._synthetic_drift_evidence_id(request, tuple(paths), revision, diff_fingerprint)
        drift_trace_ids = (synthetic_drift_id,)
        candidates = (
            tuple(reuse_candidates)
            if reuse_candidates is not None
            else self.find_reuse_candidates(request, contract)
        )
        candidate_ids = {item.candidate_id for item in candidates}
        decisions = diff_data.get("reuse_decisions") or ()
        bounded_evidence = _bounded_sequence(diff_data.get("evidence") or (), _MAX_ITEMS)
        diff_evidence_ids = self._deterministic_evidence_ids(bounded_evidence)
        deterministic_context_ids = set(diff_evidence_ids)
        deterministic_context_ids.update(evidence_id for candidate in candidates for evidence_id in candidate.evidence_ids)
        for decision in _bounded_sequence(decisions, _MAX_ITEMS):
            if not isinstance(decision, Mapping):
                continue
            candidate_id = str(decision.get("candidate_id", ""))
            action = str(decision.get("decision", decision.get("action", ""))).lower()
            reason = str(decision.get("reason", "")).strip()
            decision_evidence_ids = tuple(
                evidence_id
                for evidence_id in _tuple(decision.get("evidence_ids"))
                if evidence_id in deterministic_context_ids
            )
            if not decision_evidence_ids:
                decision_evidence_ids = (
                    self._synthetic_decision_evidence_id(
                        request,
                        candidate_id,
                        action,
                        tuple(sorted(deterministic_context_ids)),
                        revision,
                    ),
                )
            self.record_reuse_decision(
                request,
                candidate_id=candidate_id,
                decision=action,
                reason=reason,
                evidence_ids=decision_evidence_ids,
                repository_revision=revision,
                path_refs=paths,
            )
            if candidate_id not in candidate_ids:
                warnings.append(GuardWarning("warning", "unknown_reuse_candidate", "reuse decision references no deterministic candidate", decision_evidence_ids, tuple(paths), "refresh deterministic reuse candidates"))
            elif action in {"reject", "rejected", "new"} and not reason:
                candidate = next(item for item in candidates if item.candidate_id == candidate_id)
                warnings.append(GuardWarning("warning", "reuse_rejection_reason_required", "rejected reuse candidate needs a concise reason", decision_evidence_ids or candidate.evidence_ids or drift_trace_ids, tuple(paths), "record why reuse violates the contract or boundary"))
            elif action in {"reject", "rejected", "new"}:
                self.record_rejected_approach(
                    request,
                    approach=candidate_id,
                    reason=reason,
                    evidence_ids=decision_evidence_ids,
                    repository_revision=revision,
                    path_refs=paths,
                )
        diff_text = diff if isinstance(diff, str) else str(diff_data.get("diff", ""))
        added_symbols = [match.group(1) for line in _text(diff_text, 12000).splitlines() if (match := _PUBLIC_SYMBOL.match(line))]
        if added_symbols and any(candidate.suitable for candidate in candidates):
            candidate_evidence_ids = tuple(evidence_id for candidate in candidates if candidate.suitable for evidence_id in candidate.evidence_ids)
            warnings.append(GuardWarning("warning", "new_public_symbol_despite_reuse", "new public symbol added while a possible reuse candidate exists", candidate_evidence_ids or diff_evidence_ids or drift_trace_ids, tuple(paths), "consider reusing the existing symbol"))
        approved_paths = set(request.changed_paths) if request.changed_paths else None
        execution = contract.slo_profile.get("verified_execution")
        inventory = execution.get("inventory") if isinstance(execution, Mapping) else None
        if (isinstance(inventory, Mapping)
                and inventory.get("scope") in {"repository", "changes"}
                and isinstance(inventory.get("resources"), list)):
            inventory_paths = set(inventory["resources"])
            approved_paths = inventory_paths if approved_paths is None else approved_paths & inventory_paths
        if approved_paths is not None:
            outside = tuple(path for path in paths if path not in approved_paths)
            if outside:
                formal_scope = isinstance(inventory, Mapping) and inventory.get("scope") in {"repository", "changes"}
                warnings.append(GuardWarning(
                    "warning", "scope_drift", "changed paths exceed the declared scope",
                    diff_evidence_ids or drift_trace_ids, outside,
                    "review the additional paths before modifying them", formal_scope,
                ))
        if isinstance(inventory, Mapping) and inventory.get("scope") == "changes":
            drift_paths = self._unmapped_goal_drift_paths(
                request.root, paths, raw_diff,
                execution if isinstance(execution, Mapping) else {},
            )
            if drift_paths:
                warnings.append(GuardWarning(
                    "warning", "goal_drift_unverified",
                    "changed source lines do not have fresh CodeIndex symbol-to-criterion mappings",
                    diff_evidence_ids or drift_trace_ids, drift_paths,
                    "map each changed symbol to an exact acceptance criterion or obtain operator approval",
                    True,
                ))
        evidence = bounded_evidence
        if evidence:
            try:
                checked = self.repository_tools.verify_evidence(request.root, list(_bounded_sequence(evidence, _MAX_ITEMS)))
            except Exception:
                checked = None
            checked_rows = checked.get("checked") if isinstance(checked, Mapping) else None
            expected_paths = tuple(str(item.get("path", "")) for item in evidence)
            valid_rows = (
                isinstance(checked_rows, (list, tuple))
                and len(checked_rows) == len(evidence)
                and all(
                    isinstance(row, Mapping) and row.get("status") in {"current", "stale", "missing", "invalid-path"}
                    for row in checked_rows
                )
            )
            stale_count = checked.get("stale_count") if isinstance(checked, Mapping) else None
            observed_stale_count = sum(row["status"] != "current" for row in checked_rows) if valid_rows else -1
            complete = (
                isinstance(checked, Mapping)
                and checked.get("success") is True
                and type(checked.get("stale")) is bool
                and valid_rows
                and tuple(row.get("path") for row in checked_rows) == expected_paths
                and type(stale_count) is int
                and stale_count == observed_stale_count
                and checked.get("stale") is (stale_count > 0)
            )
            if not complete:
                warnings.append(GuardWarning("warning", "evidence_unverified", "evidence freshness could not be verified", diff_evidence_ids or drift_trace_ids, tuple(paths), "retry evidence verification before relying on drift findings", True))
            elif isinstance(checked, Mapping) and checked["stale"]:
                warnings.append(GuardWarning("warning", "stale_evidence", "one or more evidence slices are stale", diff_evidence_ids or drift_trace_ids, tuple(paths), "refresh evidence at the current repository revision"))
        normalized_warnings = tuple(
            warning if warning.evidence_ids else GuardWarning(
                warning.severity,
                warning.code,
                warning.message,
                drift_trace_ids,
                warning.affected_paths,
                warning.recommended_action,
                warning.requires_approval,
                warning.kind,
            )
            for warning in warnings[:_MAX_ITEMS]
        )
        for warning in normalized_warnings:
            self.record_metric("warning", severity=warning.severity)
            if "mismatch" in warning.code:
                self.record_metric("contract_mismatches")
        return normalized_warnings

    @staticmethod
    def _valid_diff_mapping(diff: Any) -> bool:
        if not isinstance(diff, Mapping):
            return False
        if diff.get("success") is not True or diff.get("paths_complete") is not True:
            return False
        if diff.get("truncated") is True or diff.get("incomplete") is True or "error" in diff:
            return False
        if not isinstance(diff.get("diff"), str):
            return False
        path_key = "changed_paths" if "changed_paths" in diff else "changed_files" if "changed_files" in diff else ""
        if not path_key:
            return False
        for key in ("changed_paths", "changed_files"):
            if key not in diff:
                continue
            paths = diff[key]
            if isinstance(paths, (str, bytes)) or not isinstance(paths, (list, tuple)):
                return False
            if any(not isinstance(path, str) for path in paths):
                return False
        revision = diff.get("revision", diff.get("repository_revision"))
        if not isinstance(revision, str) or not revision.strip():
            return False
        for key in ("diff_sha256",):
            if key in diff and not isinstance(diff[key], str):
                return False
        for key in ("evidence", "reuse_decisions"):
            if key in diff:
                value = diff[key]
                if not isinstance(value, (list, tuple)):
                    return False
                if key == "evidence" and any(not isinstance(item, Mapping) for item in value):
                    return False
                if key == "reuse_decisions" and any(not isinstance(item, Mapping) for item in value):
                    return False
        return True

    @classmethod
    def diff_analysis_status(cls, diff: Mapping[str, Any] | None) -> str:
        if cls._valid_diff_mapping(diff):
            return "complete"
        if isinstance(diff, Mapping):
            if diff.get("success") is True or diff.get("truncated") is True or diff.get("incomplete") is True:
                return "partial"
            if diff.get("diff") or diff.get("changed_paths") or diff.get("changed_files"):
                return "partial"
        return "unavailable"

    def _deterministic_evidence_ids(self, evidence: Iterable[Mapping[str, Any]]) -> tuple[str, ...]:
        ids: list[str] = []
        for item in _bounded_sequence(evidence, _MAX_ITEMS):
            if isinstance(item, Mapping) and not _is_local_model_evidence(item):
                ids.append(self._evidence_id(item))
        return tuple(dict.fromkeys(ids))[:_MAX_ITEMS]

    def completion_audit(
        self,
        request: ConsistencyRequest | Mapping[str, Any] | None = None,
        *,
        criteria: Iterable[str] = (),
        receipts: Iterable[Any] = (),
        warnings: Iterable[Any] = (),
        mappings: Iterable[Any] = (),
        repository_revision: str = "",
        current_revision: str = "",
        records: Iterable[Any] = (),
        contract: Any = None,
    ) -> dict[str, Any]:
        """Return bounded consistency evidence for a completion decision."""
        request_obj = self._request_from_metadata(request)
        if contract is None and request_obj is not None:
            contract = self.build_contract(request_obj)
        criterion_names = tuple(dict.fromkeys(
            _text(item, 200) for item in (criteria or getattr(contract, "acceptance_criteria", ())) if _text(item, 200)
        ))[:_MAX_ITEMS]
        receipt_rows = tuple(_bounded_sequence(receipts, _MAX_ITEMS))
        warning_rows = tuple(_bounded_sequence(warnings, _MAX_ITEMS))
        mapping_rows = tuple(_bounded_sequence(mappings, _MAX_ITEMS))
        revision = _text(current_revision or repository_revision or self._revision(request_obj), 200)

        def field(item: Any, name: str, default: Any = "") -> Any:
            if isinstance(item, Mapping):
                return item.get(name, default)
            return getattr(item, name, default)

        by_criterion: dict[str, list[Any]] = {criterion: [] for criterion in criterion_names}
        for receipt in receipt_rows:
            criterion = _text(field(receipt, "criterion"), 200)
            if criterion in by_criterion:
                by_criterion[criterion].append(receipt)
        criterion_audit: dict[str, dict[str, Any]] = {}
        covered = 0
        stale_criteria: list[str] = []
        for criterion in criterion_names:
            matched = by_criterion.get(criterion, [])
            evidence_ids = tuple(dict.fromkeys(_text(field(item, "evidence_id"), 200) for item in matched if field(item, "evidence_id")))[:24]
            receipt_ids = tuple(dict.fromkeys(_text(field(item, "receipt_id"), 200) for item in matched if field(item, "receipt_id")))[:24]
            current = [item for item in matched if not revision or _text(field(item, "repository_revision"), 200) == revision]
            passed = any(field(item, "passed", False) is True for item in current)
            invalid_receipt = any(type(field(item, "passed", None)) is not bool for item in current)
            stale = bool(matched and not current)
            if stale:
                stale_criteria.append(criterion)
            if passed:
                covered += 1
            criterion_audit[criterion] = {
                "status": "satisfied" if passed else "stale" if stale else "invalid_receipt" if invalid_receipt else "unsatisfied",
                "evidence_ids": list(evidence_ids),
                "receipt_ids": list(receipt_ids),
                "current_revision": bool(current),
            }

        memory_rows = list(_bounded_sequence(records, _MAX_ITEMS))
        if not memory_rows and self.memory_store is not None:
            finder = getattr(self.memory_store, "find_for_context", None)
            if callable(finder) and request_obj is not None and request_obj.root:
                try:
                    from .project_config import resolve_project_context
                    from .state_paths import configured_state_dir

                    project = resolve_project_context(
                        request_obj.root,
                        configured_state_dir(getattr(self.repository_tools, "config", {}), create=False),
                    )
                    if project.coordination_id:
                        memory_rows = list(finder(
                            root=request_obj.root, task_id=request_obj.task_id,
                            coordination_id=project.coordination_id, limit=24,
                        ))
                except Exception:
                    memory_rows = []
        reuse_decisions: list[dict[str, Any]] = []
        contract_mismatches: list[dict[str, Any]] = []
        unsupported_claims: list[dict[str, Any]] = []
        stale_records: list[dict[str, Any]] = []
        for record in memory_rows[:_MAX_ITEMS]:
            kind = _text(getattr(getattr(record, "kind", None), "value", getattr(record, "kind", "")), 80)
            value = getattr(record, "value", {})
            if not isinstance(value, Mapping):
                value = {"value": _memory_value(value)}
            row = _memory_value(dict(value))
            row["record_id"] = _text(getattr(record, "record_id", ""), 200)
            if kind in {"reusable_candidate", "decision"} and value.get("decision"):
                reuse_decisions.append(row)
            if kind == "contract_mapping" or value.get("status") == "mismatch":
                contract_mismatches.append(row)
            if kind == "unknown":
                unsupported_claims.append(row)
            record_revision = _text(getattr(record, "repository_revision", "") or (getattr(record, "provenance", {}) or {}).get("repository_revision"), 200)
            status = _text(getattr(getattr(record, "status", None), "value", getattr(record, "status", "")), 40)
            if status == "stale" or (revision and record_revision and record_revision != revision):
                stale_records.append({"record_id": row["record_id"], "repository_revision": record_revision})

        drift_warning_rows: list[dict[str, Any]] = []
        for warning in warning_rows:
            if isinstance(warning, Mapping):
                converted = _memory_value(dict(warning))
            else:
                converter = getattr(warning, "to_dict", None)
                converted = _memory_value(converter() if callable(converter) else {"code": getattr(warning, "code", "warning")})
            if isinstance(converted, dict):
                drift_warning_rows.append(converted)
                self.record_metric("warning", severity=_text(converted.get("severity"), 40))
                code = _text(converted.get("code"), 80)
                if "mismatch" in code:
                    self.record_metric("contract_mismatches")
                    contract_mismatches.append(converted)
                if "unknown" in code or "unsupported" in code:
                    self.record_metric("unknown_claims")
                    unsupported_claims.append(converted)
        for mapping in mapping_rows:
            converted = _memory_value(dict(mapping)) if isinstance(mapping, Mapping) else _memory_value(getattr(mapping, "to_dict", lambda: {})())
            if isinstance(converted, dict) and (converted.get("status") == "mismatch" or converted.get("mismatches")):
                contract_mismatches.append(converted)

        return {
            "criteria": criterion_audit,
            "drift_warnings": drift_warning_rows[:_MAX_ITEMS],
            "reuse_decisions": reuse_decisions[:_MAX_ITEMS],
            "contract_mismatches": contract_mismatches[:_MAX_ITEMS],
            "unsupported_claims": unsupported_claims[:_MAX_ITEMS],
            "stale_records": stale_records[:_MAX_ITEMS],
            "current_revision_receipt_coverage": {
                "repository_revision": revision,
                "covered": covered,
                "total": len(criterion_names),
                "missing_criteria": [name for name, item in criterion_audit.items() if not item["current_revision"]],
                "stale_criteria": stale_criteria[:_MAX_ITEMS],
            },
        }
