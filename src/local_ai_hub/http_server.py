from __future__ import annotations

# Keep route dependencies exported here for dynamic monkeypatch lookup in http_routes_api.

from .repository_scope import (
    RepositoryScopeError, authorized_repository_root, reject_retired_tenancy_fields,  # noqa: F401
)

import hashlib
import ipaddress
import inspect as inspect
import io  # noqa: F401
import json
import logging
import math
import os
import sys
import queue  # noqa: F401
import re
import select  # noqa: F401
import socket
import sqlite3  # noqa: F401
import uuid  # noqa: F401
import time
import traceback
import threading
from datetime import datetime as datetime, timezone as timezone
from collections import deque
from contextlib import nullcontext as nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
import urllib.request
from urllib.parse import parse_qs, urlparse  # noqa: F401

from . import __version__
if __name__ == "__main__":
    sys.modules[f"{__package__}.http_server"] = sys.modules[__name__]
from .app import LocalAIApp
from .features import FeatureSet  # noqa: F401
from .http_transport import RequestHeadReader  # noqa: F401
from .http_headers import apply_cors_headers  # noqa: F401
from .operation_contracts import capability_feature_gate, capability_minimum_profile, capability_profile_available
from .http_transcription import (
    _ActiveTranscriptionRegistry,
    _invoke_cancellable_request,  # noqa: F401
    _is_client_disconnect,  # noqa: F401
    _start_disconnect_monitor,  # noqa: F401
)

_STATUS_DEPENDENCY_TIMEOUT_SECONDS = 0.25
_STATUS_TOTAL_BUDGET_SECONDS = 1.0


def _api_result_http_response(result: Any) -> tuple[int, Any]:
    if not isinstance(result, dict) or result.get("success") is not False:
        return 200, result
    body = dict(result)
    retryable = body.get("retryable") is True
    result_status = body.get("status_code")
    if isinstance(result_status, int) and not isinstance(result_status, bool) and 400 <= result_status <= 599:
        status = result_status
    elif (
        body.get("stop_code") == "context_approval_required"
        and body.get("requires_approval") is True
        and body.get("waiting") is True
    ):
        status = 200
    elif body.get("stop_code") == "context_diff_incomplete":
        status = 422
    elif body.get("error_code") == "model_output_truncated":
        status = 422
    elif body.get("error_code") == "local_model_error":
        status = 502
    elif body.get("error_code") == "gpu_reserved":
        status = 503
    elif body.get("error_code") == "gpu_outcome_unknown":
        status = 409
    elif body.get("error_code") in {
        "index_stale",
        "gpu_lease_conflict",
    }:
        status = 409
    elif body.get("error_code") == "invalid_project_configuration":
        status = 400
    elif body.get("error_code") == "migration_database_missing":
        status = 404
    elif body.get("error_code") == "migration_database_path_invalid":
        status = 400
    elif body.get("error_code") == "package_manifest_unavailable":
        status = 422
    elif body.get("error_code") in {
        "review_diff_fragment_exceeds_budget",
        "review_prompt_budget_too_small",
        "review_diff_segment_limit_exceeded",
    }:
        status = 422
    elif body.get("timed_out") is True or body.get("error_code") in {
        "deadline_exceeded", "request_deadline_exceeded", "embedding_wait_timeout",
    }:
        status = 504
    else:
        status = 503 if retryable else (409 if body.get("operation_not_started") is True else 500)
    body.setdefault("status_code", status)
    body.setdefault("retryable", retryable)
    body.setdefault("terminal", not retryable)
    return status, body


def _recovery_claim_failure_response(
    recovery: Any,
    error: Exception | None = None,
    *,
    invalid_claim: bool = False,
) -> dict[str, Any]:
    base = {
        "success": False,
        "status_code": 503,
        "outcome_unknown": False,
    }
    if invalid_claim:
        return {
            **base,
            "error_code": "request_journal_invalid",
            "error": "request was not dispatched because recovery journal returned an invalid claim",
            "terminal": True,
            "retryable": False,
        }
    if (
        getattr(recovery, "_journal_unavailable", False) is not True
        and error is not None
        and is_busy_error(error)
    ):
        return {
            **base,
            "error_code": "request_journal_busy",
            "error": "request was not dispatched because recovery journal is temporarily busy",
            "terminal": False,
            "retryable": True,
            "retry_after_seconds": 1,
        }
    if getattr(recovery, "_journal_unavailable", False) is True:
        error_code = "request_journal_unavailable"
        detail = "request was not dispatched because recovery journal is unavailable"
        reason_code = getattr(recovery, "_journal_unavailable_code", None)
        if reason_code in {
            "database_missing", "corruption_backup_present", "unavailable_marker_present",
            "schema_incompatible", "initialization_marker_failed", "storage_unavailable",
            "database_corrupt", "completion_queue_full", "completion_budget_exceeded",
            "completion_write_failed", "writer_unavailable", "schema_or_storage_unavailable",
        }:
            base["journal_reason_code"] = reason_code
    else:
        error_code = "request_journal_error"
        detail = "request was not dispatched because recovery journal failed"
        # A failed claim never dispatches work. Preserve the existing generic
        # terminal error and report only a verified SQLite storage reason.
        sqlite_code = getattr(error, "sqlite_errorcode", None)
        if isinstance(error, sqlite3.Error) and type(sqlite_code) is int and (sqlite_code & 0xFF) in (
            sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY,
        ):
            base["journal_reason_code"] = "storage_unavailable"
    if error is not None:
        # Keep payloads, paths and exception messages out of the service log.
        logging.getLogger(__name__).warning(
            "Recovery journal claim failed: type=%s sqlite_code=%s",
            type(error).__name__, getattr(error, "sqlite_errorname", "unknown"),
        )
    return {
        **base,
        "error_code": error_code,
        "error": detail,
        "terminal": True,
        "retryable": False,
    }


def _status_dependency(callback, fallback, *, key, lock, inflight, slots, timeout_seconds=None):
    timeout = _STATUS_DEPENDENCY_TIMEOUT_SECONDS if timeout_seconds is None else max(0.0, float(timeout_seconds))
    if timeout <= 0:
        return fallback, False
    executor = getattr(APP, "_status_dependency_executor", None)
    if executor is not None:
        try:
            from .app import _status_dependency as app_status_dep
            return app_status_dep(
                callback, fallback, key=key, lock=lock, inflight=inflight,
                slots=slots, executor=executor, deadline=time.monotonic() + timeout,
            )
        except Exception:
            pass
    if not hasattr(slots, "acquire") or not slots.acquire(blocking=False):
        return fallback, False
    outcome = {}
    completed = threading.Event()

    def run() -> None:
        try:
            outcome["value"] = callback()
        except Exception as exc:
            outcome["error"] = exc
        finally:
            with lock:
                if inflight.get(key) is outcome:
                    del inflight[key]
            try:
                slots.release()
            finally:
                completed.set()

    with lock:
        inflight[key] = outcome
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    if not completed.wait(timeout=timeout):
        return fallback, False
    if "error" in outcome:
        return fallback, False
    return outcome.get("value", fallback), True
from .scheduler import ModelUnavailableError, QueueFullError  # noqa: F401
from .debug_traces import DebugTraceObserver, _normalize_trace_content, redact_trace_export  # noqa: F401
from .agent_diagnostics import agent_response_budget_enabled, detailed_diagnostics_enabled, agent_diagnostics_enabled, project_agent_response, project_pubsub_poll_response, project_wait_event_response, project_status_response, project_aggregate_response  # noqa: F401
from .agent_surface import diagnostic_http_operation, diagnostics_disabled_response  # noqa: F401
from .response_budget import _reconcile_existing_budget  # noqa: F401
from .trace_context import reset_context, reset_observer, set_context, set_observer  # noqa: F401
from .http_route_registry import select_get_handler, select_http_routes, select_post_handler  # noqa: F401
from .http_post_repository_analysis import handle_post_repository_analysis, handle_post_plan  # noqa: F401
from .config import ConfigError as ConfigError, RuntimeOverrideConflict as RuntimeOverrideConflict, deep_merge as deep_merge, load_config, runtime_override_revision as runtime_override_revision, save_runtime_overrides as save_runtime_overrides, validate_config as validate_config
from .delivery import decide_delivery  # noqa: F401
from .resilience import RecoveryJournal  # noqa: F401
from .sqlite_support import connect_sqlite, is_busy_error  # noqa: F401
from .search_modes import default_agent_search_mode, repository_search_timeout, search_execution_stopped  # noqa: F401
from .agent_identity import AgentScope, ScopeContext  # noqa: F401
from .project_config import resolve_project_context
from .state_paths import configured_state_dir
from .agent_tasks import (
    CheckpointResponseBudgetError,  # noqa: F401
    ConcurrentTaskUpdateError,  # noqa: F401
    CompletionGateError,  # noqa: F401
    GoalContract,
    TaskIdempotencyConflictError,  # noqa: F401
    TaskPlanCheckpointSyncError,  # noqa: F401
    TaskPage,  # noqa: F401
    TaskWorktreeError,  # noqa: F401
    TaskCheckpoint,  # noqa: F401
    TaskStatus,  # noqa: F401
)
from .agent_memory import ApprovalRequiredError, MAX_MEMORY_QUERY_LIMIT, MemoryKind, MemoryRecord, MemoryStatus  # noqa: F401
from .agent_incidents import IncidentFingerprint, ToolOutcome, _incident_scope_key as _incident_scope_key  # noqa: F401
from .agent_verification import VerificationReceipt  # noqa: F401
from .task_context import build_context_request, compose_task_context  # noqa: F401
from .agent_learning import ImprovementCandidate, SLOObservation  # noqa: F401
from .operation_contracts import normalize_transport_error  # noqa: F401
from .search_pagination import (
    MAX_HTTP_PAGE_RESPONSE_BYTES,  # noqa: F401
    MAX_PAGE_SIZE,  # noqa: F401
    MAX_PAGE_WINDOW,  # noqa: F401
    pagination_bounds_error,  # noqa: F401
)
from .json_utils import dumps as json_dumps, dumps_bytes as json_dumps_bytes, loads as json_loads  # noqa: F401
from .agent_event_pages import (
    AGENT_EVENT_PAGE_MAX_BYTES,
    AGENT_EVENT_PAGE_MAX_LIMIT,  # noqa: F401
    _bound_agent_event_page as _bound_agent_event_page_impl,
    _minimum_json_bytes,
)
from .process_utils import process_identity, process_owner_state, process_parent_pid

from .browser_bridge import (
    abandon_staged_capture,  # noqa: F401
    capture_failure,  # noqa: F401
    capture_to_artifacts,  # noqa: F401
    commit_staged_capture,  # noqa: F401
    issue_capture_capability,  # noqa: F401
    origin_allowed,  # noqa: F401
    stage_capture,  # noqa: F401
    validate_capture_request,  # noqa: F401
)
from .operational_mode import (
    load_operational_mode as load_operational_mode,
    set_operational_mode as set_operational_mode,
)


os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")

APP: LocalAIApp | None = None
_MODE_UNLOAD_STATUS_LOCK = threading.Lock()
_DB_QUERY_TIMEOUT_SECONDS = 0.5
_DB_QUERY_MAX_ROWS = 100
_DB_QUERY_MAX_RESPONSE_BYTES = 256 * 1024
_DB_QUERY_MAX_SQL_BYTES = 8192
_MODEL_PULL_TIMEOUT_SECONDS = 600.0


_MODEL_PULL_MAX_RESPONSE_BYTES = 1024 * 1024
_HTTP_MAX_JSON_BODY_BYTES = 64 * 1024 * 1024
_HTTP_MAX_BODY_SECONDS = 60.0


def _trusted_project_context(root: str) -> Any | None:
    """Resolve coordination identity from server project config, never request data."""
    root = str(root or "").strip()
    if not root or APP is None:
        return None
    state_store = getattr(APP, "agent_state", None)
    if state_store is None:
        return None
    try:
        from .project_config import resolve_project_context

        return resolve_project_context(root, Path(state_store.db_path).parent)
    except Exception:
        # Project identity is optional: resolution failure keeps the physical
        # worktree local and cannot grant cross-worktree access.
        return None


def _bind_repository_memory_provenance(
    provenance: Mapping[str, Any], *, root: str, project_context: Any | None,
) -> dict[str, Any]:
    """Use the server-resolved project identity; missing identity never falls back."""
    if "tenant" in provenance or "tenant_key" in provenance:
        raise ValueError("retired memory provenance field")
    physical_root = getattr(project_context, "root", None)
    if isinstance(physical_root, Path):
        physical_root = str(physical_root)
    coordination_id = getattr(project_context, "coordination_id", None)
    if not isinstance(coordination_id, str) or not coordination_id or coordination_id != coordination_id.strip() or "\x00" in coordination_id:
        raise ValueError("repository memory requires resolved project coordination identity")
    if _strict_root_path(physical_root) != _strict_root_path(root):
        raise ValueError("resolved project root does not match memory root")
    result = dict(provenance)
    result.update(root=str(_strict_root_path(physical_root)), repository_id=coordination_id)
    return result

def _lease_coordination_id(root: str) -> str | None:
    """Resolve lease namespace from server-side project identity only."""
    if APP is None:
        return None
    try:
        state_dir = configured_state_dir(APP.config)
        return resolve_project_context(root, state_dir).coordination_id
    except Exception:
        return None


def _parse_include_body(value: Any, *, query: bool = False) -> bool | None:
    if query:
        if value is None:
            return False
        if value == "true":
            return True
        if value == "false":
            return False
    elif type(value) is bool:
        return value
    return None




_ACTIVE_TRANSCRIPTIONS = _ActiveTranscriptionRegistry()
_ACTIVE_CONVERSATIONS = _ActiveTranscriptionRegistry()
_ACTIVE_DELEGATES = _ActiveTranscriptionRegistry()
_GAMING_DRAIN_TIMEOUT_SECONDS = 4.5




# Monitoring/control reads must never appear as workload. Keep this hard safety set
# independent of user config so UI and status refreshes cannot create immortal active jobs.
MONITOR_PATHS = {
    "/health", "/ready", "/api/live", "/api/live/status", "/api/preprocess/projects",
    "/api/status", "/api/mode", "/api/capabilities", "/api/metrics", "/api/adoption",
    "/api/telemetry/report", "/api/telemetry/tool-accounting", "/api/telemetry/timeline", "/api/repair-priorities",
    "/api/telemetry/endpoint-stats",
    "/api/audit/tail",
    "/api/agent-state/daemons",
    "/api/config", "/api/logs/sources", "/api/logs/tail", "/api/hardware/system", "/api/hardware/gpu",
    "/api/mode", "/api/admin/mode",
    "/api/debug-traces", "/api/coord/plan-catalog", "/api/operations/inventory",
}
READINESS_COMPONENTS = (
    "artifacts",
    "telemetry",
    "agent_state",
    "agent_tasks",
    "agent_memory",
    "agent_incidents",
    "agent_verification",
    "agent_blackboard",
    "agent_context",
    "agent_learning",
    "async_jobs",
)











def _is_loopback_peer(handler: Any) -> bool:
    """Trust the socket peer address, never a client-controlled Host header."""
    peer = getattr(handler, "client_address", None)
    if not isinstance(peer, tuple) or not peer:
        return False
    try:
        address = ipaddress.ip_address(str(peer[0]))
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        return address.is_loopback
    except ValueError:
        return False






def _query_int(query: Mapping[str, list[str]], name: str, default: int) -> int:
    try:
        return int((query.get(name) or [default])[0])
    except (TypeError, ValueError, OverflowError):
        return default








def _public_gaming_unload_status(value: dict[str, Any]) -> dict[str, Any]:
    allowed_states = {"pending", "complete", "partial", "deferred", "failed", "unknown", "not_applicable"}

    def names(key: str) -> list[str] | None:
        rows = value.get(key)
        if not isinstance(rows, list):
            return None
        return [str(row)[:160] for row in rows[:64]]

    state = str(value.get("state", "unknown"))
    status = {
        "success": value.get("success") is True,
        "state": state if state in allowed_states else "unknown",
        "reason": str(value.get("reason", ""))[:80],
        "unloaded": names("unloaded") or [],
        "remaining": names("remaining"),
    }
    blockers = names("unsupported_in_process_cuda")
    if blockers:
        status["unsupported_in_process_cuda"] = blockers
    detached = names("in_process_cuda_detached")
    if detached:
        status["in_process_cuda_detached"] = detached
    failed_value = value.get("in_process_cuda_release_failed")
    if isinstance(failed_value, dict):
        failed = {
            name: str(failed_value[name])[:80]
            for name in ("embeddings",)
            if name in failed_value
        }
        if failed:
            status["in_process_cuda_release_failed"] = failed
    return status



HTTP_MODE_OPERATOR_GET_PATHS = frozenset({
    "/api/adoption", "/api/audit/tail", "/api/capabilities", "/api/config",
    "/api/debug-traces", "/api/hardware/gpu", "/api/hardware/system",
    "/api/coord/plan-catalog", "/api/operations/inventory",
    "/api/live/status", "/api/logs/sources", "/api/logs/tail", "/api/metrics", "/api/mode",
    "/api/models/manage", "/api/models/resident", "/api/ps", "/api/tags", "/api/status",
    "/api/telemetry/report", "/api/telemetry/timeline", "/api/repair-priorities",
    "/api/telemetry/endpoint-stats",
})
HTTP_MODE_GAMING_READ_GET_PATHS = frozenset({
    "/api/preprocess", "/api/preprocess/projects", "/api/preprocess/status",
    "/api/agent-state/blackboard", "/api/agent-state/daemons", "/api/agent-state/events",
    "/api/agent-state/memory", "/api/agent-state/swarm",
    "/api/agent-state/tasks", "/api/db/query", "/api/model-training/status", "/api/rag/workspaces",
    "/api/repo/files", "/api/repo/topology", "/api/git/status",
})
HTTP_MODE_OPERATOR_POST_PATHS = frozenset({"/api/admin/mode", "/api/show"})
HTTP_MODE_ACTION_POST_PATHS = frozenset({
    # These policies depend on bounded request fields and must be checked
    # after parsing, including in preprocessing mode.
    "/api/search", "/api/preprocess", "/api/coord/plan_board_view", "/api/coord/plan_validate",
    "/api/evaluation", "/api/agent-state/events/delta", "/api/agent-state/tasks",
    "/api/agent-state/memory", "/api/agent-state/incidents",
    "/api/agent-state/verification", "/api/agent-state/blackboard",
    "/api/async-jobs",
    "/api/work-orders",
    "/api/recovery-journal",
    "/api/speculative-lint",
    "/api/model-training/control",
    "/api/generate_tests", "/api/review/diff",
})


def _http_admin_action(method: str, path: str) -> str | None:
    method = str(method).upper()
    path = urlparse(str(path)).path
    if method == "GET":
        if path == "/api/debug-traces" or path.startswith("/api/debug-traces/"):
            return "trace.read"
        return {
            "/api/adoption": "telemetry.read",
            "/api/audit/tail": "audit.read",
            "/api/capabilities": "status.read",
            "/api/config": "config.read",
            "/api/coord/plan-catalog": "status.read",
            "/api/operations/inventory": "status.read",
            "/api/db/query": "db.query",
            "/api/hardware/gpu": "hardware.read",
            "/api/hardware/system": "hardware.read",
            "/api/live": "telemetry.read",
            "/api/live/status": "status.read",
            "/api/preprocess/projects": "status.read",
            "/api/logs/sources": "logs.read",
            "/api/logs/tail": "logs.read",
            "/api/metrics": "telemetry.read",
            "/api/models/manage": "model.manage",
            "/api/models/resident": "status.read",
            "/api/ps": "status.read",
            "/api/tags": "status.read",
            "/api/mode": "status.read",
            "/api/status": "status.read",
            "/api/managed-updates": "status.read",
            "/api/repair-priorities": "telemetry.read",
            "/api/telemetry/report": "telemetry.read",
            "/api/telemetry/timeline": "telemetry.read",
        }.get(path)
    if method == "POST":
        if path == "/api/debug-traces/purge":
            return "trace.manage"
        if path.startswith("/api/maintenance/"):
            return "maintenance"
        return {
            "/api/admin/mode": "mode.control",
            "/api/managed-updates": "maintenance",
            "/api/bundle/import": "bundle.import",
            "/api/config": "config.write",
            "/api/config/update": "config.write",
            "/api/project/config": "config.write",
            "/api/updates": "maintenance",
            "/api/db/query": "db.query",
            "/api/models/manage": "model.manage",
            "/api/models/resident/prepare": "model.manage",
            "/api/show": "status.read",
        }.get(path)
    return None


def _ollama_runner_present(config: dict[str, Any]) -> bool:
    ollama = config.get("ollama", {})
    ollama_url = ollama.get("url", "http://localhost:11434") if isinstance(ollama, dict) else None
    if not isinstance(ollama_url, str) or not ollama_url.strip():
        raise ValueError("Ollama URL unavailable")
    req = urllib.request.Request(f"{ollama_url.rstrip('/')}/api/ps")
    with urllib.request.urlopen(req, timeout=2) as response:
        body = response.read(262145)
    if len(body) > 262144:
        raise ValueError("Ollama runner response too large")
    value = json.loads(body.decode("utf-8"))
    models = value.get("models") if isinstance(value, dict) else None
    if not isinstance(models, list):
        raise ValueError("Ollama runner state unavailable")
    return bool(models)


def _apply_live_debug_trace_toggle(app: Any, settings: dict[str, Any]) -> bool:
    if "telemetry.mode" in settings:
        enabled = (str(settings["telemetry.mode"]).strip().lower() == "full")
    else:
        return False
    store = getattr(app, "debug_traces", None)
    if store is None:
        return False
    store.enabled = enabled

    # Desktop and operator status caches are short-lived. Keep both coherent
    # with the live switch so the post-update poll cannot immediately redraw
    # the old value over the server-confirmed setting.
    status_cache = getattr(app, "_live_status_cache", None)
    status_lock = getattr(app, "_live_status_lock", None)
    acquire = getattr(status_lock, "acquire", None)
    release = getattr(status_lock, "release", None)
    if isinstance(status_cache, dict):
        locked = callable(acquire) and callable(release)
        if locked:
            acquire()
        try:
            for entry in status_cache.values():
                if not isinstance(entry, tuple) or len(entry) != 2:
                    continue
                snapshot = entry[1]
                if not isinstance(snapshot, dict):
                    continue
                trace_status = snapshot.get("debug_traces")
                if isinstance(trace_status, dict):
                    snapshot["debug_traces"] = {**trace_status, "enabled": enabled}
                telemetry_status = snapshot.get("telemetry")
                if isinstance(telemetry_status, dict):
                    mode = getattr(getattr(app, "telemetry", None), "mode", None)
                    if mode in {"off", "minimal", "full", "unavailable"}:
                        snapshot["telemetry"] = {**telemetry_status, "mode": mode}
        finally:
            if locked:
                release()
    return True


def _config_update_failure_payload(exc: Exception) -> dict[str, Any]:
    return {
        "success": False,
        "error": "configuration update rejected",
        "error_code": "config_update_rejected",
        "error_type": type(exc).__name__,
        "terminal": True,
        "retryable": False,
    }




def _redact_config_secrets(config: dict[str, Any]) -> dict[str, Any]:
    security_settings = config.get("security")
    if isinstance(security_settings, dict) and "users" in security_settings:
        raise ValueError("security.users was removed; configuration projection requires canonical settings")
    from .diagnostics_export import _redact_config

    serialized_config = json_dumps(config, default=str)
    config_stamp = hashlib.sha256(serialized_config.encode("utf-8")).hexdigest()
    cached = getattr(_redact_config_secrets, "_cached", None)
    if cached is not None and cached[0] == config_stamp:
        return json.loads(cached[1])
    view = _redact_config(config)
    # The generic redactor deliberately hides token-prefixed keys. Only expose
    # these two strict boolean settings, never arbitrary token_saving values.
    saving = config.get("token_saving")
    if isinstance(saving, dict):
        flags = {
            key: saving[key] for key in ("compress_local_input", "concise_local_output")
            if type(saving.get(key)) is bool
        }
        if flags:
            view["token_saving"] = flags
    for key in ("_defaults_path", "_config_path", "_runtime_override_path"):
        if key in view:
            view[key] = _safe_config_file_label(view[key])
    _redact_config_secrets._cached = (config_stamp, json_dumps(view, default=str))
    return view


def _safe_config_file_label(value: Any) -> str:
    """Expose only a config filename, never the host filesystem path."""
    try:
        name = Path(str(value or "").replace("\\", "/")).name
    except (OSError, TypeError, ValueError):
        return ""
    return name[:128]
HTTP_MODE_GAMING_READ_POST_PATHS = frozenset({
    "/api/artifact/get", "/api/artifact/list", "/api/db/query",
    "/api/evidence/get", "/api/memory/get", "/api/memory/search",
    "/api/repo/profile", "/api/repo/map", "/api/repo/code-index",
})
HTTP_MODE_SAFE_METHOD_REJECTIONS = frozenset({
    "/api/maintenance/optimize_db", "/api/maintenance/purge_cache",
    "/api/maintenance/resolve_errors",
})


def _http_mode_action(path: str, payload: Mapping[str, Any] | None = None) -> str:
    if path == "/api/speculative-lint":
        action = str((payload or {}).get("action", "submit")).strip().lower()
        return "speculative_lint" if action == "submit" else f"speculative_lint_{action}"
    if path in {"/api/async-jobs", "/api/work-orders", "/api/recovery-journal"}:
        body = payload or {}
        action = str(body.get("action", "submit")).strip().lower()
        if path == "/api/async-jobs" and action == "submit":
            return str(body.get("job_action", "reason")).strip().lower()
        return action
    if path == "/api/delegate":
        return "delegate"
    return path.removeprefix("/api/").replace("/", "_").replace("-", "_") or "http_request"


def _http_mode_policy(method: str, path: str, payload: Mapping[str, Any] | None = None) -> str:
    if not path.startswith("/api/"):
        return "operator"
    if method == "GET":
        if path in HTTP_MODE_OPERATOR_GET_PATHS or path in HTTP_MODE_SAFE_METHOD_REJECTIONS:
            return "operator"
        return "gaming_read" if path in HTTP_MODE_GAMING_READ_GET_PATHS else "blocked"
    if method != "POST":
        return "blocked"
    if path in HTTP_MODE_OPERATOR_POST_PATHS:
        return "operator"
    if path == "/api/coord/plan_board_view":
        from .operational_mode import scoped_plan_board_read
        return "gaming_read" if scoped_plan_board_read(payload) else "blocked"
    if path == "/api/coord/plan_validate":
        from .operational_mode import scoped_plan_execution_read
        return "gaming_read" if scoped_plan_execution_read(payload) else "blocked"
    if path == "/api/search":
        from .search_modes import is_lexical_repository_search
        return "gaming_read" if is_lexical_repository_search(payload or {}) else "blocked"
    if path == "/api/task/prompt_eval":
        # Template substitution and token estimation never invoke a model.
        return "gaming_read"
    if path == "/api/generate_tests":
        data = payload or {}
        return "gaming_read" if data.get("template_only") is True or data.get("deterministic") is True else "blocked"
    if path == "/api/review/diff":
        data = payload or {}
        return "gaming_read" if data.get("mode") == "ast" and data.get("delivery", "sync") == "sync" else "blocked"
    if path == "/api/preprocess":
        # Ordinary status is cached and does not scan stored vector payloads.
        # Explicit coverage and every mutation remain outside restricted mode.
        data = payload or {}
        return "gaming_read" if (
            set(data) <= {"action", "root", "include_vector_coverage"}
            and str(data.get("action", "")).strip().lower() in {"status", "get"}
            and data.get("include_vector_coverage", False) is False
            and ("root" not in data or isinstance(data["root"], str) and bool(data["root"].strip()))
        ) else "blocked"
    if path in {"/api/compress", "/api/route"}:
        # Services retain deterministic work in restricted modes and gate
        # their optional model selectors separately.
        return "gaming_read"
    if path == "/api/model-training/teacher/queue":
        # Queue inventory contains metadata only and never invokes the teacher.
        return "gaming_read" if str((payload or {}).get("action", "")).strip().lower() == "list" else "blocked"
    if path == "/api/model-training/control":
        data = payload or {}
        return "existing_job" if (
            isinstance(data, Mapping)
            and set(data) == {"job_id", "operation", "expected_revision"}
            and data.get("operation") in {"pause", "resume", "cancel"}
        ) else "blocked"
    if path in {"/api/async-jobs", "/api/work-orders", "/api/recovery-journal"}:
        action = _http_mode_action(path, payload)
    else:
        action = str((payload or {}).get("action", "")).strip().lower()
    if path == "/api/evaluation" and action == "report":
        return "gaming_read"
    if path == "/api/async-jobs" and action in {"status", "wait", "result", "cancel", "inventory", "evaluation_report"}:
        return "existing_job"
    if path in {"/api/work-orders", "/api/recovery-journal"} and action in {"status", "wait", "get", "cancel", "inventory"}:
        return "existing_job"
    if path == "/api/speculative-lint" and action in {"status", "cancel"}:
        return "existing_job"
    if path == "/api/agent-state/events/delta" and action == "export":
        return "gaming_read"
    if path == "/api/agent-state/tasks" and action in {"get", "list"}:
        return "gaming_read"
    if path == "/api/agent-state/memory":
        if action == "get" or (action == "find" and not (payload or {}).get("query")):
            return "gaming_read"
        return "blocked"
    if path == "/api/agent-state/incidents" and action in {"get", "list", "inventory"}:
        return "gaming_read"
    if path == "/api/agent-state/verification" and action in {"get", "list", "status"}:
        return "gaming_read"
    if path == "/api/agent-state/blackboard" and action == "get":
        return "gaming_read"
    return "gaming_read" if path in HTTP_MODE_GAMING_READ_POST_PATHS else "blocked"


def _http_hardware_capability_error(
    path: str, payload: Mapping[str, Any] | None, config: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Apply explicit feature settings to direct HTTP semantic/write routes."""
    action_by_path = {
        "/api/solve/repo": ("local_ai_repo", "solve"),
        "/api/review/diff": ("local_ai_repo", "review_diff"),
        "/api/delegate/repo": ("local_ai_repo", "delegate"),
        "/api/delegate": ("local_ai_task", "delegate"),
        "/api/reason": ("local_ai_task", "reason"),
        "/api/assist": ("local_ai_task", "assist"),
        "/api/review": ("local_ai_task", "review"),
        "/api/second-opinion": ("local_ai_task", "second_opinion"),
        "/api/compress": ("local_ai_task", "compress"),
        "/api/route": ("local_ai_task", "route"),
        "/api/conversations/continue": ("local_ai_task", "continue"),
        "/api/delegate/batch": ("local_ai_task", "batch"),
        "/api/task/vision": ("local_ai_task", "vision"),
        "/api/task/transcribe": ("local_ai_task", "transcribe"),
        "/api/complete": ("local_ai_task", "complete_code"),
        "/api/generate_tests": ("local_ai_repo", "generate_tests"),
        "/api/repo/generate_tests_for_diff": ("local_ai_repo", "generate_tests_for_diff"),
        "/api/generate_tests_for_diff": ("local_ai_repo", "generate_tests_for_diff"),
        "/api/task/scaffold": ("local_ai_task", "scaffold"),
        "/api/task/speculative_draft": ("local_ai_task", "speculative_draft"),
        "/api/task/automation": ("local_ai_task", "automation"),
        "/api/task/eval_suite": ("local_ai_task", "eval_suite"),
        "/api/task/eval_drift": ("local_ai_task", "eval_drift"),
        "/api/rag/index": ("local_ai_rag", "index"),
        "/api/rag/search": ("local_ai_rag", "search"),
        "/api/rag/docset/index": ("local_ai_rag", "docset_index"),
        "/api/rag/docset/search": ("local_ai_rag", "docset_search"),
        "/api/rag/ingest_document": ("local_ai_rag", "ingest_document"),
        "/api/rag/ingest_diagram": ("local_ai_rag", "ingest_diagram"),
    }
    capability = action_by_path.get(path)
    if path == "/api/task/eval_drift" and isinstance(payload, Mapping) and "current" in payload:
        # Comparing supplied observations is not model execution.
        capability = None
    if path in {"/api/delegate", "/api/delegate/repo"} and isinstance(payload, Mapping):
        requested = payload.get("operation")
        if isinstance(requested, str) and (requested == "explore" or (payload.get("profile") and requested in {"delegate", "reason", "review", "second_opinion"})):
            capability = ("local_ai_task", requested)
    if path == "/api/async-jobs" and isinstance(payload, Mapping):
        action = str(payload.get("action", "submit")).strip().lower()
        if action == "submit":
            from .features import FeatureSet

            raw_job_action = payload.get("job_action", "reason")
            if not isinstance(raw_job_action, str) or not raw_job_action.strip():
                return None  # The route reports malformed input as a validation error.
            job_action = raw_job_action.strip().lower()
            feature_set = FeatureSet(dict(config or {}))
            submission = (feature_set.async_jobs if job_action in {"rag_index", "speculative_lint"}
                          else feature_set.operation_enabled("local_ai_task", "submit"))
            if submission and feature_set.async_job_action_enabled(job_action):
                return None
            return {"success": False, "unsupported": True, "status_code": 403,
                    "error_code": "capability_feature_disabled", "terminal": True, "retryable": False,
                    "error": f"async job action '{job_action}' is disabled in configuration"}
    if path == "/api/work-orders" and isinstance(payload, Mapping):
        work_action = str(payload.get("action", "submit")).strip().lower()
        if work_action in ("submit", "continue"):
            mode = payload.get("mode", "bounded" if work_action == "continue" else None)
            if mode != "bounded":
                return {
                    "success": False, "unsupported": True,
                    "error_code": "bounded_mode_required",
                    "error": f"work-order {work_action} requires mode='bounded'",
                    "terminal": True, "retryable": False, "status_code": 400,
                }
            capability = ("local_ai_work", work_action)
    if capability is None:
        return None
    if capability[0] == "local_ai_work" and capability[1] in {"submit", "continue"}:
        from .features import FeatureSet

        feature_set = FeatureSet(dict(config or {}))
        if not feature_set.operation_enabled(*capability):
            return feature_set.bounded_work_admission_error(capability[1])
        return None
    # Use the same configured capabilities as MCP. Runtime capacity is
    # checked by the scheduler for the selected model and request.
    from .features import FeatureSet
    from .operation_contracts import operation_actions, operation_enabled

    feature_set = FeatureSet(dict(config or {}))
    required_feature = capability_feature_gate(*capability)
    if path == "/api/assist" and isinstance(payload, Mapping) and payload.get("purpose") == "repository_search.v1":
        enabled = feature_set.repo and feature_set.operation_enabled("local_ai_task", "assist")
    elif capability == ("local_ai_repo", "generate_tests"):
        template = isinstance(payload, Mapping) and (payload.get("template_only") is True or payload.get("deterministic") is True)
        enabled = feature_set.repo and (template or feature_set.operation_enabled(*capability))
    elif capability == ("local_ai_repo", "review_diff"):
        from .operation_contracts import review_diff_mode_argument_error

        data = payload or {}
        mode = data.get("mode", "adaptive")
        mode_error = review_diff_mode_argument_error(mode, data.get("instructions"))
        if mode_error:
            return {"success": False, "status_code": 400, "error": mode_error,
                    "terminal": True, "retryable": False, "operation_not_started": True}
        enabled = feature_set.repo and (mode == "ast" or feature_set.complex_text_enabled)
        if feature_set.repo and not enabled:
            return {"success": False, "unsupported": True, "status_code": 403,
                    "error_code": "capability_feature_disabled",
                    "error": "Model-backed review_diff is disabled for this profile; use mode='ast' or native review",
                    "terminal": True, "retryable": False, "operation_not_started": True}
    elif capability == ("local_ai_task", "speculative_lint"):
        enabled = feature_set.operation_enabled(*capability)
    elif capability == ("local_ai_task", "rag_index"):
        enabled = feature_set.rag
    else:
        tool, action = capability
        enabled = operation_enabled(feature_set, tool) and action in operation_actions(tool, feature_set)
    if not enabled:
        return {
            "success": False,
            "unsupported": True,
            "status_code": 403,
            "error_code": "capability_feature_disabled",
            "error": f"{capability[0]} action '{capability[1]}' is disabled in configuration",
            "required_feature": required_feature,
            "terminal": True,
            "retryable": False,
        }
    return None


def _operational_mode_api() -> Any:
    from . import operational_mode
    return operational_mode


def _http_mode_gate_error(
    method: str, path: str, payload: Mapping[str, Any] | None = None
) -> dict[str, Any] | None:
    policy = _http_mode_policy(method, path, payload)
    if policy == "operator":
        return None
    action = _http_mode_action(path, payload)
    try:
        api = _operational_mode_api()
        app_cfg = getattr(APP, "config", None)
        async_jobs = getattr(APP, "async_jobs", None)
        jobs_path = getattr(async_jobs, "path", None)
        if jobs_path is not None:
            state_dir = Path(jobs_path).parent
        else:
            state_dir = app_cfg.get("server", {}).get("state_dir", "state") if isinstance(app_cfg, dict) else "state"
        from . import operational_mode as _op_mod
        if globals().get("load_operational_mode") is not _op_mod.load_operational_mode:
            load_fn = globals()["load_operational_mode"]
        else:
            load_fn = getattr(api, "load_operational_mode", _op_mod.load_operational_mode)
        try:
            snapshot = load_fn(state_dir=state_dir)
        except TypeError:
            snapshot = load_fn(state_dir)
        if not snapshot.degraded and snapshot.mode == "active":
            return None
        if method == "POST" and payload is None and (path in HTTP_MODE_ACTION_POST_PATHS or path == "/api/coord/plan_board_view"):
            # Gaming may defer safe job controls until parsing the bounded body;
            # maintenance and unavailable mode state must fail closed pre-trace.
            if not snapshot.degraded and snapshot.mode in {"gaming", "preprocessing"}:
                return None
        if (
            not snapshot.degraded
            and snapshot.mode in {"gaming", "preprocessing"}
            and policy == "existing_job"
        ):
            return None
        if not snapshot.degraded and snapshot.mode in {"gaming", "preprocessing"} and policy == "gaming_read":
            return None
        gate_override = globals().get("operational_mode_gate_error")
        if gate_override is not None and gate_override is not _op_mod.operational_mode_gate_error:
            gate_fn = gate_override
        else:
            gate_fn = getattr(api, "operational_mode_gate_error", _op_mod.operational_mode_gate_error)
        rejection = gate_fn(
            snapshot, action, requires_heavy_work=True
        )
        if rejection is None:
            return None
    except Exception:
        rejection = {
            "success": False, "mode": "maintenance",
            "error": "operation blocked because operational mode is unavailable",
            "error_code": "operational_mode_unavailable",
            "retryable": True, "terminal": False, "retry_after_seconds": 5,
        }
    result = dict(rejection) if isinstance(rejection, dict) else {}
    result.setdefault("success", False)
    result.setdefault("error", "operation blocked by operational mode")
    result.setdefault("error_code", "operational_mode_blocked")
    result.setdefault("action", action)
    result["retryable"] = True
    result["terminal"] = False
    result["operation_not_started"] = True
    result["outcome_unknown"] = False
    result.setdefault("retry_after_seconds", 5)
    return result


_MODE_UNLOAD_STATUS: dict[tuple[str, int], dict[str, Any]] = {}
_MODE_UNLOAD_DEADLINE_SECONDS: float = 5.0


def _mode_unload_status_key(app: Any, revision: int) -> tuple[str, int]:
    config = getattr(app, "config", None)
    server = config.get("server", {}) if isinstance(config, dict) else {}
    state_dir = server.get("state_dir", "state") if isinstance(server, dict) else "state"
    try:
        scope = str(Path(state_dir).expanduser().absolute())
    except (OSError, TypeError, ValueError):
        scope = str(state_dir)
    return scope, int(revision)


def _store_mode_unload_status(app: Any, revision: int, status: dict[str, Any]) -> None:
    key = _mode_unload_status_key(app, revision)
    with _MODE_UNLOAD_STATUS_LOCK:
        latest_revision = max(
            (item_revision for scope, item_revision in _MODE_UNLOAD_STATUS if scope == key[0]),
            default=-1,
        )
        if key[1] < latest_revision:
            return
        for old_key in tuple(_MODE_UNLOAD_STATUS):
            if old_key[0] == key[0] and old_key != key:
                _MODE_UNLOAD_STATUS.pop(old_key, None)
        _MODE_UNLOAD_STATUS[key] = dict(status)


def _get_mode_unload_status(app: Any, revision: int) -> dict[str, Any] | None:
    key = _mode_unload_status_key(app, revision)
    with _MODE_UNLOAD_STATUS_LOCK:
        status = _MODE_UNLOAD_STATUS.get(key)
        return dict(status) if isinstance(status, dict) else None


def _start_gaming_model_unload(
    revision: int, runtime: Any, unload_fn: Any, app: Any
) -> dict[str, Any]:
    initial: dict[str, Any] = {
        "success": False,
        "state": "pending",
        "reason": "unload_in_progress",
        "unloaded": [],
        "remaining": None,
    }
    _store_mode_unload_status(app, revision, initial)
    try:
        deadline_seconds = max(0.001, float(globals().get("_MODE_UNLOAD_DEADLINE_SECONDS", 5.0)))
    except (TypeError, ValueError, OverflowError):
        deadline_seconds = 5.0
    unload_deadline = time.monotonic() + deadline_seconds

    def worker() -> None:
        worker_done = threading.Event()
        worker_result: list[dict[str, Any]] = []

        def run_unload() -> None:
            try:
                res = unload_fn(runtime, inference_active=False)
                if not isinstance(res, dict):
                    res = {
                        "success": False,
                        "state": "failed",
                        "reason": "invalid_unload_result",
                        "unloaded": [],
                        "remaining": None,
                    }
            except Exception as exc:
                res = {
                    "success": False,
                    "state": "failed",
                    "reason": type(exc).__name__,
                    "unloaded": [],
                    "remaining": None,
                }
            worker_result.append(res)
            worker_done.set()

        t = threading.Thread(target=run_unload, daemon=True)
        t.start()

        if not worker_done.wait(timeout=deadline_seconds):
            _store_mode_unload_status(app, revision, {
                "success": False,
                "state": "failed",
                "reason": "unload_deadline_exceeded",
                "unloaded": [],
                "remaining": None,
            })
            return

        final_res = dict(worker_result[0])
        detached_cuda: list[str] = []
        failed_cuda: dict[str, str] = {}
        for name in ("embeddings",):
            comp = getattr(app, name, None)
            if comp is not None:
                has_model = getattr(comp, "_model", None) is not None
                is_cuda = str(getattr(comp, "active_device", "") or "").strip().lower().startswith("cuda")
                if has_model and is_cuda:
                    release = getattr(comp, "release", None)
                    if not callable(release):
                        failed_cuda[name] = "release_unavailable"
                        continue
                    remaining_seconds = max(0.001, unload_deadline - time.monotonic())
                    try:
                        release(timeout_seconds=remaining_seconds)
                    except Exception as exc:
                        failed_cuda[name] = type(exc).__name__
                    if getattr(comp, "_model", None) is None:
                        detached_cuda.append(name)
                    else:
                        failed_cuda.setdefault(name, "release_failed")
        if detached_cuda:
            final_res["in_process_cuda_detached"] = detached_cuda
        if failed_cuda:
            final_res["success"] = False
            final_res["state"] = "partial"
            final_res["reason"] = "in_process_cuda_release_incomplete"
            final_res["in_process_cuda_release_failed"] = failed_cuda
            rem = list(final_res.get("remaining") or [])
            for name in failed_cuda:
                rem.append(f"in_process_cuda:{name}")
            final_res["remaining"] = rem

        cur = _get_mode_unload_status(app, revision)
        if isinstance(cur, dict) and cur.get("reason") == "unload_deadline_exceeded":
            return
        _store_mode_unload_status(app, revision, final_res)

    watcher = threading.Thread(target=worker, daemon=True)
    watcher.start()
    return initial


def _perform_deferred_gaming_release(
    app: Any, revision: int, manager_token: Any | None, async_jobs: Any | None
) -> None:
    try:
        runtime = getattr(app, "runtime", None)
        unload = getattr(runtime, "unload_configured_models", None)
        unload_res = unload(timeout_seconds=5.0) if callable(unload) else {
            "success": False, "state": "failed", "reason": "unload_unavailable",
            "unloaded": [], "remaining": None,
        }
        preprocessor = getattr(app, "preprocessor", None)
        prep_running = False
        if preprocessor is not None:
            try:
                # Match the immediate gaming transition: a durable pause or
                # project status does not establish that its step owner drained.
                active_step = getattr(preprocessor, "has_active_project_step", None)
                prep_running = not callable(active_step) or active_step() is not False
            except Exception:
                prep_running = True
        if not prep_running:
            components = {
                "embeddings": getattr(app, "embeddings", None),
            }
            for name, component in components.items():
                if component is not None:
                    rel = getattr(component, "release", None)
                    if callable(rel):
                        try:
                            rel(timeout_seconds=3.0)
                        except Exception:
                            pass
            api = _operational_mode_api()
            if hasattr(api, "_empty_torch_cuda_cache"):
                try:
                    api._empty_torch_cuda_cache(3.0)
                except Exception:
                    pass
        # Deferred completion of the callback is not successful model release.
        # Preserve the backend's failed, partial or pending observation, including
        # unknown remaining inventory; never fabricate a verified empty result.
        if isinstance(unload_res, dict) and type(unload_res.get("success")) is bool:
            final_status = dict(unload_res)
            if final_status.get("state") is None:
                final_status["state"] = "complete" if final_status["success"] else "failed"
        else:
            final_status = {"success": False, "state": "failed", "reason": "invalid_unload_result",
                            "unloaded": [], "remaining": None}
        _store_mode_unload_status(app, revision, final_status)
    except Exception as exc:
        _store_mode_unload_status(app, revision, {"success": False, "state": "failed", "reason": type(exc).__name__,
                                                  "unloaded": [], "remaining": None})
    finally:
        if manager_token is not None and async_jobs is not None:
            end_release = getattr(async_jobs, "end_resource_release", None)
            if callable(end_release):
                end_release(manager_token)


def _is_loopback_client_address(client_address: Any) -> bool:
    try:
        host = str(client_address[0]).split("%", 1)[0]
        return ipaddress.ip_address(host).is_loopback
    except (IndexError, TypeError, ValueError):
        return False


DEBUG_TRACE_HTTP_MAX_BYTES = 8 * 1024 * 1024
SSE_REPLAY_MAX_EVENTS = 10_000


def _json_bytes(data: Any) -> bytes:
    return json_dumps_bytes(data)


def _bound_agent_event_page(status: int, page: dict[str, Any], after_seq: Any) -> tuple[int, dict[str, Any]]:
    return _bound_agent_event_page_impl(
        status,
        page,
        after_seq,
        json_bytes=_json_bytes,
        minimum_json_bytes=_minimum_json_bytes,
        max_bytes=AGENT_EVENT_PAGE_MAX_BYTES,
    )


def _resolve_memory_scope(
    scope: AgentScope | None, *, root: Any = None,
    repository_id: Any = None, task_id: Any = None, session_id: Any = None,
    clone_id: Any = None, worktree_id: Any = None, branch: Any = None,
) -> tuple[AgentScope | None, str | None, bool]:
    """Resolve a scope using its named identity field."""
    supplied = (root, repository_id, task_id, session_id, clone_id, worktree_id, branch)
    if any(value is not None and (
        not isinstance(value, str) or value != value.strip() or "\x00" in value
    ) for value in supplied):
        return None, None, True
    identities = {
        AgentScope.TASK: task_id, AgentScope.SESSION: session_id,
        AgentScope.CLONE: clone_id, AgentScope.WORKTREE: worktree_id,
        AgentScope.BRANCH: branch,
    }
    selected = [(name, value) for name, value in identities.items() if value]
    if scope is None:
        if len(selected) > 1:
            return None, None, True
        if selected:
            scope, identity = selected[0]
            return scope, identity, False
        return (AgentScope.REPOSITORY if root or repository_id else None), None, False
    if scope is AgentScope.GLOBAL:
        return (None, None, True) if selected else (scope, None, False)
    if scope is AgentScope.REPOSITORY:
        return (scope, None, False) if root or repository_id else (None, None, True)
    identity = identities.get(scope)
    return (scope, identity, False) if identity else (None, None, True)


def _parse_memory_scope(value: Any) -> AgentScope | None:
    if value is None or value == "":
        return None
    return AgentScope.parse(value)


def _memory_query_limit(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("memory limit must be an integer") from exc
    return max(1, min(parsed, MAX_MEMORY_QUERY_LIMIT))


def _completion_revision_or_stop(root: Any, repo_tools: Any, repo_state: Any = None) -> tuple[str, dict[str, Any] | None]:
    root_value = str(root or "").strip()
    tracker = repo_state
    fingerprint = getattr(tracker, "fingerprint", None)
    if root_value and callable(fingerprint):
        try:
            state = fingerprint(root_value, force=True)
            revision = str(state.get("fingerprint", "") if isinstance(state, dict) else "").strip()
            if (
                isinstance(state, dict)
                and state.get("success") is not False
                and not state.get("degraded")
                and not state.get("stale")
                and revision
            ):
                return revision, None
        except Exception:
            pass
    snapshotter = getattr(repo_tools, "git_snapshot", None)
    if not root_value or not callable(snapshotter):
        return "", {
            "success": False,
            "terminal": True,
            "retryable": False,
            "stop_code": "completion_repository_revision_unavailable",
            "error": "completion requires a repository snapshot with a non-empty revision",
        }
    try:
        snapshot = snapshotter(root_value)
        revision = str(getattr(snapshot, "revision", "") or "").strip()
        snapshot_status = getattr(snapshot, "status", None)
        if (
            getattr(snapshot, "degraded", False)
            or getattr(snapshot, "error", None)
            or not revision
            or not isinstance(snapshot_status, Mapping)
            or any(state != "clean" for state in snapshot_status.values())
        ):
            raise ValueError("repository snapshot revision unavailable")
    except Exception:
        return "", {
            "success": False,
            "terminal": True,
            "retryable": False,
            "stop_code": "completion_repository_revision_unavailable",
            "error": "completion requires a repository snapshot with a non-empty revision",
        }
    return revision, None


def _memory_lookup_has_identity(*values: Any) -> bool:
    return any(str(value or "").strip() for value in values)


def _agent_question_scope(
    *, payload: Mapping[str, Any], authorized_root: str,
) -> str:
    """Bind question storage to the authorized repository root."""
    reject_retired_tenancy_fields(payload)
    canonical_root = _strict_root_path(authorized_root)
    requested_root = payload.get("root")
    if requested_root not in (None, ""):
        if _strict_root_path(requested_root) != canonical_root:
            raise ValueError("root does not match authenticated scope")

    return str(canonical_root)


def _strict_root_path(raw: Any) -> Path:
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > 4096:
        raise ValueError("root is required")
    candidate = Path(raw.strip()).expanduser()
    if not candidate.is_absolute():
        raise ValueError("root must be an absolute directory")
    try:
        checked_paths = (candidate, *candidate.parents)
        before = {}
        from .repository_scope import _is_redirecting_link
        for path in checked_paths:
            info = path.lstat()
            if _is_redirecting_link(path):
                raise ValueError("symlink or junction roots are not allowed")
            before[path] = (info.st_dev, info.st_ino)
        resolved = candidate.resolve(strict=True)
        for path in checked_paths:
            info = path.lstat()
            if _is_redirecting_link(path) or (info.st_dev, info.st_ino) != before[path]:
                raise ValueError("root path changed during validation")
        resolved_info = resolved.stat()
        candidate_info = candidate.stat()
        if (resolved_info.st_dev, resolved_info.st_ino) != (candidate_info.st_dev, candidate_info.st_ino):
            raise ValueError("root target changed during validation")
    except (OSError, RuntimeError) as exc:
        raise ValueError("root must resolve to an existing allowed directory") from exc
    if not resolved.is_dir():
        raise ValueError("root must resolve to an existing directory")
    return resolved


def _root_is_allowed(root: Path, allowed_roots: Any) -> bool:
    if not isinstance(allowed_roots, list) or not allowed_roots:
        return False
    for raw_allowed in allowed_roots:
        try:
            allowed = _strict_root_path(raw_allowed)
            root.relative_to(allowed)
            return True
        except (ValueError, OSError):
            continue
    return False


def _telemetry_http_outcome(status: int, data: Any, path: str = "") -> tuple[bool, str, bool]:
    """Return reliability success, safe outcome category, and error-record flag."""
    payload = data if isinstance(data, dict) else {}
    if payload.get("response_kind") == "binary_export" and "server_write_status" in payload:
        write_status = payload["server_write_status"]
        if write_status in ("interrupted", "partial", "failed", "not_attempted"):
            return False, "response_write_" + write_status, False
        if write_status != "completed":
            return False, "response_write_unknown", False
    if payload.get("outcome_unknown") is True:
        return False, "outcome_unknown", True
    success = status < 400 and payload.get("success") is not False
    if payload.get("policy_blocked"):
        return True, "policy_block", False
    if payload.get("in_progress"):
        return True, "in_progress", False
    if payload.get("terminal") and status < 500:
        return True, "terminal_client_result", False
    if path == "/api/artifact/get" and payload.get("error") == "artifact not found or expired":
        return True, "terminal_client_result", False
    if success:
        return True, "", False
    if status < 400:
        return False, "application_error", True
    return False, "http_error", True


def _journal_outcome_success(status: int, data: Any) -> bool:
    payload = data if isinstance(data, dict) else {}
    if payload.get("outcome_unknown") is True:
        return False
    return bool(payload.get("terminal") or payload.get("in_progress") or (status < 400 and payload.get("success") is not False))


def _response_phase_latency(data: Any) -> dict[str, float]:
    """Extract only upstream phase timings that were actually measured."""
    latency = data.get("latency", {}) if isinstance(data, dict) else {}
    latency = latency if isinstance(latency, dict) else {}
    def value(name: str) -> float | None:
        if name not in latency:
            return None
        raw = latency[name]
        if isinstance(raw, bool):
            return None
        try:
            measured = float(raw)
            return measured if math.isfinite(measured) and measured >= 0 else None
        except (TypeError, ValueError, OverflowError):
            return None
    return {
        name: measured
        for name in ("queue_wait_ms", "service_ms", "db_wait_ms", "exec_ms", "serialization_ms")
        if (measured := value(name)) is not None
    }


def _log_http_failure(
    logger: Any,
    method: str,
    path: str,
    exc: BaseException,
    *,
    request_id: str = "",
) -> None:
    # Stack locations only: messages, source lines and locals can contain secrets.
    frames = traceback.extract_tb(exc.__traceback__, limit=-32)
    stack = "\n".join(
        f"  File {frame.filename!r}, line {frame.lineno}, in {frame.name}"
        for frame in frames
    )
    safe_request_id = "".join(
        char for char in str(request_id)[:96]
        if (char.isascii() and char.isalnum()) or char in "_.:-"
    )
    logger.error(
        "%s request failed path=%s request_id=%s pid=%s error_type=%s traceback=\n%s",
        method, urlparse(path).path, safe_request_id, os.getpid(), type(exc).__name__, stack or "(unavailable)",
    )





class RequestBodyError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


_CANONICAL_AGENT_ACTION = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
_AGENT_TASK_ACTIONS = frozenset({
    "create", "list", "get", "revise", "transition", "complete", "fail",
    "checkpoint", "rollback", "resume", "heartbeat", "ask", "answer",
    "cleanup_worktree", "reap_expired", "curate_dataset", "budget_increase",
    "claim", "adopt", "repair_session", "projection_restore_preview", "projection_restore",
    "projection_restore_batch_preview", "projection_restore_batch",
})
_AGENT_VERIFICATION_ACTIONS = frozenset({"receipt", "completion", "export", "history", "native_receipt", "project_command"})
_AGENT_BLACKBOARD_RETIRED_FIELDS = frozenset({"key", "value", "approver", "sections", "record"})


def _agent_action_selector(payload: Mapping[str, Any], default: str | None = None) -> str | None:
    if "action" not in payload:
        return default
    action = payload["action"]
    if not isinstance(action, str) or _CANONICAL_AGENT_ACTION.fullmatch(action) is None:
        raise RequestBodyError("action must use canonical lowercase underscore syntax")
    return action


class LocalAIHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server with a hard cap on live handler threads and installation-wide rate limiting.

    ``ThreadingHTTPServer`` is otherwise unbounded: a burst of local agents or a
    misbehaving local client can create hundreds of handler threads before the model
    scheduler's own queue limits are reached. Overload is rejected immediately with a
    small 503 so the hub remains responsive to health checks and existing work.
    """

    daemon_threads = True
    # POSIX can rebind after TIME_WAIT while still excluding a second listener.
    allow_reuse_address = os.name == "posix"
    allow_reuse_port = False
    request_queue_size = 128

    def __init__(self, server_address: tuple[str, int], handler: type[BaseHTTPRequestHandler], *, max_handlers: int = 64, overload_wait_seconds: float = 0.05, defer_activation: bool = False):
        self.max_handlers = max(4, int(max_handlers))
        self.overload_wait_seconds = max(0.0, float(overload_wait_seconds))
        self._overload_retry_after_seconds = 1
        self._overload_body = json_dumps(
            {
                "success": False, "error": "hub overloaded; retry later", "status_code": 503,
                "retryable": True, "retry_after_seconds": self._overload_retry_after_seconds,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        self._handler_slots = threading.BoundedSemaphore(self.max_handlers)
        self._active_handlers = 0
        self._rejected_handlers = 0
        self._handler_stats_lock = threading.Lock()
        # One bounded request window for the local installation.
        self._rate_limit_requests: int = 600   # overridden after config load
        self._rate_limit_window: float = 60.0  # seconds
        self._rate_window: deque[float] = deque()
        self._rate_lock = threading.Lock()
        if not defer_activation:
            super().__init__(server_address, handler)
        else:
            # Reserve the address before opening shared stores, but do not
            # accept TCP connections until startup has completed successfully.
            super().__init__(server_address, handler, bind_and_activate=False)
            try:
                self.server_bind()
            except BaseException:
                self.server_close()
                raise

    def get_request(self) -> tuple[Any, Any]:
        sock, addr = super().get_request()
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except (OSError, AttributeError):
            pass
        return sock, addr

    def server_bind(self) -> None:
        host = str(self.server_address[0]) if isinstance(self.server_address, tuple) else ""
        if host != "127.0.0.1":
            raise RuntimeError("Refusing Local AI Hub network exposure: server.bind must be 127.0.0.1")
        if os.name == "nt":
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is None:
                raise OSError("exclusive Hub listener binding is unavailable")
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()

    def verify_request(self, request: Any, client_address: Any) -> bool:
        """Reject non-loopback peers before any HTTP route, including health."""
        return _is_loopback_client_address(client_address)

    def configure_rate_limit(self, requests: int, window_seconds: float) -> None:
        """Apply config-driven rate limit values after server creation."""
        with self._rate_lock:
            self._rate_limit_requests = max(0, int(requests))
            self._rate_limit_window = max(1.0, float(window_seconds))

    def check_rate_limit(self) -> bool:
        """Apply the installation's request limit without identity partitions."""
        if self._rate_limit_requests <= 0:
            return True  # rate limiting disabled
        with self._rate_lock:
            now = time.monotonic()
            window = self._rate_window
            cutoff = now - self._rate_limit_window
            # Prune old entries; keep list bounded to avoid unbounded growth
            while window and window[0] < cutoff:
                window.popleft()
            if len(window) >= self._rate_limit_requests:
                return False
            window.append(now)
            return True

    def process_request(self, request: Any, client_address: Any) -> None:
        acquired = self._handler_slots.acquire(timeout=self.overload_wait_seconds)
        if not acquired:
            with self._handler_stats_lock:
                self._rejected_handlers += 1
            body = self._overload_body
            # Admission runs on the acceptor. The rejected counter already
            # records overload; telemetry must not delay the rejection or
            # subsequent connections while its locks or writer are busy.
            try:
                # Rejection runs on the acceptor, before Handler.setup can set
                # socket deadlines. A stalled peer must not freeze all clients.
                request.settimeout(1.0)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: application/json; charset=utf-8\r\n"
                    b"Connection: close\r\n"
                    b"Retry-After: 1\r\n"
                    + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
                    + body
                )
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        with self._handler_stats_lock:
            self._active_handlers += 1
        try:
            super().process_request(request, client_address)
        except Exception:
            with self._handler_stats_lock:
                self._active_handlers = max(0, self._active_handlers - 1)
            self._handler_slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._handler_stats_lock:
                self._active_handlers = max(0, self._active_handlers - 1)
            self._handler_slots.release()

    def concurrency_stats(self) -> dict[str, int]:
        with self._handler_stats_lock:
            return {
                "active": self._active_handlers,
                "limit": self.max_handlers,
                "rejected": self._rejected_handlers,
            }


def _task_create_contract(payload: Mapping[str, Any]) -> GoalContract:
    """Parse the canonical nested GoalContract for a new task."""
    if any(key in payload for key in (
        "goal", "objective", "task", "title", "description", "scope", "acceptance_criteria",
        "criteria", "non_goals", "constraints", "risk_profile", "slo_profile", "paths", "criterion",
    )):
        raise ValueError("task_create accepts contract fields only inside contract")
    contract_data = payload.get("contract")
    if not isinstance(contract_data, Mapping):
        raise ValueError("task_create requires contract.goal")
    if not isinstance(contract_data.get("goal"), str) or not contract_data["goal"].strip():
        raise ValueError("task_create requires contract.goal")
    return GoalContract.from_dict(contract_data)


def _safe_agent(handler: Any) -> str:
    headers = getattr(handler, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        value = headers.get("X-LocalAI-Agent")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "generic"


def _async_job_http_status(response: Any) -> int:
    """Map async-job result metadata to the matching transport status."""
    if not isinstance(response, dict):
        return 200
    explicit = response.get("status_code")
    if type(explicit) is int and 400 <= explicit <= 599:
        return explicit
    state = response.get("state")
    if response.get("conflict") is True or state == "conflict":
        return 409
    if state == "expired" or response.get("error") == "async job result expired":
        return 410
    if (response.get("idempotent_replay") is True and response.get("success") is False
            and state in ("failed", "cancelled", "outcome_unknown")):
        # Preserve a specific operation error. An existing terminal job by
        # itself conflicts with resubmission and is not a new server failure.
        status, _ = _api_result_http_response(response)
        return 409 if status == 500 else status
    if response.get("error") == "async job not found":
        return 404
    if state == "rejected" and response.get("retryable") is True:
        return 429
    return 200


from .http_routes_api import Handler as Handler



def validate_network_security(config: dict[str, Any]) -> None:
    server = config.get("server", {})
    security = config.get("security", {})
    if "client_host" in server:
        raise RuntimeError("Refusing remote Hub client: server.client_host was removed")
    if "allow_remote" in security:
        raise RuntimeError("Refusing remote Hub access: security.allow_remote was removed")
    if security.get("allowed_hosts") or security.get("allowed_origins"):
        raise RuntimeError("Refusing remote Hub origins: configured host/origin overrides were removed")
    bind = str(server.get("bind", "127.0.0.1"))
    if bind != "127.0.0.1":
        raise RuntimeError("Refusing Local AI Hub network exposure: server.bind must be 127.0.0.1")


def _require_owned_supervisor_parent(state_dir: Path) -> dict[str, Any]:
    owner_path = state_dir / "supervisor.owner.json"
    deadline = time.monotonic() + 1.0
    while True:
        try:
            owner = json.loads(owner_path.read_text(encoding="utf-8"))
            break
        except FileNotFoundError as exc:
            # Popen returns before the supervisor can publish the verified
            # child/parent identity record. Wait briefly for that atomic write;
            # never accept a missing, malformed, or unverified owner.
            if time.monotonic() >= deadline:
                raise RuntimeError("Hub must be started by an identity-verified supervisor") from exc
            time.sleep(0.01)
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError("Hub must be started by an identity-verified supervisor") from exc
    if not isinstance(owner, dict) or isinstance(owner.get("pid"), bool):
        raise RuntimeError("Hub must be started by an identity-verified supervisor")
    try:
        owner_pid = int(owner.get("pid", 0) or 0)
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError("Hub must be started by an identity-verified supervisor") from exc
    parent_pid = process_parent_pid()
    parent_matches = owner_pid == parent_pid
    if not parent_matches and parent_pid is not None:
        # Windows may insert the python.exe/pythonw.exe launcher as the
        # process's direct parent. Accept only that known interpreter shim
        # when its own parent is the identity-verified supervisor.
        parent_identity = process_identity(parent_pid)
        parent_executable = (
            Path(str(parent_identity.get("executable", ""))).name.casefold()
            if isinstance(parent_identity, dict)
            else ""
        )
        parent_matches = (
            parent_executable in {"python.exe", "pythonw.exe"}
            and process_parent_pid(parent_pid) == owner_pid
        )
    owner_state = process_owner_state(owner, state_dir, "supervisor")
    if not parent_matches or owner_state != "owned":
        raise RuntimeError(
            "Hub must be started by an identity-verified supervisor "
            f"(parent_match={parent_matches}, owner_state={owner_state}, "
            f"owner_pid={owner_pid}, parent_pid={parent_pid})"
        )
    return owner


def _supervisor_gone(supervisor: dict[str, Any], state_dir: Path) -> bool:
    import psutil

    try:
        if process_owner_state(supervisor, state_dir, "supervisor") != "stale":
            return False
        # A failed Windows process-handle probe can also mean access denied.
        # Require absence or positive evidence of PID reuse.
        pid = int(supervisor["pid"])
        if not psutil.pid_exists(pid):
            return True
        identity = process_identity(pid)
        return bool(
            identity
            and identity.get("creation_identity_type") == supervisor.get("creation_identity_type")
            and identity.get("creation_identity") is not None
            and str(identity["creation_identity"]) != str(supervisor.get("creation_identity"))
        )
    except (OSError, psutil.Error, MemoryError):
        return False


def _watch_service_disabled(
    server: LocalAIHTTPServer, state_dir: Path, stop: threading.Event,
    supervisor: dict[str, Any] | None = None, respect_marker: bool = True,
) -> None:
    """Drain the managed child on request or confirmed supervisor loss."""
    marker = state_dir / "service.disabled"
    stale = False
    while not stop.wait(0.5):
        if respect_marker and marker.is_file():
            server.shutdown()
            return
        if supervisor is None:
            continue
        # Use the identity verified at startup, even if a replacement has
        # already published a different owner file.
        gone = _supervisor_gone(supervisor, state_dir)
        if gone and stale and not stop.is_set():
            server.shutdown()
            return
        stale = gone


def serve(config_path: str | None = None) -> None:
    global APP
    # Bind the public port before constructing LocalAIApp. A duplicate/stale service
    # process therefore fails before it starts preprocessing threads or opens the
    # shared SQLite stores, eliminating a major source of lock storms during restart.
    startup_config = load_config(config_path, include_capability_evidence=False)
    validate_network_security(startup_config)
    startup_state_dir = Path(startup_config["server"]["state_dir"]).expanduser().resolve()
    # The supervisor owns the PID record, which can identify a Windows venv launcher.
    supervisor = _require_owned_supervisor_parent(startup_state_dir)
    cfg = startup_config["server"]
    server = LocalAIHTTPServer(
        (cfg.get("bind", "127.0.0.1"), int(cfg.get("port", 11435))),
        Handler,
        max_handlers=int(cfg.get("max_concurrent_requests", 64)),
        overload_wait_seconds=float(cfg.get("overload_wait_seconds", 0.05)),
        defer_activation=True,
    )
    app: LocalAIApp | None = None
    telemetry_start_attempted = False
    stop_watcher = threading.Event()
    try:
        app = LocalAIApp(config_path)
        APP = app
        validate_network_security(APP.config)
        cfg = APP.config["server"]
        state_dir = Path(cfg["state_dir"]).expanduser().resolve()
        if state_dir != startup_state_dir:
            raise RuntimeError("Hub config state directory changed during startup")
        state_dir.mkdir(parents=True, exist_ok=True)
        # Configure rate limiting from security config
        sec_cfg = APP.config.get("security", {})
        server.configure_rate_limit(
            requests=int(sec_cfg.get("rate_limit_requests", 600)),
            window_seconds=float(sec_cfg.get("rate_limit_window_seconds", 60.0)),
        )
        APP.logger.info(
            "hub started version=%s bind=%s port=%s pid=%s parent_pid=%s",
            __version__, cfg.get("bind", "127.0.0.1"), int(cfg.get("port", 11435)),
            os.getpid(), os.getppid(),
        )
        telemetry_start_attempted = True
        APP.telemetry.session_start(os.getpid(), __version__)
        APP.telemetry.record_system("hub_start", success=True)
        server.server_activate()
        respect_marker = bool(APP.config.get("headless", {}).get("respect_disabled_marker", True))
        threading.Thread(target=_watch_service_disabled,
                         args=(server, state_dir, stop_watcher, supervisor, respect_marker),
                         name="local-ai-service-stop", daemon=True).start()
        server.serve_forever()
    finally:
        stop_watcher.set()
        try:
            server.server_close()
        finally:
            if app is not None:
                if telemetry_start_attempted:
                    try:
                        app.telemetry.session_stop()
                        app.telemetry.record_system("hub_stop", success=True)
                        app.telemetry.flush(1.0)
                        app.logger.info("hub stopping version=%s pid=%s", __version__, os.getpid())
                    except Exception:
                        pass
                try:
                    # The supervisor allows 15 seconds for cooperative exit.
                    # Give preprocessing time to finish its current checkpoint
                    # while leaving room for the remaining shutdown phases.
                    if not app.close(timeout=12.0):
                        app.logger.warning("Hub shutdown cleanup remains unconfirmed")
                except Exception:
                    pass
                finally:
                    if APP is app:
                        APP = None


if __name__ == "__main__":
    serve(os.environ.get("LOCAL_AI_CONFIG"))


__all__ = [
    'AGENT_EVENT_PAGE_MAX_BYTES',
    'AGENT_EVENT_PAGE_MAX_LIMIT',
    'AgentScope',
    'Any',
    'ApprovalRequiredError',
    'BaseHTTPRequestHandler',
    'CheckpointResponseBudgetError',
    'CompletionGateError',
    'ConcurrentTaskUpdateError',
    'ConfigError',
    'DEBUG_TRACE_HTTP_MAX_BYTES',
    'DebugTraceObserver',
    'FeatureSet',
    'GoalContract',
    'HTTP_MODE_ACTION_POST_PATHS',
    'HTTP_MODE_GAMING_READ_GET_PATHS',
    'HTTP_MODE_GAMING_READ_POST_PATHS',
    'HTTP_MODE_OPERATOR_GET_PATHS',
    'HTTP_MODE_OPERATOR_POST_PATHS',
    'HTTP_MODE_SAFE_METHOD_REJECTIONS',
    'Handler',
    'ImprovementCandidate',
    'IncidentFingerprint',
    'LocalAIApp',
    'LocalAIHTTPServer',
    'MAX_HTTP_PAGE_RESPONSE_BYTES',
    'MAX_MEMORY_QUERY_LIMIT',
    'MAX_PAGE_SIZE',
    'MAX_PAGE_WINDOW',
    'MONITOR_PATHS',
    'Mapping',
    'MemoryKind',
    'MemoryRecord',
    'MemoryStatus',
    'ModelUnavailableError',
    'Path',
    'QueueFullError',
    'READINESS_COMPONENTS',
    'RecoveryJournal',
    'RepositoryScopeError',
    'RequestBodyError',
    'TaskPlanCheckpointSyncError',
    'RequestHeadReader',
    'RuntimeOverrideConflict',
    'SLOObservation',
    'SSE_REPLAY_MAX_EVENTS',
    'ScopeContext',
    'TaskCheckpoint',
    'TaskIdempotencyConflictError',
    'TaskPage',
    'TaskStatus',
    'TaskWorktreeError',
    'ThreadingHTTPServer',
    'ToolOutcome',
    'VerificationReceipt',
    '_ACTIVE_CONVERSATIONS',
    '_ACTIVE_DELEGATES',
    '_ACTIVE_TRANSCRIPTIONS',
    '_AGENT_BLACKBOARD_RETIRED_FIELDS',
    '_AGENT_TASK_ACTIONS',
    '_AGENT_VERIFICATION_ACTIONS',
    '_ActiveTranscriptionRegistry',
    '_CANONICAL_AGENT_ACTION',
    '_DB_QUERY_MAX_RESPONSE_BYTES',
    '_DB_QUERY_MAX_ROWS',
    '_DB_QUERY_MAX_SQL_BYTES',
    '_DB_QUERY_TIMEOUT_SECONDS',
    '_GAMING_DRAIN_TIMEOUT_SECONDS',
    '_HTTP_MAX_BODY_SECONDS',
    '_HTTP_MAX_JSON_BODY_BYTES',
    '_MODEL_PULL_MAX_RESPONSE_BYTES',
    '_MODEL_PULL_TIMEOUT_SECONDS',
    '_MODE_UNLOAD_STATUS_LOCK',
    '_STATUS_DEPENDENCY_TIMEOUT_SECONDS',
    '_STATUS_TOTAL_BUDGET_SECONDS',
    '__version__',
    '_agent_action_selector',
    '_agent_question_scope',
    '_api_result_http_response',
    '_apply_live_debug_trace_toggle',
    '_async_job_http_status',
    '_bind_repository_memory_provenance',
    '_bound_agent_event_page',
    '_bound_agent_event_page_impl',
    '_completion_revision_or_stop',
    '_config_update_failure_payload',
    '_get_mode_unload_status',
    '_http_admin_action',
    '_http_hardware_capability_error',
    '_http_mode_action',
    '_http_mode_gate_error',
    '_http_mode_policy',
    '_incident_scope_key',
    '_invoke_cancellable_request',
    '_is_client_disconnect',
    '_is_loopback_client_address',
    '_is_loopback_peer',
    '_journal_outcome_success',
    '_json_bytes',
    '_lease_coordination_id',
    '_log_http_failure',
    '_memory_lookup_has_identity',
    '_memory_query_limit',
    '_minimum_json_bytes',
    '_mode_unload_status_key',
    '_normalize_trace_content',
    '_ollama_runner_present',
    '_operational_mode_api',
    '_parse_include_body',
    '_parse_memory_scope',
    '_perform_deferred_gaming_release',
    '_public_gaming_unload_status',
    '_query_int',
    '_reconcile_existing_budget',
    '_recovery_claim_failure_response',
    '_redact_config_secrets',
    '_require_owned_supervisor_parent',
    '_resolve_memory_scope',
    '_response_phase_latency',
    '_root_is_allowed',
    '_safe_agent',
    '_safe_config_file_label',
    '_start_disconnect_monitor',
    '_start_gaming_model_unload',
    '_status_dependency',
    '_store_mode_unload_status',
    '_strict_root_path',
    '_task_create_contract',
    '_telemetry_http_outcome',
    '_trusted_project_context',
    'abandon_staged_capture',
    'annotations',
    'apply_cors_headers',
    'authorized_repository_root',
    'build_context_request',
    'capability_feature_gate',
    'capability_minimum_profile',
    'capability_profile_available',
    'capture_failure',
    'capture_to_artifacts',
    'commit_staged_capture',
    'compose_task_context',
    'configured_state_dir',
    'connect_sqlite',
    'datetime',
    'decide_delivery',
    'deep_merge',
    'default_agent_search_mode',
    'deque',
    'agent_diagnostics_enabled',
    'agent_response_budget_enabled',
    'detailed_diagnostics_enabled',
    'diagnostic_http_operation',
    'diagnostics_disabled_response',
    'handle_post_plan',
    'handle_post_repository_analysis',
    'hashlib',
    'inspect',
    'io',
    'ipaddress',
    'is_busy_error',
    'issue_capture_capability',
    'json',
    'json_dumps',
    'json_dumps_bytes',
    'json_loads',
    'load_config',
    'load_operational_mode',
    'math',
    'normalize_transport_error',
    'nullcontext',
    'origin_allowed',
    'os',
    'pagination_bounds_error',
    'parse_qs',
    'process_identity',
    'process_owner_state',
    'process_parent_pid',
    'project_agent_response',
    'project_aggregate_response',
    'project_pubsub_poll_response',
    'project_status_response',
    'project_wait_event_response',
    'queue',
    're',
    'redact_trace_export',
    'reject_retired_tenancy_fields',
    'repository_search_timeout',
    'reset_context',
    'reset_observer',
    'resolve_project_context',
    'runtime_override_revision',
    'save_runtime_overrides',
    'search_execution_stopped',
    'select',
    'select_get_handler',
    'select_http_routes',
    'select_post_handler',
    'serve',
    'set_context',
    'set_observer',
    'set_operational_mode',
    'socket',
    'sqlite3',
    'stage_capture',
    'sys',
    'threading',
    'time',
    'timezone',
    'traceback',
    'urllib',
    'urlparse',
    'uuid',
    'validate_capture_request',
    'validate_config',
    'validate_network_security',
]
