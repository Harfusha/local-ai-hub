from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Mapping

from . import __version__
from .cache import stable_hash
from .monotonic_deadline import current_deadline

logger = logging.getLogger("local_ai_hub.services")


def is_retryable_local_backend_error(value: Any) -> bool:
    """Recognize transport/runtime failures that must keep async work retryable."""
    if getattr(value, "retryable", None) is True:
        return True
    text = str(value or "").lower()
    return any(marker in text for marker in (
        "winerror 10054", "winerror 10061", "connection reset", "connection refused",
        "connection aborted", "broken pipe", "temporarily unavailable", "ollama unavailable",
        "timed out", "timeout", "eof", "queue limit reached", "queue full", "resource pressure",
    ))


def _generation_cache_dispatch(cache: Any, key: str, compute: Any, compute_inner: Any, *,
                               use_cache: bool, request_cancel_event: threading.Event | None,
                               wait_timeout_seconds: float | None = None) -> tuple[Any, bool, bool]:
    deadline = current_deadline()
    if deadline is not None:
        remaining = deadline.remaining_seconds
        if remaining <= 0:
            return {"success": False, "error_code": "request_deadline_exceeded",
                    "request_not_sent": True, "operation_not_started": True,
                    "terminal": True, "retryable": False, "_cacheable": False}, False, False
        if remaining != float("inf"):
            configured = wait_timeout_seconds if wait_timeout_seconds is not None else getattr(cache, "wait_timeout_seconds", remaining)
            wait_timeout_seconds = min(configured, remaining)
    # Cancellation belongs to one request, so its in-flight computation must never
    # become the shared leader for another caller.
    if use_cache and request_cancel_event is None:
        return cache.get_or_compute(
            key, compute,
            **({"wait_timeout_seconds": wait_timeout_seconds} if wait_timeout_seconds is not None else {}),
        )
    return compute_inner(), False, False


def normalize_generation_cache_prompt(prompt: str) -> str:
    """Normalize only transport-level line endings for exact prompt reuse."""
    return str(prompt).replace("\r\n", "\n").replace("\r", "\n")


def cache_decision_reason(cache_layer: str, *, semantic_query: str, semantic_miss_reason: str = "") -> str:
    layer = str(cache_layer or "").strip().lower()
    query = str(semantic_query or "").strip()
    if layer == "semantic":
        return "semantic_reuse"
    if layer == "single-flight":
        return "singleflight_reuse"
    if layer == "stale-on-error":
        return "stale_on_error"
    if layer == "ollama" and query:
        reason = str(semantic_miss_reason or "").strip().lower()
        if reason and all(char.isalnum() or char == "_" for char in reason):
            return f"semantic_miss_{reason}"
        return "semantic_not_reused"
    if layer == "ollama":
        return "new_exact_key"
    return "exact_reuse"


def generation_cache_key(
    *,
    model: str,
    prompt: str,
    system: str,
    options: dict[str, Any],
    think: Any,
    execution: Any,
    format: Any = None,
    repository_revision: str = "",
    phase: str = "",
    memory_revision: str = "",
    focus: Any = None,
    preload_profile: str = "",
    project_config_digest: str = "",
    project_namespace: str = "",
) -> str:
    key_data = {
        "model": model,
        "prompt": normalize_generation_cache_prompt(prompt),
        "system": normalize_generation_cache_prompt(system),
        "options": options,
        "think": think,
        "execution": execution,
        "format": format,
        "repository_revision": repository_revision,
        "phase": phase,
        "memory_revision": memory_revision,
        "focus": focus,
        "preload_profile": preload_profile,
        "app_version": __version__,
    }
    if project_config_digest or project_namespace:
        key_data["project_config_digest"] = project_config_digest
        key_data["project_namespace"] = project_namespace
    return stable_hash(key_data)


def normalize_context_for_hash(context: str) -> str:
    """Strip variable whitespace from context to ensure identical code/evidence matches fingerprint."""
    raw = str(context).replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    return "\n".join(lines)


def _active_sqlite_databases(state_dir: Path) -> list[Path]:
    legacy_names = {"agent_state.sqlite3", "cache.sqlite3", "leases.sqlite3", "agent_blackboard.sqlite3"}
    recovery_markers = (".path-migration-", ".schema-mismatch-", ".corrupt-")
    return sorted(
        db
        for pattern in ("*.sqlite", "*.sqlite3")
        for db in state_dir.glob(pattern)
        if db.name not in legacy_names and not any(marker in db.name for marker in recovery_markers)
    )


def _backend_completion_metadata(response: Mapping[str, Any]) -> dict[str, bool]:
    """Propagate backend completion only from an explicit terminal marker."""
    return {"_lah_backend_completed": True} if (
        response.get("done") is True or response.get("_lah_backend_completed") is True
    ) else {}
