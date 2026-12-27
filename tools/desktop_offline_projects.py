"""Read persisted project registrations when the desktop cannot reach the Hub."""
from __future__ import annotations

import math
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from local_ai_hub.registered_project_snapshot import registered_project_record
from local_ai_hub.repository_scope import (
    RepositoryScopeError, authorized_missing_registration, authorized_repository_root, repository_authorization_scope,
)
from tools.desktop_dispatch_coordination import _offline_registry


_RECORDED_STATUSES = frozenset({
    "complete", "completed", "ready", "idle", "running", "indexing", "error", "failed",
    "degraded", "unavailable", "missing", "stale", "paused", "waiting", "queued", "pending",
    "outcome_unknown", "terminal_failure", "unknown",
})
_RECORDED_PHASES = frozenset({
    "code_index", "complete", "file_card_enrichment", "files", "hash", "inventory", "project",
    "rag", "serena_optional", "serena", "call_graph", "deterministic", "diagnostics",
    "hot_queries", "lexical", "preprocess", "search", "unknown",
})


def _recorded_time(value: Any) -> float | int | None:
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None


def listener_confirmed_absent(client: Any) -> bool:
    """Check the Windows TCP listener table after a read-only readiness timeout."""
    if sys.platform != "win32" or not str(getattr(client, "base_url", "")).startswith("http://127.0.0.1:"):
        return False
    port = getattr(client, "_http_port", None)
    if type(port) is not int or not 1 <= port <= 65535:
        return False
    try:
        import psutil
    except ImportError:
        return False
    try:
        connections = psutil.net_connections(kind="tcp")
        for connection in connections:
            if connection.status != psutil.CONN_LISTEN:
                continue
            if not connection.laddr:
                return False
            if connection.laddr[1] == port:
                return False
        return True
    except (OSError, ValueError, IndexError, psutil.Error):
        return False


def _registered_rows(registry: Any, deadline: float):
    """Stream one read snapshot without retaining unauthorized registry rows."""
    with closing(registry._read_connection(deadline=deadline)) as con:
        cursor = con.execute(
            "SELECT root, status, phase, paused, retry_after, next_check_at, updated_at, last_error, registered_at "
            "FROM projects ORDER BY root"
        )
        while batch := cursor.fetchmany(256):
            if time.monotonic() >= deadline:
                raise RuntimeError("Local project registry read exceeded its deadline.")
            yield from batch


def offline_projects(control: Any) -> dict[str, Any]:
    config, registry, _ = _offline_registry(control)
    deadline = time.monotonic() + 3.0
    projects = []
    unavailable = excluded = invalid = 0
    with repository_authorization_scope(), closing(_registered_rows(registry, deadline)) as rows:
        for root, status, phase, paused, retry_after, next_check, updated, error, registered_at in rows:
            if time.monotonic() >= deadline:
                raise RuntimeError("Local project registry read exceeded its deadline.")
            if registered_project_record(root, registered_at) is None:
                invalid += 1
                continue
            missing = False
            try:
                canonical = authorized_repository_root(config, root)
                if Path(canonical) != Path(root):
                    excluded += 1
                    continue
            except RepositoryScopeError as exc:
                if exc.code == "invalid_root":
                    canonical = authorized_missing_registration(config, root)
                    if canonical is None:
                        unavailable += 1
                        continue
                    missing = True
                else:
                    excluded += 1
                    continue
            # The live status endpoint never publishes stored exception text.
            # Offline snapshots must not expose paths, credentials or command output.
            safe_error = error if isinstance(error, str) and error in {
                "project_cleanup_pending", "code_index_budget_limited",
                "project_root_missing", "checkpoint_outcome_unknown",
            } else None
            projects.append({
                "root": canonical, "project": Path(canonical).name or canonical,
                "root_available": not missing, "status": "missing" if missing else "unavailable", "phase": "unknown",
                "paused": paused == 1,
                "recorded_status": status if isinstance(status, str) and status in _RECORDED_STATUSES else "unknown",
                "recorded_phase": phase if isinstance(phase, str) and phase in _RECORDED_PHASES else "unknown",
                "retry_after": _recorded_time(retry_after), "next_check_at": _recorded_time(next_check),
                "updated_at": _recorded_time(updated),
                "error_code": safe_error,
                "last_error_short": safe_error or ("Recorded error unavailable while Hub is offline." if error else None),
            })
    security = config.get("security", {})
    scoped = not isinstance(security, dict) or "allowed_roots" in security
    return {
        "success": True, "projects": projects, "snapshot_stale": True,
        "desktop_read_source": "local_registry_hub_unavailable",
        "unavailable_count": unavailable, "excluded_count": excluded,
        "invalid_count": None if scoped else invalid,
    }
