"""Read persisted project registrations when the desktop cannot reach the Hub."""
from __future__ import annotations

import time
from contextlib import closing
from pathlib import Path
from typing import Any

from local_ai_hub.repository_scope import (
    RepositoryScopeError, authorized_missing_registration, authorized_repository_root, repository_authorization_scope,
)
from tools.desktop_dispatch_coordination import _offline_registry


def offline_projects(control: Any) -> dict[str, Any]:
    config, registry, _ = _offline_registry(control)
    deadline = time.monotonic() + 3.0
    rows = []
    with closing(registry._read_connection(deadline=deadline)) as con:
        cursor = con.execute(
            "SELECT root, status, phase, paused, retry_after, next_check_at, updated_at, last_error "
            "FROM projects ORDER BY root"
        )
        while batch := cursor.fetchmany(256):
            if time.monotonic() >= deadline:
                raise RuntimeError("Local project registry read exceeded its deadline.")
            rows.extend(batch)
    projects = []
    unavailable = excluded = 0
    with repository_authorization_scope():
        for root, status, phase, paused, retry_after, next_check, updated, error in rows:
            if time.monotonic() >= deadline:
                raise RuntimeError("Local project registry read exceeded its deadline.")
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
            projects.append({
                "root": canonical, "project": Path(canonical).name or canonical,
                "root_available": not missing, "status": "missing" if missing else "unavailable", "phase": "unknown",
                "paused": paused == 1, "recorded_status": status, "recorded_phase": phase,
                "retry_after": retry_after, "next_check_at": next_check, "updated_at": updated,
                "last_error_short": str(error)[:512] if error else None,
            })
    return {
        "success": True, "projects": projects, "snapshot_stale": True,
        "desktop_read_source": "local_registry_hub_unavailable",
        "unavailable_count": unavailable, "excluded_count": excluded,
    }
