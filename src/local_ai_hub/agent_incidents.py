from __future__ import annotations

from .json_utils import dumps as json_dumps

import hashlib
import json
import logging
import math
import os
import queue
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Collection, Mapping

from .agent_events import AgentEvent, AgentStateStore
from .project_identity import project_scope_id
from .sqlite_support import connect_sqlite, retry_busy, write_transaction

logger = logging.getLogger(__name__)

_VAGUE_VERIFIED_FIXES = {
    "resolved", "resolved by operator", "manual fix applied",
    "operator cleared unresolved incidents", "operator manual resolve",
}


def _has_concrete_verified_fix(value: str | None) -> bool:
    normalized = " ".join(str(value or "").split()).casefold()
    return bool(normalized) and normalized not in _VAGUE_VERIFIED_FIXES


def _incident_scope_key(kind: str, value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if kind == "repository":
        try:
            raw = str(uuid.UUID(raw))
        except (AttributeError, TypeError, ValueError):
            try:
                candidate = Path(raw).expanduser().resolve(strict=True)
                if candidate.is_dir():
                    raw = project_scope_id(candidate)
                else:
                    raw = os.path.normcase(str(candidate))
            except (OSError, RuntimeError, TypeError, ValueError):
                try:
                    raw = os.path.normcase(str(Path(raw).expanduser().resolve(strict=False)))
                except (OSError, RuntimeError, TypeError, ValueError):
                    return ""
    digest = hashlib.sha256(f"agent-incident:{kind}\0{raw}".encode("utf-8")).hexdigest()
    return digest


def _incident_search_terms(query: str, *, limit: int = 32) -> list[str]:
    """Return bounded Unicode word tokens shared by FTS and lexical filtering."""
    return list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold(), flags=re.UNICODE)))[:limit]


def _incident_fts_expression(terms: Collection[str]) -> str:
    """Build an FTS5 OR query from tokens, never from raw caller syntax."""
    return " OR ".join(f'"{term}"' for term in terms)


@dataclass(frozen=True)
class IncidentFingerprint:
    error_class: str
    operation_class: str
    signature_hash: str

    def __post_init__(self) -> None:
        ec = str(self.error_class).replace("\x00", "").strip() if self.error_class is not None else ""
        oc = str(self.operation_class).replace("\x00", "").strip() if self.operation_class is not None else ""
        sh = str(self.signature_hash).replace("\x00", "").strip() if self.signature_hash is not None else ""
        object.__setattr__(self, "error_class", ec or "unknown")
        object.__setattr__(self, "operation_class", oc or "command")
        object.__setattr__(self, "signature_hash", sh)

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_class": self.error_class,
            "operation_class": self.operation_class,
            "signature_hash": self.signature_hash,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> IncidentFingerprint:
        if not isinstance(data, Mapping):
            return cls(error_class="unknown", operation_class="command", signature_hash="")
        return cls(
            error_class=str(data.get("error_class", "")),
            operation_class=str(data.get("operation_class", "")),
            signature_hash=str(data.get("signature_hash", "")),
        )


@dataclass(frozen=True)
class ToolOutcome:
    tool_name: str
    command: str = ""
    error: str = ""
    exit_code: int = 0
    state_revision: str = ""
    evidence_ids: tuple[str, ...] = ()
    policy_blocked: bool = False
    cancelled: bool = False
    timed_out: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    affected_paths: tuple[str, ...] = ()
    repository_root: str = ""

    def __post_init__(self) -> None:
        tn = str(self.tool_name).replace("\x00", "").strip() if self.tool_name is not None else ""
        cmd = str(self.command).replace("\x00", "").strip() if self.command is not None else ""
        err = str(self.error).replace("\x00", "").strip() if self.error is not None else ""
        ec = self.exit_code
        if type(ec) is not int or not -(2**31) <= ec <= (2**32 - 1):
            raise ValueError("exit_code must be a signed or unsigned 32-bit integer")
        s_rev = str(self.state_revision).replace("\x00", "").strip() if self.state_revision is not None else ""

        ev_raw = (self.evidence_ids,) if isinstance(self.evidence_ids, str) else (self.evidence_ids or ())
        ev_ids = tuple(str(x).replace("\x00", "").strip() for x in ev_raw if str(x).replace("\x00", "").strip())

        ap_raw = (self.affected_paths,) if isinstance(self.affected_paths, str) else (self.affected_paths or ())
        ap_paths = tuple(str(x).replace("\x00", "").strip() for x in ap_raw if str(x).replace("\x00", "").strip())

        meta = dict(self.metadata) if isinstance(self.metadata, Mapping) else {}
        if "tenant" in meta or "tenant_key" in meta:
            raise ValueError("incident tenant fields were removed")
        rr = str(self.repository_root).replace("\x00", "").strip() if self.repository_root is not None else ""
        pb = bool(self.policy_blocked)
        canc = bool(self.cancelled)
        to = bool(self.timed_out)

        object.__setattr__(self, "tool_name", tn or "command")
        object.__setattr__(self, "command", cmd)
        object.__setattr__(self, "error", err)
        object.__setattr__(self, "exit_code", ec)
        object.__setattr__(self, "state_revision", s_rev)
        object.__setattr__(self, "evidence_ids", ev_ids)
        object.__setattr__(self, "affected_paths", ap_paths)
        object.__setattr__(self, "metadata", meta)
        object.__setattr__(self, "repository_root", rr)
        object.__setattr__(self, "policy_blocked", pb)
        object.__setattr__(self, "cancelled", canc)
        object.__setattr__(self, "timed_out", to)


@dataclass(frozen=True)
class IncidentRecord:
    incident_id: str
    fingerprint: IncidentFingerprint
    operation_class: str
    error_class: str
    redacted_message: str
    state_revision: str
    attempts: int = 1
    evidence_ids: tuple[str, ...] = ()
    root_cause: str | None = None
    verified_fix: str | None = None
    confidence: float = 0.0
    resolved: bool = False
    ignored: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0
    expires_at: float | None = None
    affected_paths: tuple[str, ...] = ()
    repository_key: str = ""

    def __post_init__(self) -> None:
        iid = str(self.incident_id).replace("\x00", "").strip() if self.incident_id is not None else ""
        if not iid:
            iid = f"inc_{uuid.uuid4().hex[:8]}"
        op = str(self.operation_class).replace("\x00", "").strip() if self.operation_class is not None else ""
        ec = str(self.error_class).replace("\x00", "").strip() if self.error_class is not None else ""
        rm = str(self.redacted_message).replace("\x00", "").strip() if self.redacted_message is not None else ""
        sr = str(self.state_revision).replace("\x00", "").strip() if self.state_revision is not None else ""
        try:
            att = max(1, int(self.attempts))
        except (ValueError, TypeError, OverflowError):
            att = 1
        try:
            conf = float(self.confidence)
            if not math.isfinite(conf):
                conf = 0.0
            else:
                conf = max(0.0, min(1.0, conf))
        except (ValueError, TypeError, OverflowError):
            conf = 0.0
        try:
            ca = float(self.created_at)
            if not math.isfinite(ca):
                ca = 0.0
            else:
                ca = max(0.0, ca)
        except (ValueError, TypeError, OverflowError):
            ca = 0.0
        try:
            ua = float(self.updated_at)
            if not math.isfinite(ua):
                ua = 0.0
            else:
                ua = max(0.0, ua)
        except (ValueError, TypeError, OverflowError):
            ua = 0.0

        ea = self.expires_at
        if ea is not None:
            try:
                ea_val = float(ea)
                ea = max(0.0, ea_val) if math.isfinite(ea_val) else None
            except (ValueError, TypeError, OverflowError):
                ea = None

        ev_raw = (self.evidence_ids,) if isinstance(self.evidence_ids, str) else (self.evidence_ids or ())
        ev_ids = tuple(str(x).replace("\x00", "").strip() for x in ev_raw if str(x).replace("\x00", "").strip())
        ap_raw = (self.affected_paths,) if isinstance(self.affected_paths, str) else (self.affected_paths or ())
        ap_paths = tuple(str(x).replace("\x00", "").strip() for x in ap_raw if str(x).replace("\x00", "").strip())

        rk = str(self.repository_key).replace("\x00", "").strip() if self.repository_key is not None else ""

        object.__setattr__(self, "incident_id", iid)
        object.__setattr__(self, "operation_class", op or "command")
        object.__setattr__(self, "error_class", ec or "unknown")
        object.__setattr__(self, "redacted_message", rm)
        object.__setattr__(self, "state_revision", sr)
        object.__setattr__(self, "attempts", att)
        object.__setattr__(self, "confidence", conf)
        object.__setattr__(self, "created_at", ca)
        object.__setattr__(self, "updated_at", ua)
        object.__setattr__(self, "expires_at", ea)
        object.__setattr__(self, "evidence_ids", ev_ids)
        object.__setattr__(self, "affected_paths", ap_paths)
        object.__setattr__(self, "resolved", bool(self.resolved))
        object.__setattr__(self, "ignored", bool(self.ignored))
        object.__setattr__(self, "repository_key", rk)

    def is_resolved(self) -> bool:
        return self.resolved

    def is_ignored(self) -> bool:
        return self.ignored

    def is_active(self) -> bool:
        return not self.is_resolved() and not self.ignored

    def has_verified_fix(self) -> bool:
        return self.is_resolved() and _has_concrete_verified_fix(self.verified_fix)

    @property
    def suggested_fix(self) -> str | None:
        _, suggestion, _ = _extract_root_cause_and_fix(
            self.redacted_message, self.operation_class, self.error_class == "TimeoutError"
        )
        return suggestion or None

    @property
    def status(self) -> str:
        if self.ignored:
            return "ignored"
        return "resolved" if self.is_resolved() else "unresolved"

    def to_dict(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "fingerprint": self.fingerprint.to_dict(),
            "operation_class": self.operation_class,
            "error_class": self.error_class,
            "redacted_message": self.redacted_message,
            "state_revision": self.state_revision,
            "attempts": self.attempts,
            "evidence_ids": list(self.evidence_ids),
            "root_cause": self.root_cause,
            "verified_fix": self.verified_fix if self.has_verified_fix() else None,
            "suggested_fix": self.suggested_fix,
            "confidence": self.confidence,
            "resolved": self.is_resolved(),
            "ignored": self.ignored,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
            "affected_paths": list(self.affected_paths),
            "provenance": {
                "repository_key": self.repository_key,
            },
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> IncidentRecord:
        if not isinstance(data, Mapping):
            return cls(
                incident_id="",
                fingerprint=IncidentFingerprint(error_class="unknown", operation_class="command", signature_hash=""),
                operation_class="command",
                error_class="unknown",
                redacted_message="",
                state_revision="",
            )
        fp_raw = data.get("fingerprint")
        if isinstance(fp_raw, IncidentFingerprint):
            fp = fp_raw
        elif isinstance(fp_raw, Mapping):
            fp = IncidentFingerprint.from_dict(fp_raw)
        else:
            fp = IncidentFingerprint(
                error_class=str(data.get("error_class", "unknown")),
                operation_class=str(data.get("operation_class", "command")),
                signature_hash=str(data.get("signature_hash", "")),
            )
        raw_provenance = data.get("provenance")
        prov = raw_provenance if isinstance(raw_provenance, Mapping) else {}
        if any(key in data or key in prov for key in ("tenant", "tenant_key")):
            raise ValueError("incident tenant fields were removed")
        repo_k = prov.get("repository_key") or data.get("repository_key") or ""
        return cls(
            incident_id=str(data.get("incident_id", "")),
            fingerprint=fp,
            operation_class=str(data.get("operation_class", "")),
            error_class=str(data.get("error_class", "")),
            redacted_message=str(data.get("redacted_message", "")),
            state_revision=str(data.get("state_revision", "")),
            attempts=data.get("attempts", 1),
            evidence_ids=tuple(data.get("evidence_ids") or ()),
            root_cause=data.get("root_cause"),
            verified_fix=data.get("verified_fix"),
            confidence=data.get("confidence", 0.0),
            resolved=bool(data.get("resolved", False)),
            ignored=bool(data.get("ignored", False)),
            created_at=data.get("created_at", 0.0),
            updated_at=data.get("updated_at", 0.0),
            expires_at=data.get("expires_at"),
            affected_paths=tuple(data.get("affected_paths") or ()),
            repository_key=str(repo_k),
        )


@dataclass(frozen=True)
class RetryDecision:
    action: str  # "apply_verified_fix", "stop", "retry", "proceed"
    reason: str
    verified_fix: str | None = None
    confidence: float = 0.0

    def __post_init__(self) -> None:
        act = str(self.action).replace("\x00", "").strip() if self.action is not None else ""
        if act not in {"apply_verified_fix", "stop", "retry", "proceed"}:
            act = "stop"
        rsn = str(self.reason).replace("\x00", "").strip() if self.reason is not None else ""
        try:
            conf = float(self.confidence)
            if not math.isfinite(conf):
                conf = 0.0
            else:
                conf = max(0.0, min(1.0, conf))
        except (ValueError, TypeError, OverflowError):
            conf = 0.0
        object.__setattr__(self, "action", act)
        object.__setattr__(self, "reason", rsn)
        object.__setattr__(self, "confidence", conf)

    def can_retry(self) -> bool:
        return self.action in {"apply_verified_fix", "retry", "proceed"}

    def should_stop(self) -> bool:
        return self.action == "stop"

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "reason": self.reason,
            "verified_fix": self.verified_fix,
            "confidence": self.confidence,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RetryDecision:
        if not isinstance(data, Mapping):
            return cls(action="stop", reason="invalid decision data")
        return cls(
            action=str(data.get("action", "stop")),
            reason=str(data.get("reason", "")),
            verified_fix=data.get("verified_fix"),
            confidence=data.get("confidence", 0.0),
        )


def _redact_message(msg: str) -> str:
    if not isinstance(msg, str):
        msg = str(msg).replace("\x00", "") if msg is not None else ""
    else:
        msg = msg.replace("\x00", "")
    cleaned = re.sub(r"[a-zA-Z]:\\[^\s:\"']+", "[PATH]", msg)
    cleaned = re.sub(r"/[a-zA-Z0-9_\.-]+/[^\s:\"']+", "[PATH]", cleaned)
    cleaned = re.sub(r"(token|secret|key|password)[=:]\s*\S+", r"\1=[REDACTED]", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()[:256]


def _normalize_signature(msg: str) -> str:
    if not isinstance(msg, str):
        msg = str(msg).replace("\x00", "") if msg is not None else ""
    else:
        msg = msg.replace("\x00", "")
    norm = msg.lower()
    norm = re.sub(r"0x[0-9a-f]+", "", norm)
    norm = re.sub(r"\d+", "", norm)
    norm = re.sub(r"[^\w\s]", " ", norm)
    norm = " ".join(norm.split())
    if not norm:
        norm = "empty"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _classify_error(error_msg: str, timed_out: bool) -> str:
    if timed_out:
        return "TimeoutError"
    if not isinstance(error_msg, str):
        error_msg = str(error_msg).replace("\x00", "") if error_msg is not None else ""
    else:
        error_msg = error_msg.replace("\x00", "")
    low = error_msg.lower()
    if "lock" in low or "busy" in low:
        return "BusyLockError"
    if "syntax" in low or "parse" in low or "invalid syntax" in low:
        return "SyntaxError"
    if "config" in low:
        return "ConfigError"
    if "not found" in low or "filenotfound" in low:
        return "NotFoundError"
    if "permission" in low or "access denied" in low:
        return "PermissionError"
    if "connection" in low or "refused" in low or "network" in low:
        return "NetworkError"
    return "CommandExecutionError"


def _extract_root_cause_and_fix(error_msg: str, tool_name: str = "", timed_out: bool = False) -> tuple[str, str, float]:
    """Analyze error patterns to extract actionable root cause and resolution guidance."""
    if timed_out:
        return "operation exceeded deadline or hung", "increase timeout or check for blocking calls", 0.85

    match = re.search(r"No module named ['\"]?([a-zA-Z0-9_\.-]+)['\"]?", error_msg)
    if match:
        mod = match.group(1)
        return f"missing Python module '{mod}'", f"install '{mod}' or verify active virtual environment", 0.95

    match = re.search(r"(?:No such file or directory|cannot find the (?:path|file) specified)[:\s]*['\"]?([^\r\n'\"]+)", error_msg, re.IGNORECASE)
    if match:
        target = match.group(1).strip()
        return f"target path does not exist: {target}", f"ensure target path exists before accessing: {target}", 0.90

    match = re.search(r"missing script:\s*([a-zA-Z0-9_\.-]+)", error_msg, re.IGNORECASE)
    if match:
        script = match.group(1)
        return f"package.json missing script '{script}'", "check available npm scripts in package.json", 0.95

    low = error_msg.lower()
    if "database is locked" in low or "database table is locked" in low or "sqlite3.busyerror" in low:
        return "concurrent write lock contention on SQLite", "retry with busy backoff and avoid long-running transactions", 0.90

    if "permission denied" in low or "access is denied" in low:
        return "insufficient filesystem or execution permissions", "check file permissions or run in authorized directory", 0.85

    if "connection refused" in low or "actively refused" in low:
        return "target network service is offline or port is closed", "start backend service or verify configured port/URL", 0.90

    if "syntaxerror" in low or "invalid syntax" in low:
        return "source code syntax error", "check syntax at the reported line and column", 0.85

    match = re.search(r"(?:unrecognized option|unknown option|no such option|unexpected argument)[:\s]*['\"]?([^\r\n'\"]+)", error_msg, re.IGNORECASE)
    if match:
        flag = match.group(1).strip()
        return f"unrecognized command line flag '{flag}'", f"remove or correct flag '{flag}' using tool help", 0.90

    return "", "", 0.0


def _send_incident_webhooks(urls: list[str], payload: bytes) -> None:
    import urllib.request

    for url in urls:
        try:
            request = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "LocalAIHub-IncidentHook/1.0",
                },
            )
            with urllib.request.urlopen(request, timeout=3.0):
                # The response body is not part of the webhook contract.
                # Closing it here avoids buffering an unbounded remote body.
                pass
        except Exception as exc:
            # Keep delivery best-effort without exposing URLs, payloads or
            # untrusted exception text in logs.
            logger.warning("Incident webhook delivery failed (%s)", type(exc).__name__)


_MAX_PENDING_INCIDENT_WEBHOOKS = 32
_MAX_INCIDENT_WEBHOOK_PAYLOAD_BYTES = 128 * 1024
_MAX_INCIDENT_WEBHOOK_URLS = 16
_MAX_INCIDENT_WEBHOOK_URL_CHARS = 2048


class _IncidentWebhookDispatcher:
    """One daemon worker with bounded queued payloads for best-effort hooks."""

    def __init__(
        self,
        *,
        max_pending: int = _MAX_PENDING_INCIDENT_WEBHOOKS,
        max_payload_bytes: int = _MAX_INCIDENT_WEBHOOK_PAYLOAD_BYTES,
        sender: Callable[[list[str], bytes], None] = _send_incident_webhooks,
    ) -> None:
        if isinstance(max_pending, bool) or not isinstance(max_pending, int) or max_pending < 1:
            raise ValueError("max_pending must be a positive integer")
        if isinstance(max_payload_bytes, bool) or not isinstance(max_payload_bytes, int) or max_payload_bytes < 1:
            raise ValueError("max_payload_bytes must be a positive integer")
        self._jobs: queue.Queue[tuple[tuple[str, ...], bytes] | None] = queue.Queue(maxsize=max_pending)
        self._max_payload_bytes = max_payload_bytes
        self._sender = sender
        self._worker = threading.Thread(
            target=self._run, name="local-ai-incident-webhooks", daemon=True
        )
        self._worker.start()

    def submit(self, urls: Collection[str], payload: bytes) -> bool:
        if not urls or not isinstance(payload, bytes) or len(payload) > self._max_payload_bytes:
            return False
        try:
            self._jobs.put_nowait((tuple(urls), payload))
        except queue.Full:
            return False
        return True

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            try:
                if job is None:
                    return
                urls, payload = job
                self._sender(list(urls), payload)
            except Exception as exc:
                logger.warning("Incident webhook delivery failed (%s)", type(exc).__name__)
            finally:
                self._jobs.task_done()

    def close(self, timeout: float = 1.0) -> bool:
        try:
            self._jobs.put(None, timeout=max(0.0, timeout))
        except queue.Full:
            return False
        self._worker.join(max(0.0, timeout))
        return not self._worker.is_alive()


_incident_webhook_dispatcher: _IncidentWebhookDispatcher | None = None
_incident_webhook_dispatcher_lock = threading.Lock()


def _submit_incident_webhooks(urls: Collection[str], payload: bytes) -> bool:
    global _incident_webhook_dispatcher
    with _incident_webhook_dispatcher_lock:
        if _incident_webhook_dispatcher is None:
            try:
                _incident_webhook_dispatcher = _IncidentWebhookDispatcher()
            except Exception as exc:
                logger.warning("Incident webhook dispatch unavailable (%s)", type(exc).__name__)
                return False
        dispatcher = _incident_webhook_dispatcher
    return dispatcher.submit(urls, payload)


class IncidentStore:
    def __init__(self, state_store: AgentStateStore) -> None:
        self.state_store = state_store
        self._lock = threading.RLock()
        self._initialized = False
        self.webhook_urls: list[str] = []
        self._webhook_lock = threading.Lock()
        self._init_table()

    def register_webhook(self, url: str) -> bool:
        if not isinstance(url, str):
            return False
        clean = url.strip()
        if not clean or len(clean) > _MAX_INCIDENT_WEBHOOK_URL_CHARS:
            return False
        with self._webhook_lock:
            if clean in self.webhook_urls:
                return True
            if len(self.webhook_urls) >= _MAX_INCIDENT_WEBHOOK_URLS:
                return False
            self.webhook_urls.append(clean)
        return True

    def unregister_webhook(self, url: str) -> None:
        clean = url.strip()
        with self._webhook_lock:
            if clean in self.webhook_urls:
                self.webhook_urls.remove(clean)

    def _dispatch_webhooks(self, record_dict: dict[str, Any]) -> None:
        with self._webhook_lock:
            urls = list(self.webhook_urls)
        if not urls:
            return
        payload = json_dumps(record_dict, default=str).encode("utf-8")
        try:
            accepted = _submit_incident_webhooks(urls, payload)
        except Exception as exc:
            logger.warning("Incident webhook dispatch unavailable (%s)", type(exc).__name__)
            return
        if not accepted:
            logger.warning("Incident webhook delivery skipped (queue or payload bound reached)")

    def _init_table(self) -> None:
        if self._initialized or not self.state_store.enabled:
            return
        with self._lock:
            if self._initialized or not self.state_store.enabled:
                return
            self.state_store._ensure_schema()

            def _setup() -> None:
                # Snapshot drift from another initializer is a transient busy
                # result and belongs inside the existing bounded retry budget.
                self.state_store._preflight_schema_read_only()
                con = connect_sqlite(self.state_store.db_path)
                try:
                    with write_transaction(
                        con,
                        max_duration_seconds=5.0,
                        rollback_label="agent incident schema initialization",
                    ):
                        con.execute(
                            """
                            CREATE TABLE IF NOT EXISTS agent_incidents (
                                incident_id TEXT PRIMARY KEY,
                                operation_class TEXT NOT NULL,
                                error_class TEXT NOT NULL,
                                signature_hash TEXT NOT NULL,
                                redacted_message TEXT NOT NULL,
                                state_revision TEXT NOT NULL,
                                attempts INTEGER NOT NULL,
                                evidence_ids TEXT NOT NULL,
                                root_cause TEXT,
                                verified_fix TEXT,
                                confidence REAL NOT NULL,
                                resolved INTEGER NOT NULL,
                                created_at REAL NOT NULL,
                                updated_at REAL NOT NULL,
                                expires_at REAL,
                                affected_paths TEXT NOT NULL DEFAULT '[]',
                                ignored INTEGER NOT NULL DEFAULT 0,
                                repository_key TEXT NOT NULL DEFAULT ''
                            );
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_incidents_fp
                            ON agent_incidents (error_class, operation_class, signature_hash, state_revision);
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_incidents_lookup
                            ON agent_incidents (operation_class, signature_hash, state_revision, updated_at DESC);
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_incidents_recent
                            ON agent_incidents (operation_class, signature_hash, updated_at DESC);
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_incidents_scope
                            ON agent_incidents (repository_key, ignored, updated_at DESC);
                            """
                        )
                        # FTS index is temporary and built by find_negative_knowledge.
                finally:
                    con.close()
            with self.state_store._schema_init_lock:
                retry_busy(_setup, retries=5, base_delay_seconds=0.02)
            with closing(connect_sqlite(self.state_store.db_path, read_only=True)) as con:
                placeholder = con.execute(
                    "SELECT 1 FROM agent_incidents "
                    "WHERE lower(trim(coalesce(verified_fix, ''))) IN "
                    "('resolved', 'resolved by operator', 'manual fix applied', "
                    "'operator cleared unresolved incidents', 'operator manual resolve') LIMIT 1"
                ).fetchone()
            if placeholder:
                raise RuntimeError(
                    "agent incident state contains a retired verified_fix placeholder; "
                    "run the state updater migration"
                )
            self._initialized = True

    def _canonical_project_incident(
        self,
        root: str | Path,
        *,
        incident_id: str | None = None,
        fingerprint: IncidentFingerprint | None = None,
    ) -> IncidentRecord | None:
        from .agent_task_models import _canonical_repository_root

        root_path = Path(root).expanduser()
        if not root_path.is_dir():
            return None
        project_root = Path(_canonical_repository_root(root_path))
        project_file = project_root / ".local-ai-hub" / "project.json"
        if not project_file.is_file():
            return None

        from .repo_knowledge import RepoKnowledgeStore
        from .repo_project_incidents import canonical_project_operation_class, list_project_incidents

        manifest, _ = RepoKnowledgeStore(project_root, read_only=True).manifest()
        if manifest.get("mode") != "shared":
            raise ValueError("project incidents require shared Git-backed Agent OS storage")
        operation_class = (
            canonical_project_operation_class(fingerprint.operation_class) if fingerprint else None
        )
        matches = [
            item for item in list_project_incidents(project_root)
            if item.get("project_id") == manifest["project_id"]
            and (incident_id is None or item.get("id") == incident_id)
            and (
                fingerprint is None
                or (
                    item.get("payload", {}).get("operation_class") == operation_class
                    and item.get("payload", {}).get("error_class") == fingerprint.error_class
                    and item.get("payload", {}).get("signature_hash") == fingerprint.signature_hash
                )
            )
        ]
        if len(matches) > 1:
            raise ValueError("canonical project has conflicting incidents for the same identity")
        if not matches:
            if incident_id is not None:
                raise KeyError(f"Incident {incident_id} not found in canonical project state")
            return None

        payload = matches[0]["payload"]
        repository_key = _incident_scope_key("repository", manifest["project_id"])
        local = self.get(str(payload["incident_id"]))
        if (
            local is None
            or local.repository_key != repository_key
            or local.fingerprint != IncidentFingerprint.from_dict(payload)
        ):
            local = None
        return IncidentRecord(
            incident_id=str(payload["incident_id"]),
            fingerprint=IncidentFingerprint.from_dict(payload),
            operation_class=str(payload["operation_class"]),
            error_class=str(payload["error_class"]),
            redacted_message=str(payload.get("redacted_message", "")),
            state_revision=str(payload.get("state_revision", "")),
            attempts=local.attempts if local else 1,
            evidence_ids=local.evidence_ids if local else (),
            root_cause=payload.get("root_cause") or None,
            verified_fix=payload.get("verified_fix") or None,
            confidence=payload.get("confidence", 0.0),
            resolved=payload.get("resolved") is True,
            ignored=payload.get("ignored") is True,
            created_at=payload.get("created_at", 0.0),
            updated_at=payload.get("updated_at", 0.0),
            expires_at=payload.get("expires_at"),
            affected_paths=tuple(payload.get("affected_paths", ())),
            repository_key=repository_key,
        )

    def _publish_project_incident(self, record: IncidentRecord, root: str) -> IncidentRecord:
        """Write the redacted shared-project incident before its local projection."""
        root_path = Path(root).expanduser()
        if root_path.is_symlink() or getattr(root_path, "is_junction", lambda: False)():
            raise ValueError("incident repository root cannot be a link")
        if not root_path.is_dir():
            return record
        project_file = root_path.resolve(strict=True) / ".local-ai-hub" / "project.json"
        if not project_file.is_file():
            return record
        from .repo_knowledge import RepoKnowledgeStore
        from .repo_project_incidents import (
            build_project_incident_record,
            canonical_project_operation_class,
            list_project_incidents,
        )

        repo = RepoKnowledgeStore(project_file.parent.parent)
        manifest, _ = repo.manifest()
        if manifest.get("mode") != "shared":
            raise ValueError("project incidents require shared Git-backed Agent OS storage")
        operation_class = canonical_project_operation_class(record.operation_class)
        matches = [item for item in list_project_incidents(project_file.parent.parent)
                   if item.get("project_id") == manifest["project_id"]
                   and item.get("payload", {}).get("operation_class") == operation_class
                   and item.get("payload", {}).get("error_class") == record.error_class
                   and item.get("payload", {}).get("signature_hash") == record.fingerprint.signature_hash]
        if len(matches) > 1:
            raise ValueError("canonical project has conflicting incidents for the same signature")
        incident_id = matches[0]["id"] if matches else "inc-" + hashlib.sha256(
            json_dumps([
                manifest["project_id"], operation_class, record.error_class,
                record.fingerprint.signature_hash,
            ], sort_keys=True).encode("utf-8")
        ).hexdigest()[:24]
        existing = repo.get("incident", incident_id, verify_sources=False) if matches else None
        if existing is not None:
            canonical_created_at = existing["record"].get("payload", {}).get("created_at")
            if isinstance(canonical_created_at, (int, float)) and not isinstance(canonical_created_at, bool):
                record = replace(record, created_at=float(canonical_created_at))
        # Local incident projections use the shared project identity, just as
        # canonical lookups and projection rebuilds do.
        repository_key = _incident_scope_key("repository", manifest["project_id"])
        if incident_id != record.incident_id or record.repository_key != repository_key:
            record = replace(record, incident_id=incident_id, repository_key=repository_key)
        candidate = build_project_incident_record(repo, {
            "incident_id": record.incident_id,
            "operation_class": operation_class,
            "error_class": record.error_class,
            "signature_hash": record.fingerprint.signature_hash,
            "state_revision": record.state_revision,
            "resolved": record.resolved,
            "ignored": record.ignored,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "expires_at": record.expires_at,
            "redacted_message": record.redacted_message,
            "root_cause": record.root_cause or "",
            "verified_fix": record.verified_fix or "",
            "confidence": record.confidence,
            "affected_paths": record.affected_paths,
        }, provenance={"origin_kind": "runtime_incident"})
        if existing is not None and existing["record"].get("payload") == candidate.get("payload"):
            return record
        result = repo.save(
            candidate,
            expected_revision=existing["revision"] if existing else "",
            owner="agent-incident-capture",
            idempotency_key=f"incident-{record.incident_id}-{record.updated_at:.6f}",
            authorize_write=lambda: True,
        )
        if result.get("success") is not True:
            raise RuntimeError("canonical project incident publication failed")
        return record

    def capture(self, outcome: ToolOutcome) -> IncidentRecord | None:
        if outcome.policy_blocked or outcome.cancelled:
            return None

        # Succeeded without errors
        if not outcome.error and outcome.exit_code == 0 and not outcome.timed_out:
            return None

        redacted = _redact_message(outcome.error or f"exit code {outcome.exit_code}")
        sig_hash = _normalize_signature(redacted)
        err_class = _classify_error(redacted, outcome.timed_out)
        from .repo_project_incidents import canonical_project_operation_class

        op_class = canonical_project_operation_class(outcome.tool_name)
        fp = IncidentFingerprint(
            error_class=err_class,
            operation_class=op_class,
            signature_hash=sig_hash,
        )

        meta = outcome.metadata if isinstance(outcome.metadata, Mapping) else {}
        meta_rc = str(meta.get("root_cause") or "")
        meta_fix = str(meta.get("verified_fix") or "")
        if meta_fix and not _has_concrete_verified_fix(meta_fix):
            raise ValueError("verified_fix must describe a concrete verified fix")
        try:
            meta_conf_val = float(meta.get("confidence") or 0.0)
            meta_conf = meta_conf_val if math.isfinite(meta_conf_val) else 0.0
        except (ValueError, TypeError):
            meta_conf = 0.0
        repository_key = _incident_scope_key(
            "repository", outcome.repository_root or meta.get("repository_root")
        )
        project_root = str(outcome.repository_root or meta.get("repository_root") or "")
        auto_rc, _auto_fix, auto_conf = _extract_root_cause_and_fix(outcome.error, outcome.tool_name, outcome.timed_out)
        eff_rc = meta_rc or auto_rc or None
        eff_fix = meta_fix or None
        eff_conf = max(meta_conf, auto_conf)

        # Extract affected paths from outcome or heuristically from error/command
        paths: set[str] = set(outcome.affected_paths)
        if not paths and outcome.metadata.get("affected_paths"):
            for p in outcome.metadata["affected_paths"]:
                paths.add(str(p))
        if not paths:
            found = re.findall(r"[\w\./\\-]+\.(?:py|js|ts|tsx|jsx|rs|go|c|cpp|h|cs|php|java|rb|json|toml|yaml|yml)", outcome.error + " " + outcome.command)
            paths.update(p.replace("\\", "/").strip("./") for p in found if not p.startswith("http"))
        affected = tuple(sorted(paths))

        now = time.time()
        self._init_table()

        def _fetch_existing() -> Any:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                return con.execute(
                    """
                    SELECT incident_id, state_revision, attempts, root_cause, verified_fix, confidence,
                           affected_paths, ignored, resolved, created_at
                    FROM agent_incidents
                    WHERE error_class = ? AND operation_class = ? AND signature_hash = ?
                      AND repository_key = ?
                    ORDER BY updated_at DESC, incident_id DESC LIMIT 1
                    """,
                    (err_class, op_class, sig_hash, repository_key),
                ).fetchone()

        row = retry_busy(_fetch_existing, retries=5, base_delay_seconds=0.02)
        if project_root:
            canonical_project = (Path(project_root).expanduser() / ".local-ai-hub" / "project.json").is_file()
            canonical = self._canonical_project_incident(project_root, fingerprint=fp)
            if canonical is None and canonical_project:
                row = None
            elif canonical is not None:
                local_attempts = int(row[2]) if row and row[0] == canonical.incident_id else 0
                row = (
                    canonical.incident_id, canonical.state_revision, local_attempts,
                    canonical.root_cause, canonical.verified_fix, canonical.confidence,
                    json_dumps(list(canonical.affected_paths)), int(canonical.ignored),
                    int(canonical.resolved), canonical.created_at,
                )

        if row:
            inc_id = str(row[0])
            old_rc, old_fix, old_conf = row[3], row[4], row[5]
            old_aff = tuple(json.loads(row[6]) if row[6] else ())
            was_resolved = bool(row[8])
            new_attempts = int(row[2]) + 1
            updated = IncidentRecord(
                incident_id=inc_id,
                fingerprint=fp,
                operation_class=op_class,
                error_class=err_class,
                redacted_message=redacted,
                state_revision=outcome.state_revision,
                attempts=new_attempts,
                evidence_ids=outcome.evidence_ids,
                root_cause=eff_rc or old_rc,
                verified_fix=eff_fix or (None if was_resolved else old_fix),
                confidence=eff_conf if was_resolved else max(eff_conf, float(old_conf or 0.0)),
                resolved=False,
                ignored=bool(row[7]),
                created_at=float(row[9]),
                updated_at=now,
                affected_paths=affected or old_aff,
                repository_key=repository_key,
            )
            if project_root:
                updated = self._publish_project_incident(updated, project_root)
            event = AgentEvent.create(
                stream_id=f"incident:{inc_id}",
                kind="incident.repeated",
                payload={"attempts": new_attempts, "updated_at": now},
                idempotency_key=f"inc_rep_{inc_id}_{new_attempts}",
                actor="system",
            )
            self.state_store.append(event)
            self._save_record(updated)
            return updated

        new_id = f"inc_{uuid.uuid4().hex[:12]}"
        record = IncidentRecord(
            incident_id=new_id,
            fingerprint=fp,
            operation_class=op_class,
            error_class=err_class,
            redacted_message=redacted,
            state_revision=outcome.state_revision,
            attempts=1,
            evidence_ids=outcome.evidence_ids,
            root_cause=eff_rc,
            verified_fix=eff_fix,
            confidence=eff_conf,
            created_at=now,
            updated_at=now,
            affected_paths=affected,
            repository_key=repository_key,
        )
        if project_root:
            record = self._publish_project_incident(record, project_root)

        event = AgentEvent.create(
            stream_id=f"incident:{new_id}",
            kind="incident.captured",
            payload=record.to_dict(),
            idempotency_key=f"inc_cap_{new_id}",
            actor="system",
        )
        self.state_store.append(event)
        self._save_record(record)
        self._dispatch_webhooks(record.to_dict())
        return record

    def resolve(
        self,
        incident_id: str,
        *,
        verified_fix: str,
        confidence: float = 1.0,
        root_cause: str | None = None,
        root: str = "",
    ) -> IncidentRecord:
        if not _has_concrete_verified_fix(verified_fix):
            raise ValueError("verified_fix must describe a concrete verified fix")
        record = self._canonical_project_incident(root, incident_id=incident_id) if root else None
        if record is None:
            record = self.get(incident_id)
        if not record:
            raise KeyError(f"Incident {incident_id} not found")

        resolved_rec = IncidentRecord(
            incident_id=record.incident_id,
            fingerprint=record.fingerprint,
            operation_class=record.operation_class,
            error_class=record.error_class,
            redacted_message=record.redacted_message,
            state_revision=record.state_revision,
            attempts=record.attempts,
            evidence_ids=record.evidence_ids,
            root_cause=root_cause or record.root_cause,
            verified_fix=verified_fix,
            confidence=float(confidence),
            resolved=True,
            ignored=False,
            created_at=record.created_at,
            updated_at=time.time(),
            expires_at=record.expires_at,
            affected_paths=record.affected_paths,
            repository_key=record.repository_key,
        )
        if root:
            resolved_rec = self._publish_project_incident(resolved_rec, root)

        event = AgentEvent.create(
            stream_id=f"incident:{incident_id}",
            kind="incident.resolved",
            payload={"verified_fix": verified_fix, "confidence": confidence, "root_cause": root_cause},
            idempotency_key=f"inc_res_{incident_id}_{int(time.time())}",
            actor="agent",
        )
        self.state_store.append(event)
        self._init_table()
        with closing(connect_sqlite(self.state_store.db_path)) as con:
            with con:
                con.execute(
                    """
                    UPDATE agent_incidents
                    SET root_cause = COALESCE(?, root_cause), verified_fix = ?, confidence = ?,
                        resolved = 1, ignored = 0, updated_at = ?
                    WHERE operation_class = ? AND error_class = ? AND signature_hash = ? AND repository_key = ?
                    """,
                    (
                        resolved_rec.root_cause, resolved_rec.verified_fix, resolved_rec.confidence,
                        resolved_rec.updated_at, record.operation_class, record.error_class,
                        record.fingerprint.signature_hash, record.repository_key,
                    ),
                )
        return self.get(incident_id) or resolved_rec

    def resolve_all(self, *, timeout_seconds: float = 2.0) -> int:
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return 0
        timeout_seconds = max(0.01, min(10.0, float(timeout_seconds)))
        deadline = time.monotonic() + timeout_seconds
        self._init_table()
        self.state_store._ensure_schema()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("incident resolution time budget exceeded")
        connection_timeout = min(1.0, remaining)
        now = time.time()
        event_to_publish: AgentEvent | None = None
        try:
            with closing(connect_sqlite(self.state_store.db_path, timeout_seconds=connection_timeout)) as con:
                con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
                try:
                    with con:
                        cur = con.execute(
                            """
                            UPDATE agent_incidents
                            SET resolved = 1, ignored = 0, verified_fix = NULL, updated_at = ?
                            WHERE resolved = 0
                            """,
                            (now,),
                        )
                        count = cur.rowcount
                        if count > 0:
                            event = AgentEvent.create(
                                stream_id="incident:all",
                                kind="incident.all_resolved",
                                payload={"resolved_count": count},
                                idempotency_key=f"inc_res_all_{uuid.uuid4().hex}",
                                actor="operator",
                            )
                            appended = self.state_store.append_in_transaction(con, event)
                            if appended.retryable:
                                raise TimeoutError("incident resolution event append timed out")
                            if appended.error:
                                raise RuntimeError(appended.error)
                            if not appended.duplicate:
                                event_to_publish = appended.event
                        if time.monotonic() >= deadline:
                            raise TimeoutError("incident resolution time budget exceeded")
                finally:
                    con.set_progress_handler(None, 0)
        except Exception as exc:
            message = str(exc).lower()
            if isinstance(exc, TimeoutError) or time.monotonic() >= deadline or "interrupt" in message or "locked" in message or "busy" in message:
                raise TimeoutError("incident resolution time budget exceeded") from exc
            raise
        # The durable commit is final; publish wakes live streams and cannot change its outcome.
        if event_to_publish is not None:
            try:
                self.state_store._publish(event_to_publish)
            except Exception:
                pass
        return count

    def set_ignored(self, incident_id: str, ignored: bool = True, *, root: str) -> IncidentRecord:
        record = self.get(incident_id)
        if not record:
            raise KeyError(f"Incident {incident_id} not found")

        ignored = bool(ignored)
        now = time.time()
        self._publish_project_incident(replace(record, ignored=ignored, updated_at=now), root)
        action = "ignored" if ignored else "unignored"
        event = AgentEvent.create(
            stream_id=f"incident:{incident_id}",
            kind=f"incident.{action}",
            payload={"ignored": ignored, "updated_at": now},
            idempotency_key=f"inc_{action}_{incident_id}_{uuid.uuid4().hex}",
            actor="agent",
        )
        self.state_store.append(event)
        with closing(connect_sqlite(self.state_store.db_path)) as con:
            with con:
                con.execute(
                    """
                    UPDATE agent_incidents SET ignored = ?, updated_at = ?
                    WHERE operation_class = ? AND error_class = ? AND signature_hash = ? AND repository_key = ?
                    """,
                    (
                        1 if ignored else 0, now, record.operation_class, record.error_class,
                        record.fingerprint.signature_hash, record.repository_key,
                    ),
                )
        return self.get(incident_id) or record

    def retry_decision(
        self,
        fingerprint: IncidentFingerprint,
        state_revision: str,
        *,
        root: str,
    ) -> RetryDecision:
        if not isinstance(root, str) or not root or root != root.strip() or "\x00" in root:
            raise ValueError("root must be a canonical non-empty string")
        try:
            from .repo_project_incidents import list_project_incidents
            from .repo_project_incidents import canonical_project_operation_class
            from .repo_plan.schema_validation import RepoPlanValidationError

            operation_class = canonical_project_operation_class(fingerprint.operation_class)
            project_id = project_scope_id(Path(root))
            matches = [
                item.get("payload", {})
                for item in list_project_incidents(root)
                if item.get("project_id") == project_id
                and item.get("payload", {}).get("ignored") is not True
                and (
                    item.get("payload", {}).get("expires_at") is None
                    or item["payload"]["expires_at"] > time.time()
                )
                and item.get("payload", {}).get("operation_class") == operation_class
                and item.get("payload", {}).get("error_class") == fingerprint.error_class
                and item.get("payload", {}).get("signature_hash") == fingerprint.signature_hash
            ]
        except (OSError, RuntimeError, TypeError, ValueError, RepoPlanValidationError):
            return RetryDecision(action="stop", reason="canonical incident inventory unavailable")

        if not matches:
            return RetryDecision(action="proceed", reason="no prior incidents found")
        if len({(
            item.get("resolved"), item.get("verified_fix"), item.get("confidence", 1.0),
            item.get("state_revision"),
        ) for item in matches}) > 1:
            return RetryDecision(action="stop", reason="conflicting canonical incidents require review")
        incident = matches[-1]
        rev = incident.get("state_revision")
        fix = incident.get("verified_fix")
        confidence = incident.get("confidence", 1.0)
        resolved = incident.get("resolved") is True
        if resolved and fix and confidence >= 0.8:
            return RetryDecision(
                action="apply_verified_fix",
                reason="verified fix exists with high confidence",
                verified_fix=fix,
                confidence=confidence,
            )
        if not resolved:
            if rev and rev == state_revision:
                return RetryDecision(
                    action="stop",
                    reason=f"negative knowledge: identical error failed on unchanged revision {state_revision}",
                )
            if not rev:
                return RetryDecision(action="proceed", reason="canonical incident has no source revision")
            return RetryDecision(
                action="retry",
                reason=f"state revision changed from {rev} to {state_revision}",
            )

        return RetryDecision(action="proceed", reason="no blocking incidents")

    def get(self, incident_id: str) -> IncidentRecord | None:
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return None
        self._init_table()
        def _fetch_record() -> Any:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                return con.execute(
                    """
                    SELECT incident_id, operation_class, error_class, signature_hash, redacted_message,
                           state_revision, attempts, evidence_ids, root_cause, verified_fix,
                           confidence, resolved, created_at, updated_at, expires_at, affected_paths, ignored,
                           repository_key
                    FROM agent_incidents
                    WHERE incident_id = ?
                    """,
                    (incident_id,),
                ).fetchone()

        row = retry_busy(_fetch_record, retries=5, base_delay_seconds=0.02)
        if not row:
            return None
        return self._row_to_record(row)

    def list_incidents(
        self,
        resolved: bool | None = None,
        limit: int = 100,
        status: str | None = None,
        *,
        root: str | None = None,
    ) -> list[IncidentRecord]:
        repository_key = None
        if root is not None:
            if (
                not isinstance(root, str) or not root or root != root.strip() or "\x00" in root
            ):
                raise ValueError("root must be a canonical non-empty string")
            repository_key = _incident_scope_key("repository", root)
            if not repository_key:
                return []
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return []
        if isinstance(resolved, str):
            resolved_norm = resolved.strip().lower()
            if resolved_norm in {"true", "1", "yes", "resolved"}:
                resolved = True
            elif resolved_norm in {"false", "0", "no", "unresolved"}:
                resolved = False
            else:
                resolved = None
        self._init_table()
        if root is not None:
            project_root = Path(root).expanduser().resolve(strict=True)
            project_file = project_root / ".local-ai-hub" / "project.json"
            if project_file.is_file():
                from .repo_knowledge import RepoKnowledgeStore
                from .repo_agent_state import rebuild_agent_state_projection

                manifest, _ = RepoKnowledgeStore(project_root, read_only=True).manifest()
                if manifest.get("mode") != "shared":
                    raise ValueError("project incidents require shared Git-backed Agent OS storage")
                rebuilt = rebuild_agent_state_projection(project_root, self.state_store.db_path.parent)
                if rebuilt.get("success") is not True:
                    raise ValueError("canonical project incident inventory is unavailable")
        def _fetch_list() -> list[Any]:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                query = """
                    WITH ranked AS (
                        SELECT incident_id, operation_class, error_class, signature_hash, redacted_message,
                               state_revision,
                               SUM(attempts) OVER (PARTITION BY operation_class, error_class, signature_hash, repository_key) AS attempts,
                               evidence_ids, root_cause, verified_fix, confidence, resolved, created_at,
                               updated_at, expires_at, affected_paths, ignored, repository_key,
                               ROW_NUMBER() OVER (
                                   PARTITION BY operation_class, error_class, signature_hash, repository_key
                                   ORDER BY updated_at DESC, incident_id DESC
                               ) AS row_num
                        FROM agent_incidents
                    )
                    SELECT incident_id, operation_class, error_class, signature_hash, redacted_message,
                           state_revision, attempts, evidence_ids, root_cause, verified_fix, confidence,
                           resolved, created_at, updated_at, expires_at, affected_paths, ignored,
                           repository_key
                    FROM ranked WHERE row_num = 1
                """
                params: list[Any] = []
                filters: list[str] = []
                if repository_key is not None:
                    filters.append("repository_key = ?")
                    params.append(repository_key)
                if resolved is not None:
                    filters.append("resolved = ?")
                    params.append(1 if resolved else 0)
                status_norm = str(status or "").strip().lower()
                if status_norm not in {"", "ignored", "resolved", "unresolved"}:
                    status_norm = ""
                if status_norm == "ignored":
                    filters.append("ignored = 1")
                elif status_norm == "resolved":
                    filters.extend(("ignored = 0", "resolved = 1"))
                elif status_norm == "unresolved":
                    filters.extend(("ignored = 0", "resolved = 0"))
                if filters:
                    query += " AND " + " AND ".join(filters)
                query += " ORDER BY updated_at DESC LIMIT ?"
                params.append(max(1, int(limit)))
                cur = con.execute(query, tuple(params))
                return cur.fetchall()

        rows = retry_busy(_fetch_list, retries=5, base_delay_seconds=0.02)
        return [self._row_to_record(r) for r in rows]

    def has_incidents(self) -> bool:
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return False
        self._init_table()

        def _check() -> bool:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                row = con.execute("SELECT 1 FROM agent_incidents LIMIT 1").fetchone()
                return row is not None

        return retry_busy(_check, retries=5, base_delay_seconds=0.02)

    def incident_count(self, resolved: bool | None = None) -> int:
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return 0
        self._init_table()

        def _count() -> int:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                if resolved is None:
                    row = con.execute("SELECT COUNT(*) FROM agent_incidents").fetchone()
                else:
                    val = 1 if resolved else 0
                    row = con.execute(
                        "SELECT COUNT(*) FROM agent_incidents WHERE "
                        "resolved = ?", (val,)
                    ).fetchone()
                return int(row[0]) if row else 0

        return retry_busy(_count, retries=5, base_delay_seconds=0.02)

    def summary_count(self) -> int:
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return 0
        self._init_table()

        def _count() -> int:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                row = con.execute(
                    "SELECT COUNT(1) FROM ("
                    "SELECT 1 FROM agent_incidents "
                    "GROUP BY operation_class, error_class, signature_hash, repository_key"
                    ")"
                ).fetchone()
                return int(row[0]) if row else 0

        return retry_busy(_count, retries=5, base_delay_seconds=0.02)

    def _save_record(self, record: IncidentRecord) -> None:
        if not self.state_store.enabled:
            return
        self._init_table()

        def _do_save() -> None:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                with write_transaction(con):
                    con.execute(
                        """
                        INSERT INTO agent_incidents (
                            incident_id, operation_class, error_class, signature_hash,
                            redacted_message, state_revision, attempts, evidence_ids,
                            root_cause, verified_fix, confidence, resolved,
                            created_at, updated_at, expires_at, affected_paths, ignored,
                            repository_key
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(incident_id) DO UPDATE SET
                            redacted_message = excluded.redacted_message,
                            state_revision = excluded.state_revision,
                            attempts = excluded.attempts,
                            evidence_ids = excluded.evidence_ids,
                            root_cause = excluded.root_cause,
                            verified_fix = excluded.verified_fix,
                            confidence = excluded.confidence,
                            resolved = excluded.resolved,
                            ignored = excluded.ignored,
                            updated_at = excluded.updated_at,
                            expires_at = excluded.expires_at,
                            affected_paths = excluded.affected_paths,
                            repository_key = excluded.repository_key
                        """,
                        (
                            record.incident_id,
                            record.operation_class,
                            record.error_class,
                            record.fingerprint.signature_hash,
                            record.redacted_message,
                            record.state_revision,
                            record.attempts,
                            json_dumps(list(record.evidence_ids)),
                            record.root_cause,
                            record.verified_fix,
                            record.confidence,
                            1 if record.resolved else 0,
                            record.created_at,
                            record.updated_at,
                            record.expires_at,
                            json_dumps(list(record.affected_paths)),
                            1 if record.ignored else 0,
                            record.repository_key,
                        ),
                    )
            finally:
                con.close()

        retry_busy(_do_save, retries=5, base_delay_seconds=0.02)

    def _row_to_record(self, row: tuple[Any, ...]) -> IncidentRecord:
        (
            incident_id,
            operation_class,
            error_class,
            signature_hash,
            redacted_message,
            state_revision,
            attempts,
            evidence_ids_raw,
            root_cause,
            verified_fix,
            confidence,
            resolved_val,
            created_at,
            updated_at,
            expires_at,
        ) = row[:15]
        if len(row) != 18:
            raise ValueError("incident row must use the current single-owner schema")
        affected_paths_raw, ignored_val, repository_key = row[15:]
        try:
            aff_paths = tuple(json.loads(affected_paths_raw) if affected_paths_raw else ())
        except Exception:
            aff_paths = ()
        try:
            ev_ids = tuple(json.loads(evidence_ids_raw) if evidence_ids_raw else ())
        except Exception:
            ev_ids = ()
        fp = IncidentFingerprint(
            error_class=str(error_class or "unknown"),
            operation_class=str(operation_class or "command"),
            signature_hash=str(signature_hash or ""),
        )
        return IncidentRecord(
            incident_id=str(incident_id or ""),
            fingerprint=fp,
            operation_class=str(operation_class or "command"),
            error_class=str(error_class or "unknown"),
            redacted_message=str(redacted_message or ""),
            state_revision=str(state_revision or ""),
            attempts=attempts,
            evidence_ids=ev_ids,
            root_cause=root_cause,
            verified_fix=verified_fix,
            confidence=confidence,
            resolved=bool(resolved_val),
            ignored=bool(ignored_val),
            created_at=created_at,
            updated_at=updated_at,
            expires_at=expires_at,
            affected_paths=aff_paths,
            repository_key=repository_key,
        )

    def find_regressions(self, paths: Collection[str], *, root: str, state_revision: str | None = None) -> list[dict[str, Any]]:
        from .process_utils import is_rooted_path
        if not isinstance(root, str) or not root or root != root.strip() or "\x00" in root or not is_rooted_path(root):
            raise ValueError("root must be an explicit absolute repository root")
        repository_key = _incident_scope_key("repository", root)
        if not repository_key:
            return []
        if not self.state_store.enabled or not self.state_store.db_path.exists() or not paths:
            return []
        self._init_table()
        norm_targets = [p.replace("\\", "/").strip("/").lower() for p in paths if p]
        if not norm_targets:
            return []
        con = connect_sqlite(self.state_store.db_path)
        try:
            cur = con.execute(
                """
                WITH ranked AS (
                    SELECT incident_id, operation_class, error_class, signature_hash, redacted_message,
                           state_revision, root_cause, verified_fix, confidence,
                           SUM(attempts) OVER (
                               PARTITION BY operation_class, error_class, signature_hash, repository_key
                           ) AS attempts,
                           affected_paths, updated_at, ignored, resolved,
                           ROW_NUMBER() OVER (
                               PARTITION BY operation_class, error_class, signature_hash, repository_key
                               ORDER BY updated_at DESC, incident_id DESC
                           ) AS row_num
                    FROM agent_incidents WHERE repository_key = ?
                )
                SELECT incident_id, operation_class, error_class, redacted_message,
                       state_revision, root_cause, verified_fix, confidence, attempts, affected_paths, updated_at
                FROM ranked
                WHERE row_num = 1 AND resolved = 1 AND verified_fix IS NOT NULL
                  AND trim(verified_fix) <> ''
                  AND confidence >= 0.6 AND ignored = 0
                ORDER BY updated_at DESC
                """, (repository_key,)
            )
            regressions: list[dict[str, Any]] = []
            for row in cur.fetchall():
                inc_id, op, err_cls, msg, rev, rc, fix, conf, attempts, aff_raw, updated_at = row
                if state_revision is not None and str(rev or "") != str(state_revision):
                    continue
                aff_paths = json.loads(aff_raw) if aff_raw else []
                matched = False
                for p in aff_paths:
                    norm_p = str(p).replace("\\", "/").strip("/").lower()
                    for target in norm_targets:
                        if (
                            norm_p == target
                            or norm_p.endswith("/" + target)
                            or target.endswith("/" + norm_p)
                            or (norm_p.split("/")[-1] == target.split("/")[-1] and len(target.split("/")[-1]) > 3)
                        ):
                            matched = True
                            break
                    if matched:
                        break
                if matched:
                    regressions.append({
                        "incident_id": inc_id,
                        "error_class": err_cls,
                        "operation_class": op,
                        "redacted_message": msg,
                        "root_cause": rc or "",
                        "verified_fix": fix or "",
                        "confidence": float(conf or 0.0),
                        "affected_paths": aff_paths,
                        "attempts": int(attempts or 1),
                        "updated_at": float(updated_at or 0.0),
                    })
            return regressions
        finally:
            con.close()

    def find_negative_knowledge(
        self,
        query: str,
        limit: int = 100,
        *,
        root: str,
    ) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip() or "\x00" in query:
            raise ValueError("query must be a non-empty string without NUL bytes")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer from 1 to 100")
        if (
            not isinstance(root, str) or not root or root != root.strip() or "\x00" in root
        ):
            raise ValueError("root must be a canonical non-empty string")
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return []
        self._init_table()
        repository_key = _incident_scope_key("repository", root)
        if not repository_key:
            return []
        scope_params = (repository_key,)
        con = connect_sqlite(self.state_store.db_path)
        try:
            search_terms = _incident_search_terms(query)
            candidate_limit = max(200, limit * 10)
            fts_available = False
            if search_terms:
                try:
                    con.execute(
                        """
                        CREATE VIRTUAL TABLE temp.agent_incidents_query_fts USING fts5(
                            operation_class, error_class, redacted_message,
                            root_cause, verified_fix, affected_paths, suggested_fix
                        )
                        """
                    )
                    con.create_function(
                        "incident_suggested_fix",
                        3,
                        lambda message, operation, error: _extract_root_cause_and_fix(
                            message or "", operation or "", error == "TimeoutError"
                        )[1],
                        deterministic=True,
                    )
                    con.execute(
                        """
                        INSERT INTO temp.agent_incidents_query_fts (
                            rowid, operation_class, error_class, redacted_message,
                            root_cause, verified_fix, affected_paths, suggested_fix
                        )
                        SELECT rowid, operation_class, error_class, redacted_message,
                               root_cause, verified_fix, affected_paths,
                               incident_suggested_fix(redacted_message, operation_class, error_class)
                        FROM (
                            SELECT rowid, operation_class, error_class, signature_hash,
                                   redacted_message, root_cause, verified_fix, affected_paths,
                                   ignored, expires_at,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY operation_class, error_class, signature_hash, repository_key
                                       ORDER BY updated_at DESC, incident_id DESC
                                   ) AS row_num
                            FROM agent_incidents
                            WHERE repository_key = ?
                        )
                        WHERE ignored = 0 AND row_num = 1
                          AND (expires_at IS NULL OR expires_at > ?)
                        """,
                        (*scope_params, time.time()),
                    )
                    fts_available = True
                except sqlite3.OperationalError as exc:
                    if "no such module: fts5" not in str(exc).casefold():
                        raise
            if fts_available:
                cur = con.execute(
                    """
                    WITH ranked AS (
                        SELECT rowid AS row_id, incident_id, operation_class, error_class,
                               signature_hash, redacted_message, state_revision, root_cause,
                               verified_fix, confidence,
                               SUM(attempts) OVER (
                                   PARTITION BY operation_class, error_class, signature_hash
                               ) AS attempts,
                               updated_at, affected_paths, ignored, expires_at,
                               repository_key, resolved,
                               ROW_NUMBER() OVER (
                                   PARTITION BY operation_class, error_class, signature_hash, repository_key
                                   ORDER BY updated_at DESC, incident_id DESC
                               ) AS row_num
                        FROM agent_incidents
                        WHERE repository_key = ?
                    )
                    SELECT ranked.incident_id, ranked.operation_class, ranked.error_class,
                           ranked.redacted_message, ranked.state_revision, ranked.root_cause,
                           ranked.verified_fix, ranked.confidence, ranked.attempts,
                           ranked.updated_at, ranked.affected_paths, ranked.repository_key,
                           ranked.resolved
                    FROM ranked
                    JOIN temp.agent_incidents_query_fts AS agent_incidents_query_fts
                      ON agent_incidents_query_fts.rowid = ranked.row_id
                    WHERE agent_incidents_query_fts MATCH ?
                      AND ranked.ignored = 0 AND ranked.row_num = 1
                      AND (ranked.expires_at IS NULL OR ranked.expires_at > ?)
                    ORDER BY bm25(agent_incidents_query_fts, 1.0, 2.0, 1.0, 4.0, 4.0, 2.0, 4.0),
                             ranked.updated_at DESC, ranked.incident_id DESC
                    LIMIT ?
                    """,
                    (
                        *scope_params,
                        _incident_fts_expression(search_terms),
                        time.time(),
                        candidate_limit,
                    ),
                )
                rows = list(cur.fetchall())
            else:
                cur = con.execute(
                    """
                    WITH ranked AS (
                        SELECT incident_id, operation_class, error_class, signature_hash, redacted_message,
                               state_revision, root_cause, verified_fix, confidence,
                               SUM(attempts) OVER (PARTITION BY operation_class, error_class, signature_hash) AS attempts,
                               updated_at, affected_paths, ignored, expires_at, repository_key, resolved,
                               ROW_NUMBER() OVER (
                                   PARTITION BY operation_class, error_class, signature_hash, repository_key
                                   ORDER BY updated_at DESC, incident_id DESC
                               ) AS row_num
                        FROM agent_incidents
                        WHERE repository_key = ?
                    )
                    SELECT incident_id, operation_class, error_class, redacted_message, state_revision,
                           root_cause, verified_fix, confidence, attempts, updated_at, affected_paths,
                           repository_key, resolved
                    FROM ranked
                    WHERE ignored = 0 AND row_num = 1
                      AND (expires_at IS NULL OR expires_at > ?)
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (*scope_params, time.time(), candidate_limit),
                )
                rows = list(cur.fetchall())
            q_norm = query.strip().lower()
            results: list[dict[str, Any]] = []
            for r in rows:
                rc = str(r[5] or "")
                raw_fix = str(r[6] or "")
                resolved = bool(r[12]) and raw_fix.strip().casefold() != "resolved"
                fix = raw_fix if resolved else ""
                msg = str(r[3] or "")
                err_cls = str(r[2] or "")
                _, suggested_fix, _ = _extract_root_cause_and_fix(msg, str(r[1]), err_cls == "TimeoutError")
                aff = str(r[10] or "") if len(r) > 10 else ""
                if q_norm:
                    _STOPWORDS = {"python", "python3", "pytest", "tests", "test", "pip", "node", "npm", "pnpm", "yarn", "cargo", "bash", "sh", "run", "exec", "status", "list", "true", "false", "none"}
                    q_words = [word for word in search_terms if len(word) >= 3 and word not in _STOPWORDS]
                    matched = (
                        q_norm in rc.lower() or q_norm in fix.lower() or q_norm in suggested_fix.lower() or q_norm in msg.lower() or q_norm in err_cls.lower() or
                        (bool(q_words) and any(w in rc.lower() or w in fix.lower() or w in suggested_fix.lower() or w in msg.lower() or w in aff.lower() for w in q_words))
                    )
                    if not matched:
                        continue
                item = {
                    "incident_id": r[0],
                    "operation_class": r[1],
                    "error_class": err_cls,
                    "redacted_message": msg,
                    "state_revision": r[4],
                    "root_cause": rc,
                    "verified_fix": fix,
                    "suggested_fix": suggested_fix,
                    "resolved": resolved,
                    "confidence": float(r[7] or 0.0),
                    "attempts": int(r[8] or 1),
                    "updated_at": float(r[9] or 0.0),
                }
                item["provenance"] = {
                    "repository_key": str(r[11] or ""),
                }
                results.append(item)
                if len(results) >= limit:
                    break
            return results
        finally:
            con.close()
