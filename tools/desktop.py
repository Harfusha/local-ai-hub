"""Local, allowlisted JSON bridge for the Rust desktop. No GUI or listening socket."""
from __future__ import annotations

import argparse
import json
import http.client
import uuid
import os
import stat
import zipfile
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.service_entry import _service_source

# Match the managed service's installed package or editable checkout.
sys.path.insert(0, str(_service_source(ROOT)))

from local_ai_hub.client import HubClient
from local_ai_hub.process_utils import hidden_run_kwargs
from local_ai_hub.rag_constants import RAG_WORKSPACE_MAX_LIMIT, RAG_WORKSPACE_MAX_OFFSET

LIFECYCLE = frozenset({"start", "stop", "restart"})
MODES = ("active", "gaming", "maintenance", "preprocessing")
MAX_VISION_IMAGE_BYTES = 8 * 1024 * 1024
MAX_VISION_IMAGE_DIMENSION = 8192
MAX_VISION_IMAGE_PIXELS = 16_000_000
VIEWS = {
    "Overview": "/api/live/status?light=1&scope=process",
    "Requests": "/api/live/status?light=1&scope=process",
    "Active requests": "/api/live/status?light=1&scope=process",
    "Scheduler queue": "/api/live/status?light=1&scope=process",
    "Scheduler running": "/api/live/status?light=1&scope=process",
    "Recovery journal": "/api/live/status?light=1&scope=process",
    "Async jobs": "/api/live/status?light=1&scope=process",
    "Work orders": "/api/live/status?light=1&scope=process",
    "Laya": "/api/live/status?light=1&scope=process",
    "Commands": "/api/live/status?scope=process",
    "Process sessions": "/api/metrics?scope=process",
    "Recent errors": "/api/live/status?light=1&scope=process",
    "Models & search": "/api/live/status?light=1&scope=process",
    "Search runtimes": "/api/live/status?light=1&scope=process",
    "Optimization": "/api/live/status?light=1&scope=process",
    "Model statistics": "/api/live/status?light=1&scope=process",
    "Execution profiles": "/api/live/status?light=1&scope=process",
    "Cache layers": "/api/live/status?light=1&scope=process",
    "Agent statistics": "/api/live/status?light=1&scope=process",
    "Execution routes": "/api/live/status?light=1&scope=process",
    "Laya capture": "/api/live/status?light=1&scope=process",
    "Runtime health": "/api/live/status?light=1&scope=process",
    "Settings": "/api/config",
    "Trace index": "/api/debug-traces?limit=100",
    "Projects": "/api/preprocess/projects",
    "Project and diagnostics archives": "/api/preprocess/status",
    "Tasks": "/api/agent-state/tasks?limit=100&include_stale=true",
    "Memory": "/api/agent-state/memory",
    "Activity": "/api/live",
    "Service health": "/api/logs/tail?lines=250",
    "Settings — activity mode": "/api/mode",
    "Search workspaces": "/api/rag/workspaces",
    "File leases": "/api/leases",
    "Hardware": "/api/hardware/system",
    "Tray resources": "/api/desktop/resources",
    "Model inventory": "/api/models",
    "Model configuration": "/api/config",
    "Ollama management": "/api/models/manage",
    "Endpoint analytics": "/api/telemetry/endpoint-stats",
    "Benchmark": "/api/benchmark/summary",
    "Telemetry report": "/api/telemetry/report",
    "Capabilities": "/api/capabilities",
    "Workflow usage": "/api/adoption",
    "Resident inventory": "/api/models/resident",
    "GPU": "/api/hardware/gpu",
    "Audit": "/api/audit/tail",
}

SCOPED = frozenset({"Tasks", "Memory", "Incidents", "File leases", "Project and diagnostics archives"})
MAINTENANCE = {
    "Optimize databases": ("/api/maintenance/optimize_db", {}),
    "Purge expired cache (7 days)": ("/api/maintenance/purge_cache", {"days": 7}),
    "Cleanup stale agent state": ("/api/agent-state/cleanup", {}),
    "Purge detailed traces": ("/api/debug-traces/purge", {"confirm": True}),
    "Reset all statistics": ("/api/telemetry/endpoint-stats/reset", {"root": "", "purge_telemetry": True}),
}


class DesktopOutcomeUnknownError(RuntimeError):
    """The operation was dispatched but its completion could not be confirmed."""


def _unknown_outcome_receipt(error: str) -> dict[str, Any]:
    return {
        "ok": False,
        "error": f"Outcome unknown: {error}. Inspect the operation state before retrying.",
        "outcome_unknown": True,
        "do_not_retry": True,
    }


def _endpoint_stats_path(root: str) -> str:
    path = VIEWS["Endpoint analytics"]
    if not root.strip():
        return path
    directory = Path(root).expanduser().resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("Repository root must be a directory.")
    return path + "?" + urlencode({"root": str(directory)})


class HubControl:
    """Explicit, bounded operations only. Reads must never start the service."""

    def __init__(self, config: str | None = None) -> None:
        self.config = config or (str(ROOT / "config.toml") if (ROOT / "config.toml").is_file() else None)

    def _client(self) -> HubClient:
        return HubClient(config_path=self.config, auto_start=False)

    @staticmethod
    def _reachable(client: HubClient, *, confirm_timeout: bool = True) -> bool:
        from tools.desktop_dispatch_observability import read_reachable

        return read_reachable(client, confirm_timeout=confirm_timeout)

    def online(self) -> bool:
        client = self._client()
        try:
            return self._reachable(client)
        finally:
            client.close()

    def _cli(self, args: tuple[str, ...], timeout: float, *, structured: bool = False) -> Any:
        env = os.environ.copy()
        if self.config is not None:
            env["LOCAL_AI_CONFIG"] = self.config
        completed = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "hubctl.py"), *args],
            cwd=ROOT, env=env, timeout=timeout, check=False,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            **hidden_run_kwargs(),
        )
        if structured:
            output = completed.stdout.strip()
            try:
                report = json.loads(output)
            except ValueError:
                report = {"output": output[-200_000:]}
            return {"success": completed.returncode == 0 and not (
                        isinstance(report, dict) and report.get("success") is False),
                    "exit_code": completed.returncode, "report": report,
                    "stderr": completed.stderr.strip()[-4000:]}
        if completed.returncode:
            raise RuntimeError(
                f"Hub command failed (exit {completed.returncode}): "
                + (completed.stderr.strip() or completed.stdout.strip())[-4000:]
            )
        return completed.stdout.strip()

    def lifecycle(self, action: str) -> str:
        if action not in LIFECYCLE:
            raise ValueError("Unsupported lifecycle action")
        if action == "start" and self.online():
            return "Hub is already online."
        # Stop even if unreachable: a managed supervisor may be warming up.
        return self._cli((action,), timeout=760)

    def mode(self, value: str) -> str:
        if value not in MODES:
            raise ValueError("Unsupported activity mode")
        return self._cli(("mode", value), timeout=30)

    def maintenance(self, action: str) -> dict[str, Any]:
        path, payload = MAINTENANCE[action]
        client = self._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            result = client.post(path, dict(payload), timeout=120.0)
            if result.get("outcome_unknown"):
                raise DesktopOutcomeUnknownError(str(result.get("error") or "Hub did not confirm completion"))
            if result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Hub did not confirm completion"))
            return result
        finally:
            client.close()

    def read(
        self,
        view: str,
        root: str = "",
        period: str = "process",
        *,
        after: int = 0,
        before: int | None = None,
        limit: int | None = None,
        offset: int | None = None,
        query: str = "",
        desktop_monitor: bool = False,
    ) -> dict[str, Any]:
        path = VIEWS[view]
        if limit is not None or offset is not None:
            if view == "Trace index" and limit is None:
                if type(offset) is not int or not 0 <= offset < (1 << 63):
                    raise ValueError("Trace index offset is invalid")
                path += "&offset=" + str(offset)
            elif view == "Activity":
                if type(limit) is not int or not 1 <= limit <= 1000 or offset is not None:
                    raise ValueError("Invalid Activity page size")
            elif view == "Active requests":
                if type(limit) is not int or not 1 <= limit <= 24 or type(offset) is not int or not 0 <= offset <= 1_000_000:
                    raise ValueError("Invalid active request page")
            elif view == "Search workspaces":
                if (
                    type(limit) is not int
                    or not 1 <= limit <= RAG_WORKSPACE_MAX_LIMIT
                    or type(offset) is not int
                    or not 0 <= offset <= RAG_WORKSPACE_MAX_OFFSET
                    or not isinstance(query, str)
                    or len(query) > 256
                    or any(ord(char) < 32 for char in query)
                ):
                    raise ValueError("Invalid Search workspaces page")
                params = {"limit": limit, "offset": offset}
                if query.strip():
                    params["query"] = query.strip()
                path += "?" + urlencode(params)
            else:
                raise ValueError("Paging limit or offset is only supported for Active requests, Search workspaces and Trace index")
        if period not in {"process", "window"}:
            raise ValueError("Invalid metrics period")
        if view == "Activity":
            if type(after) is not int or not 0 <= after < (1 << 63):
                raise ValueError("Activity cursor must be a non-negative integer")
            if before is not None and (type(before) is not int or not 1 <= before < (1 << 63) or after != 0):
                raise ValueError("Activity cursor is invalid")
            cursor_key = "before" if before is not None else "after"
            cursor_value = before if before is not None else after
            path = "/api/live?" + urlencode({cursor_key: cursor_value, "limit": limit if limit is not None else 50})
        elif view == "Commands":
            path = "/api/live/status?" + urlencode({"scope": period})
        elif path.startswith("/api/live/status?"):
            path = "/api/live/status?" + urlencode({"light": 1, "scope": period})
            if view == "Active requests" and limit is not None:
                path += "&" + urlencode({"active_limit": limit, "active_offset": offset})
        elif view == "Process sessions":
            path = "/api/metrics?" + urlencode({"scope": period})
        if view == "Endpoint analytics":
            path = _endpoint_stats_path(root)
        elif view in SCOPED:
            if not root.strip():
                raise ValueError("Select an explicit repository root first.")
            root_path = Path(root).expanduser().resolve(strict=True)
            if not root_path.is_dir():
                raise ValueError("Repository root must be a directory.")
            path += ("&" if "?" in path else "?") + urlencode({"root": str(root_path)})
        client = self._client()
        try:
            if not self._reachable(client):
                readiness = getattr(client, "_readiness_local", None)
                if view == "Projects":
                    from tools.desktop_offline_projects import listener_confirmed_absent, offline_projects

                    if (getattr(readiness, "connection_refused", False) is True
                            or (getattr(readiness, "transport_timeout", False) is True
                                and listener_confirmed_absent(client))):
                        return offline_projects(self)
                raise RuntimeError("Hub is not reachable. Use Start Hub if it is stopped.")
            monitor_resources = (
                desktop_monitor is True and view == "Tray resources"
                and path == "/api/desktop/resources"
            )
            get_options = {"timeout": 15.0, "requires_heavy_work": False}
            if monitor_resources:
                get_options["desktop_monitor"] = True
            if view == "Projects":
                from tools.desktop_project_pages import desktop_project_pages

                data = desktop_project_pages(client)
            else:
                data = client.get(path, **get_options)
            if (view == "Projects" and data.get("success") is False
                    and data.get("request_not_sent") is True and data.get("outcome_unknown") is False
                    and data.get("terminal") is True and data.get("retryable") is False):
                from tools.desktop_offline_projects import listener_confirmed_absent, offline_projects

                refused = data.get("connection_refused") is True
                timed_out_before_send = (data.get("status_code") == 503
                                         and data.get("error") == "read request unavailable after bounded transport recovery")
                # Windows can time out connecting to an absent listener. Confirm
                # absence independently before using the complete local snapshot.
                if refused or (timed_out_before_send and listener_confirmed_absent(client)):
                    return offline_projects(self)
            if view in {"Projects", "Project and diagnostics archives"} and (
                data.get("success") is not True or not isinstance(data.get("projects"), list)
            ):
                raise RuntimeError(str(data.get("error") or data.get("error_code") or "Project inventory unavailable"))
            # A reachable Hub can return a valid, degraded aggregate. Preserve
            # its failure and dependency evidence for the health workspace.
            # Transport failures and unidentifiable responses remain errors.
            degraded_health = (
                view in {"Overview", "Runtime health", "Search runtimes", "Optimization"}
                and data.get("hub_online") is True
                and data.get("degraded") is True
                and isinstance(data.get("dependency_status"), dict)
            )
            if (data.get("success") is False and not degraded_health) or data.get("outcome_unknown"):
                if view == "Audit" and not data.get("error") and not data.get("error_code"):
                    reason = {
                        "flush_incomplete": "Audit events have not finished saving. Refresh the audit view.",
                        "storage_unavailable": "Audit storage is unavailable.",
                        "disabled": "Audit recording is disabled.",
                    }.get(str(data.get("state")))
                    if reason:
                        raise RuntimeError(reason)
                raise RuntimeError(str(data.get("error") or data.get("error_code") or "Hub request failed"))
            if view == "Activity":
                events = data.get("events")
                cursor, oldest = data.get("cursor"), data.get("oldest")
                if (data.get("success") is not True or not isinstance(events, list)
                        or type(cursor) is not int or not 0 <= cursor < (1 << 63)
                        or type(oldest) is not int or not 0 <= oldest <= cursor
                        or any(not isinstance(event, dict) or type(event.get("seq")) is not int
                               or not 1 <= event["seq"] <= cursor for event in events)):
                    raise RuntimeError("Activity history is incomplete. Refresh the activity view.")
            if view in {"Model statistics", "Agent statistics", "Cache layers", "Execution routes"}:
                # Light status deliberately never loads historical SQLite reports.
                # An explicitly opened metrics view needs the scoped aggregate.
                aggregate = client.get(
                    "/api/telemetry/report?" + urlencode({"days": 30, "scope": period}), **get_options,
                )
                report = aggregate.get("report")
                if (aggregate.get("success") is not True or aggregate.get("outcome_unknown")
                        or not isinstance(report, dict) or not isinstance(report.get("summary"), dict)):
                    raise RuntimeError(str(aggregate.get("error") or "Metrics aggregate unavailable"))
                summary = report["summary"]
                required = {"Model statistics": "by_model", "Agent statistics": "by_agent",
                            "Cache layers": "cache_layers", "Execution routes": "execution_routes"}[view]
                # HTTP and inference events can exist without a recorded route.
                # An empty route projection does not establish zero route usage.
                route_unobserved = view == "Execution routes" and report.get(required) == []
                data["observability"] = {
                    **summary,
                    **{key: report[key] for key in ("by_model", "by_agent", "cache_layers", "execution_routes") if key in report},
                    "scope": report.get("scope", summary.get("scope")),
                    "reason": report.get("reason") or summary.get("reason") or (
                        "execution_route_not_observed" if route_unobserved else None),
                    "data_available": (report.get("status") != "unavailable" and isinstance(report.get(required), list)
                                       and not route_unobserved and summary.get("enabled") is not False
                                       and not summary.get("degraded")),
                    "stale": bool(summary.get("stale") or summary.get("summary_cache_stale")),
                }
            if view == "Project and diagnostics archives":
                data["desktop_project_scope"] = {
                    "selected_root": root, "resolved_root": str(root_path),
                }
            if view == "Search workspaces" and isinstance(data.get("workspaces"), list):
                data["workspaces"] = [
                    {key: value for key, value in item.items() if key != "workspace"}
                    for item in data["workspaces"] if isinstance(item, dict)
                ]
            if (view in {"Overview", "Models & search"}
                    and not isinstance(data.get("overview_resident_models"), dict)
                    and not isinstance(data.get("loaded_model_details"), list)
                    and not isinstance(data.get("loaded_models"), list)):
                try:
                    resident_options = {"timeout": 1.5, "requires_heavy_work": False}
                    if desktop_monitor is True and view == "Overview":
                        resident_options["desktop_monitor"] = True
                    resident = client.get("/api/models/resident", **resident_options)
                    if (isinstance(resident, dict) and resident.get("success") is True
                            and not resident.get("outcome_unknown")):
                        data["overview_resident_models"] = resident
                except (OSError, RuntimeError, ValueError):
                    pass  # The overview remains available when inventory cannot be read.
            if view == "Models & search":
                try:
                    training_status = client.get(
                        "/api/model-training/status",
                        timeout=1.5,
                        requires_heavy_work=False,
                    )
                    if (isinstance(training_status, dict)
                            and training_status.get("success") is True
                            and training_status.get("storage_status") in {"available", "unavailable"}
                            and not training_status.get("outcome_unknown")):
                        data["model_training_status"] = training_status
                    else:
                        data["model_training_status"] = {
                            "success": False,
                            "storage_status": "unavailable",
                        }
                except (OSError, RuntimeError, ValueError):
                    data["model_training_status"] = {
                        "success": False,
                        "storage_status": "unavailable",
                    }
            if view == "Overview":
                try:
                    endpoints = client.get(_endpoint_stats_path(root), timeout=1.5, requires_heavy_work=False)
                    if (isinstance(endpoints, dict) and endpoints.get("success") is True
                            and endpoints.get("available") is not False and not endpoints.get("outcome_unknown")):
                        summary = {
                            key: endpoints[key] for key in ("window", "total_items", "unused_count", "slow_count", "failing_count")
                            if key in endpoints
                        }
                        rows = endpoints.get("items")
                        if isinstance(rows, list) and len(rows) == endpoints.get("total_items"):
                            counts = [row.get("unknown_calls") if isinstance(row, dict) else None for row in rows]
                            if all(type(count) is int and count >= 0 for count in counts):
                                summary["unknown_outcomes"] = sum(counts)
                        data["overview_endpoint_stats"] = summary
                except (OSError, RuntimeError, ValueError):
                    pass
            if view == "Activity":
                status_path = "/api/live/status?" + urlencode({"light": 1, "scope": period})
                try:
                    watch_status = client.get(status_path, timeout=15.0, requires_heavy_work=False)
                    if watch_status.get("success") is False or watch_status.get("outcome_unknown"):
                        watch_status = {"success": False, "error": "Live status unavailable"}
                except Exception:
                    watch_status = {"success": False, "error": "Live status unavailable"}
                data["watch_status"] = watch_status
            if view == "GPU" and desktop_monitor is not True:
                try:
                    data["gpu_reservation"] = client.post(
                        "/api/gpu-reservation", {"action": "status"}, timeout=15.0,
                    )
                except Exception:
                    data["gpu_reservation"] = {
                        "success": False, "state": "unknown",
                        "error": "GPU reservation status unavailable",
                    }
            return data
        finally:
            client.close()

    def telemetry_report(self, days: int) -> dict[str, Any]:
        if type(days) is not int or not 1 <= days <= 365:
            raise ValueError("days must be an integer from 1 through 365")
        client = self._client()
        try:
            if not self._reachable(client):
                raise RuntimeError("Hub is not reachable.")
            result = client.get(
                "/api/telemetry/report?" + urlencode({"days": days, "scope": "window"}),
                timeout=15.0, requires_heavy_work=False,
            )
            if result.get("success") is False or result.get("outcome_unknown"):
                raise RuntimeError(str(result.get("error") or "Telemetry report is unavailable"))
            return result
        finally:
            client.close()

    def activity_page(self, *, after: int = 0, before: int | None = None) -> dict[str, Any]:
        if type(after) is not int or not 0 <= after < (1 << 63):
            raise ValueError("Activity cursor is invalid")
        if before is not None and (type(before) is not int or not 1 <= before < (1 << 63) or after != 0):
            raise ValueError("Activity cursor is invalid")
        params = {"limit": 50, "before" if before is not None else "after": before if before is not None else after}
        client = self._client()
        try:
            if not self._reachable(client):
                raise RuntimeError("Hub is not reachable.")
            data = client.get("/api/live?" + urlencode(params), timeout=15.0, requires_heavy_work=False)
            if data.get("success") is False or data.get("outcome_unknown"):
                raise RuntimeError(str(data.get("error") or "Activity history is unavailable"))
            return data
        finally:
            client.close()


def _working_tree_files(control: HubControl, root: str) -> dict[str, Any]:
    """Names and XY states only. Never issue a staging or publication revision."""
    from local_ai_hub.config import load_config
    from local_ai_hub.process_utils import clean_git_env, run_hidden
    from local_ai_hub.repository_scope import authorized_repository_root
    from local_ai_hub.split_changes import _parse_status

    root = authorized_repository_root(load_config(control.config, probe_hardware=False), root)
    env = clean_git_env(extra_env={
        "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1", "LC_ALL": "C",
    })

    def git(*args: str) -> bytes:
        result = run_hidden(
            ["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", *args],
            cwd=str(root), env=env, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=10.0, max_output_bytes=4 * 1024 * 1024,
        )
        if result.returncode or getattr(result, "stdout_truncated", False):
            raise RuntimeError("Git inventory unavailable or exceeds the preview limit")
        return result.stdout

    top = Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve(strict=True)
    if top != Path(root).resolve(strict=True):
        raise ValueError("Expected the Git worktree root")
    statuses = _parse_status(git(
        "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames",
        "--ignore-submodules=none",
    ))
    files = []
    size = 0
    for path, status in statuses.items():
        size += len(json.dumps(path, ensure_ascii=True)) + 48
        if size > 1_000_000 or len(files) >= 10000:
            break
        files.append({"path": path, "status": status})
    return {
        "success": True, "quick_status": True, "total_files": len(statuses),
        "truncated": len(files) != len(statuses), "clusters": [{"changes": files}],
    }


def explicit_root(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Select an explicit repository root.")
    path = Path(value).expanduser().resolve(strict=True)
    if not path.is_dir():
        raise ValueError("Repository root must be a directory.")
    return str(path)


def text_field(data: dict[str, Any], key: str, limit: int = 4096) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Invalid or missing {key}")
    return value.strip()


def validate_vision_image(raw: bytes) -> tuple[str, int, int]:
    """Decode a bounded still image fully before issuing a vision request."""
    from io import BytesIO

    from PIL import Image

    mime_types = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
    try:
        with Image.open(BytesIO(raw), formats=tuple(mime_types)) as image:
            image_format = image.format
            width, height = image.size
            animated = image_format == "WEBP" and image.is_animated
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise ValueError("Choose a valid PNG, JPEG or WebP image") from exc

    mime = mime_types.get(image_format or "")
    if mime is None:
        raise ValueError("Unsupported image format; choose PNG, JPEG or WebP")
    if animated:
        raise ValueError("Choose a still WebP image")
    if (
        width < 1
        or height < 1
        or width > MAX_VISION_IMAGE_DIMENSION
        or height > MAX_VISION_IMAGE_DIMENSION
        or width * height > MAX_VISION_IMAGE_PIXELS
    ):
        raise ValueError(
            f"Image dimensions exceed {MAX_VISION_IMAGE_DIMENSION} pixels per side "
            f"or {MAX_VISION_IMAGE_PIXELS} total pixels"
        )

    try:
        with Image.open(BytesIO(raw), formats=(image_format,)) as image:
            image.verify()
        with Image.open(BytesIO(raw), formats=(image_format,)) as image:
            if image.size != (width, height):
                raise ValueError("Image dimensions changed while validating")
            image.load()
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise ValueError("Choose a valid PNG, JPEG or WebP image") from exc
    return mime, width, height


def memory_scope_fields(args: dict[str, Any]) -> dict[str, Any]:
    """Select exactly one scope; never infer a narrower identity from a key."""
    from local_ai_hub.agent_identity import AgentScope
    scope = AgentScope(args.get("scope", "repository")).value
    payload = {"root": explicit_root(args.get("root")), "scope": scope}
    field = {"task": "task_id", "session": "session_id", "clone": "clone_id",
             "worktree": "worktree_id", "branch": "branch"}.get(scope)
    if field:
        payload[field] = text_field(args, field, 200)
    return payload


def plan_text_patch(args: dict[str, Any], *, task: bool, create: bool = False,
                    current_task: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate explicit plan fields without replacing omitted data or clipping edits."""
    result: dict[str, Any] = {}
    if create or "title" in args:
        title = args.get("title")
        if (not isinstance(title, str) or not title.strip()
                or len(title) > (240 if task else 160)):
            raise ValueError("Invalid plan title")
        result["title"] = title
    for key, limit in (("description", 32768), ("next_action", 8192),
                       ("accountable_role", 128), ("blocker", 8192)):
        if key not in args or (not task and key not in {"description", "accountable_role"}):
            continue
        value = args[key]
        if not isinstance(value, str) or len(value) > limit or "\x00" in value:
            raise ValueError(f"Invalid plan field: {key}")
        if key == "accountable_role" and not value.strip():
            raise ValueError("Accountable role cannot be blank; leave the existing field unchanged")
        result[key] = (value or None) if key == "blocker" else value
    if not task and "lifecycle" in args:
        lifecycle = args["lifecycle"]
        if lifecycle not in ("draft", "active", "paused", "cancelled"):
            raise ValueError("Only draft, active, paused and cancelled may be selected; archive separately, completion requires evidence")
        result["lifecycle"] = lifecycle
    if not task and "default_target_ref" in args:
        from local_ai_hub.repo_plan.schema_validation import TARGET_REF_REGEX
        target = args["default_target_ref"]
        if not isinstance(target, str) or (target and not TARGET_REF_REGEX.fullmatch(target)):
            raise ValueError("Invalid default target ref; use refs/heads/... or blank for none")
        result["default_target_ref"] = target or None
    if "spec_refs_json" in args:
        from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError, validate_plan_dict
        raw = args["spec_refs_json"]
        if not isinstance(raw, str) or len(raw) > 100000:
            raise ValueError("Invalid bounded specification references")
        try:
            spec_refs = json.loads(raw)
            if not isinstance(spec_refs, list) or len(spec_refs) > 64:
                raise ValueError("Specification references must be an array of at most 64 entries")
            validate_plan_dict({
                "schema_version": 1,
                "id": "plan_desktop",
                "title": "Desktop specification validation",
                "description": "",
                "lifecycle": "draft",
                "default_target_ref": None,
                "spec_refs": spec_refs,
                "tasks": {},
            })
        except (ValueError, TypeError, RecursionError, RepoPlanValidationError) as exc:
            raise ValueError("Invalid specification references: expected canonical path and revision objects") from exc
        result["spec_refs"] = spec_refs
    if task:
        for key, choices in (
            ("kind", ("code", "documentation", "analysis", "operation")),
            ("work_phase", ("discovery", "implementation", "verification", "integration")),
        ):
            if key in args:
                if args[key] not in choices:
                    raise ValueError(f"Invalid plan task {key}")
                result[key] = args[key]
        if "order" in args:
            order = args["order"]
            if not isinstance(order, str) or not order.isascii() or not order.isdecimal() or len(order) > 10 or int(order) > 1_000_000_000:
                raise ValueError("Invalid task order (0–1000000000)")
            result["order"] = int(order)
        if "depends_on_json" in args:
            from local_ai_hub.repo_plan.schema_validation import PLAN_ID_REGEX, TASK_ID_REGEX
            raw = args["depends_on_json"]
            if not isinstance(raw, str) or len(raw) > 50000:
                raise ValueError("Invalid bounded dependency JSON")
            try:
                deps = json.loads(raw)
            except (ValueError, RecursionError) as exc:
                raise ValueError("Dependencies must be a JSON array of plan_id/task_id objects") from exc
            if not isinstance(deps, list) or len(deps) > 256:
                raise ValueError("Dependencies must be an array of at most 256 entries")
            seen = set()
            for dep in deps:
                if (not isinstance(dep, dict) or set(dep) != {"plan_id", "task_id"}
                        or not isinstance(dep["plan_id"], str) or not PLAN_ID_REGEX.fullmatch(dep["plan_id"])
                        or not isinstance(dep["task_id"], str) or not TASK_ID_REGEX.fullmatch(dep["task_id"])):
                    raise ValueError("Invalid dependency identity")
                pair = (dep["plan_id"], dep["task_id"])
                if pair in seen:
                    raise ValueError("Duplicate dependency")
                seen.add(pair)
            result["depends_on"] = deps
    if task and "criteria" in args:
        criteria = args["criteria"]
        if not isinstance(criteria, str) or len(criteria) > 12000:
            raise ValueError("Invalid plan acceptance criteria")
        result["acceptance_criteria"] = [line.strip() for line in criteria.splitlines() if line.strip()]
    if task:
        from tools.desktop_contracts import plan_execution_patch
        result.update(plan_execution_patch(args, result, current_task))
    if not result:
        raise ValueError("No plan fields supplied")
    return result


def checked_post(control: HubControl, route: str, payload: dict[str, Any],
                 timeout: float = 120.0, *, cancel_on_disconnect: bool = False) -> dict[str, Any]:
    client = control._client()
    try:
        recovery_inventory = route == "/api/recovery-journal" and payload.get("action") == "inventory"
        if not (control._reachable(client, confirm_timeout=False) if recovery_inventory else client._online(timeout=2.0)):
            raise RuntimeError("Hub is not reachable. Start Hub first.")
        post_options = {"cancel_on_disconnect": True} if cancel_on_disconnect else {}
        result = client.post(route, payload, timeout=timeout, **post_options)
        if result.get("outcome_unknown"):
            raise DesktopOutcomeUnknownError(str(result.get("error") or "Hub did not confirm the outcome"))
        # Preserve the reset rejection only when base config failed before any write.
        if (route == "/api/config/update" and payload.get("action") == "reset"
                and result.get("success") is False and result.get("status_code") == 400
                and result.get("error_code") == "config_update_rejected"
                and result.get("failure_stage") == "reload"
                and result.get("terminal") is True and result.get("retryable") is False
                and result.get("outcome_unknown", False) is False):
            return {**result, "action": "reset"}
        if result.get("success") is False:
            raise RuntimeError(str(result.get("error") or "Hub did not confirm the outcome"))
        return result
    finally:
        client.close()


def checked_desktop_post(control: HubControl, route: str, payload: dict[str, Any],
                         timeout: float = 120.0) -> dict[str, Any]:
    if route != "/api/repo/knowledge/manage":
        raise ValueError("Unsupported local desktop route")
    client = control._client()
    connection = None
    try:
        if not client._online(timeout=2.0):
            raise RuntimeError("Hub is not reachable. Start Hub first.")
        connection = http.client.HTTPConnection("127.0.0.1", client._http_port, timeout=timeout)
        headers = {
            "X-LocalAI-Client": "desktop",
            "X-LocalAI-Agent": client.agent,
            "X-LocalAI-Request-ID": "req_" + uuid.uuid4().hex[:12],
            "Content-Type": "application/json",
        }
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        try:
            connection.request("POST", route, body, headers)
            response = connection.getresponse()
            raw = response.read(1_000_001)
        except (OSError, http.client.HTTPException) as exc:
            raise DesktopOutcomeUnknownError("Knowledge operation response was not received") from exc
        if len(raw) > 1_000_000:
            raise DesktopOutcomeUnknownError("Knowledge response too large")
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise DesktopOutcomeUnknownError("Invalid knowledge response") from exc
        if not isinstance(result, dict) or type(result.get("success")) is not bool:
            raise DesktopOutcomeUnknownError("Knowledge operation was not confirmed")
        if result.get("outcome_unknown"):
            raise DesktopOutcomeUnknownError(str(result.get("error") or "Knowledge operation was not confirmed"))
        if result["success"] is False:
            raise RuntimeError(str(result.get("error") or "Knowledge operation was not confirmed"))
        if response.status != 200:
            raise DesktopOutcomeUnknownError("Knowledge receipt conflicts with its HTTP status")
        return result
    finally:
        if connection is not None:
            connection.close()
        client.close()


def scoped_read(control: HubControl, route: str, root: str) -> dict[str, Any]:
    client = control._client()
    try:
        if not client._online(timeout=2.0):
            raise RuntimeError("Hub is not reachable.")
        result = client.get(route + "?" + urlencode({"root": root}), timeout=15.0,
                            requires_heavy_work=False)
        if result.get("success") is False:
            raise RuntimeError(str(result.get("error") or "Hub request failed"))
        return result
    finally:
        client.close()


class BoundedArchiveBody:
    """Read exactly the announced bytes without retaining a whole ZIP in RAM."""

    def __init__(self, stream: Any, length: int, progress=None) -> None:
        self.stream = stream
        self.remaining = length
        self.length = length
        self.progress = progress

    def read(self, size: int = 65536) -> bytes:
        if self.remaining == 0:
            return b""
        chunk = self.stream.read(min(self.remaining, size if size > 0 else 65536, 65536))
        if not chunk:
            raise RuntimeError("Archive changed during upload; verify outcome before retrying.")
        self.remaining -= len(chunk)
        if self.progress is not None:
            self.progress("upload", self.length - self.remaining, self.length)
        return chunk


def transfer(control: HubControl, op: str, args: dict[str, Any], progress=None) -> dict[str, Any]:
    """Binary-only local API transport; no redirects, retry or arbitrary URLs."""
    if args.get("confirmed") is not True:
        raise ValueError("Explicit confirmation required")
    file = Path(text_field(args, "file", 4096)).expanduser()
    client = control._client()
    connection = None
    temp_path = None
    try:
        if not client._online(timeout=2.0):
            raise RuntimeError("Hub is not reachable.")
        connection = http.client.HTTPConnection("127.0.0.1", client._http_port, timeout=120)
        headers = {"X-LocalAI-Agent": client.agent, "X-LocalAI-Request-ID": "req_" + uuid.uuid4().hex[:12]}
        if op == "bundle_import":
            root = explicit_root(args.get("root"))
            cap = min(512 * 1024 * 1024, max(1024, int(client.config.get("bundles", {}).get("max_bundle_bytes", 128 * 1024 * 1024))))
            if not file.is_file():
                raise ValueError("Choose an existing ZIP within the configured size limit.")
            with file.open("rb") as stream:
                observed = os.fstat(stream.fileno())
                length = observed.st_size
                if not stat.S_ISREG(observed.st_mode) or not 22 <= length <= cap:
                    raise ValueError("Invalid or oversized ZIP.")
                if not zipfile.is_zipfile(stream):
                    raise ValueError("Invalid ZIP archive.")
                stream.seek(0)
                if progress is not None:
                    progress("upload", 0, length)
                body = BoundedArchiveBody(stream, length, progress)
                headers.update({"Content-Type": "application/zip", "Content-Length": str(length)})
                try:
                    connection.request("POST", "/api/bundle/import?" + urlencode({"target_root": root}), body, headers)
                    if body.remaining:
                        raise DesktopOutcomeUnknownError("Incomplete archive upload")
                    response = connection.getresponse()
                    raw = response.read(8_000_001)
                except DesktopOutcomeUnknownError:
                    raise
                except (OSError, http.client.HTTPException, RuntimeError) as exc:
                    # The Hub may already have imported the archive. A failed
                    # upload/receipt is not evidence that replay is safe.
                    raise DesktopOutcomeUnknownError("Import upload or response was interrupted") from exc
            if len(raw) > 8_000_000:
                raise DesktopOutcomeUnknownError("Import outcome unknown: response too large")
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeError, RecursionError) as exc:
                raise DesktopOutcomeUnknownError("Import outcome unknown: invalid response") from exc
            if not isinstance(result, dict) or type(result.get("success")) is not bool:
                raise DesktopOutcomeUnknownError("Import outcome unknown: Hub did not confirm the result")
            if result.get("outcome_unknown"):
                detail = str(result.get("error") or "Hub did not confirm the result")
                raise DesktopOutcomeUnknownError(f"Import outcome unknown: {detail}")
            if response.status != 200 and result["success"] is not False:
                raise DesktopOutcomeUnknownError(
                    f"Import outcome unknown: receipt conflicts with HTTP {response.status}"
                )
            # A failed import may have applied earlier phases; retain the explicit
            # recovery receipt and the identity of this single attempt.
            result["desktop_transfer"] = {
                "operation": op, "file": str(file.resolve()), "root": root,
                "bytes": length, "http_status": response.status,
            }
            return result
        if file.exists() or file.is_symlink():
            raise ValueError("Destination exists; select a new filename.")
        root = explicit_root(args.get("root")) if op == "bundle_export" else None
        route = "/api/bundle/export" if op == "bundle_export" else "/api/diagnostics/export"
        headers.update({"Content-Type": "application/json", "Accept": "application/zip"})
        connection.request("POST", route, json.dumps({"root": root} if root else {}).encode(), headers)
        response = connection.getresponse()
        content_type = response.getheader("Content-Type", "").split(";")[0].strip().lower()
        if response.status != 200 or content_type != "application/zip":
            if content_type == "application/json":
                raw = response.read(65_537)
                try:
                    result = json.loads(raw) if len(raw) <= 65_536 else None
                except (ValueError, UnicodeDecodeError):
                    result = None
                if isinstance(result, dict) and result.get("success") is False:
                    result["desktop_transfer"] = {
                        "operation": op, "file": str(file.resolve()),
                        "bytes": 0, "http_status": response.status,
                    }
                    if root is not None:
                        result["desktop_transfer"]["root"] = root
                    return result
            raise RuntimeError(f"Archive export rejected (HTTP {response.status}).")
        password = response.getheader("X-Local-AI-Export-Password")
        if op == "diagnostics_export" and not password:
            raise RuntimeError("Missing support archive password.")
        if op == "diagnostics_export":
            export_limits = client.config.get("diagnostics_export", {})
            cap = export_limits.get("max_archive_bytes", 8 * 1024 * 1024 * 1024)
            if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
                raise RuntimeError("Invalid configured diagnostics archive limit.")
        else:
            cap = 512 * 1024 * 1024
        length = int(response.getheader("Content-Length", "0"))
        if length <= 0 or length > cap:
            raise RuntimeError("Invalid or oversized archive length.")
        if progress is not None:
            progress("download", 0, length)
        # Stage beside destination so final publication stays on one filesystem.
        # O_EXCL keeps the private staging file unique and never follows a link.
        for _ in range(8):
            candidate = file.parent / f".local-ai-export-{uuid.uuid4().hex}.partial"
            try:
                descriptor = os.open(
                    candidate,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                    0o600,
                )
            except FileExistsError:
                continue
            temp_path = candidate
            break
        else:
            raise RuntimeError("Could not create an exclusive archive staging file.")
        with os.fdopen(descriptor, "wb") as stream:
            received = 0
            while chunk := response.read(65536):
                received += len(chunk)
                if received > length:
                    raise RuntimeError("Archive exceeded announced size.")
                stream.write(chunk)
                if progress is not None:
                    progress("download", received, length)
            if received != length:
                raise RuntimeError("Incomplete archive.")
        if temp_path.stat().st_size != length:
            raise RuntimeError("Incomplete archive.")
        # HTTP success and matching length alone cannot prove the payload is
        # an archive; reject malformed transfers without decompressing data.
        if not zipfile.is_zipfile(temp_path):
            raise RuntimeError("Server returned an invalid ZIP archive.")
        if os.name == "nt":
            # Windows os.rename is atomic and fails if destination already exists.
            os.rename(temp_path, file)
            temp_path = None
        else:
            # link(2) publishes atomically without replacing an existing path.
            os.link(temp_path, file)
            published_stage = temp_path
            temp_path = None
            try:
                published_stage.unlink(missing_ok=True)
            except OSError:
                pass
        result = {"success": True, "file": str(file.resolve()), "bytes": received}
        result["desktop_transfer"] = {
            "operation": op, "file": result["file"], "bytes": received,
            "http_status": response.status,
        }
        if root is not None:
            result["desktop_transfer"]["root"] = root
        if password:
            result["archive_password"] = password
        return result
    finally:
        # Never remove the requested destination; it may belong to another writer.
        # The random, exclusive sibling is the only path this call owns.
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
        if connection is not None:
            connection.close()
        client.close()


def change_transaction(control: HubControl, args: dict[str, Any]) -> dict[str, Any]:
    """Local-only named Git operations; never dispatch arbitrary CLI arguments."""
    from local_ai_hub.change_commit_execution import execute_staged_commit
    from local_ai_hub.change_commit_journal import CommitJournal
    from local_ai_hub.change_stage_execution import stage_selection
    from local_ai_hub.config import load_config
    from local_ai_hub.deterministic import DeterministicEngine
    from local_ai_hub.leases import ScopeLeaseStore
    from local_ai_hub.repository_scope import authorized_repository_root
    from local_ai_hub.state_paths import configured_state_dir

    action = args.get("action")
    if action not in {"stage-preview", "stage-apply", "commit-list", "commit-inspect", "commit-reconcile",
                      "annotate", "sequence-preview", "sequence-apply", "sequence-suggest",
                      "sequence-status", "sequence-verify-policy", "verification-policy"}:
        raise ValueError("Unsupported local Git operation")
    if action in {"stage-apply", "annotate", "sequence-apply", "sequence-verify-policy", "commit-reconcile"} and args.get("confirmed") is not True:
        raise ValueError("Explicit confirmation required")
    config = load_config(control.config, probe_hardware=False)
    root = authorized_repository_root(config, explicit_root(args.get("root")))
    state = configured_state_dir(config)
    if action == "commit-list":
        return CommitJournal(state).list_recent(root)
    if action == "commit-inspect":
        return CommitJournal(state).inspect(root, text_field(args, "operation_id", 32))
    if action == "commit-reconcile":
        return CommitJournal(state).reconcile_published(root, text_field(args, "operation_id", 32))
    if action == "verification-policy":
        from local_ai_hub.change_tree_verification import verification_manifest_template

        return verification_manifest_template(root)
    if action == "sequence-suggest":
        from local_ai_hub.change_commit_sequence import suggest_sequence

        expected = args.get("expected_revision")
        if expected is not None and (not isinstance(expected, str) or len(expected) != 64):
            raise ValueError("Invalid observation revision")
        return suggest_sequence(DeterministicEngine(config).split_changes(root, None), expected)
    if action == "annotate":
        from local_ai_hub.change_ledger import ChangeLedger

        revision = text_field(args, "expected_revision", 64)
        return ChangeLedger(state).annotate(
            DeterministicEngine(config).split_changes(root, None),
            expected_revision=revision, record=args.get("record"),
        )
    paths = args.get("paths")
    if not isinstance(paths, list) or not 1 <= len(paths) <= 64 or any(
        not isinstance(p, str) or not p or len(p) > 4096 or "\0" in p for p in paths
    ) or len(set(paths)) != len(paths):
        raise ValueError("Select distinct exact repository-relative paths")
    revision = text_field(args, "expected_revision", 64)
    tree = args.get("expected_tree", "")
    if not isinstance(tree, str) or len(tree) > 64:
        raise ValueError("Invalid tree identity")
    engine = DeterministicEngine(config)
    leases = ScopeLeaseStore(state)
    if action.startswith("stage-"):
        hunks = args.get("hunk_ids", [])
        if not isinstance(hunks, list) or len(hunks) > 64 or any(
            not isinstance(h, str) or len(h) != 64 for h in hunks
        ):
            raise ValueError("Invalid hunk selection")
        return stage_selection(config, engine, leases, root=root, paths=paths,
                               expected_revision=revision, expected_tree=tree,
                               apply=action == "stage-apply", hunk_ids=hunks or None)
    if action in {"sequence-preview", "sequence-apply", "sequence-status", "sequence-verify-policy"}:
        sequence = args.get("sequence")
        if not isinstance(sequence, list) or not 1 <= len(sequence) <= 16:
            raise ValueError("Supply 1–16 ordered commit groups")
        manifest = args.get("verification_manifest")
        digest = ""
        if action != "sequence-preview":
            if not isinstance(manifest, dict):
                raise ValueError("Desktop publication requires existing exact-tree verification receipts")
            digest = text_field(args, "preview_digest", 64)
        elif manifest is not None:
            raise ValueError("Preview does not accept verification commands")
        journal = CommitJournal(state)
        result = execute_staged_commit(
            config, engine, leases, root=root, paths=paths,
            expected_revision=revision, expected_tree=tree,
            approved=action == "sequence-apply", journal=journal,
            allow_mixed_staged=args.get("allow_mixed_staged") is True,
            sequence=sequence, preview_only=action != "sequence-apply",
            preview_digest=digest, verification_manifest=manifest,
        )
        if action in {"sequence-status", "sequence-verify-policy"} and result.get("success") is True and not result.get("cleanup_unconfirmed"):
            from local_ai_hub.change_tree_verification import commit_policy, sequence_receipt_status, verify_sequence

            if result.get("preview_digest") != digest:
                raise ValueError("Sequence differs from reviewed preview")
            if action == "sequence-status":
                return sequence_receipt_status(root, result, manifest, journal)
            # Desktop executes only explicit project policy commands, not an
            # arbitrary caller-supplied argv. CLI remains available for local
            # operator-defined checks on projects without this policy.
            if not commit_policy(root, manifest, require_manifest=True)["required"]:
                raise ValueError("Desktop verification requires configured git_commit project policy")
            return verify_sequence(root, result, manifest, journal)
        return result
    raise ValueError("Use previewed commit sequence publication")


def dispatch(control: HubControl, request: dict[str, Any], progress=None) -> Any:
    """Route each native operation once; preserve streaming transfer progress."""
    op = request.get("op")
    args = request.get("args", {})
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    if op == "change_transaction":
        return change_transaction(control, args)
    if op == "change_plan":
        root = explicit_root(args.get("root"))
        mode = args.get("mode", "summary")
        if mode == "quick":
            if set(args) != {"root", "mode"}:
                raise ValueError("Quick status requires an unscoped working tree")
            return _working_tree_files(control, root)
        if mode == "file_diff":
            from pathlib import PureWindowsPath

            from local_ai_hub.config import load_config
            from local_ai_hub.deterministic import DeterministicEngine
            from local_ai_hub.repository_scope import authorized_repository_root

            path = args.get("path")
            layer = args.get("layer")
            if layer not in ("staged", "unstaged"):
                raise ValueError("Invalid file diff layer")
            if (not isinstance(path, str) or not path or len(path) > 4096
                    or "\0" in path or "\\" in path or PureWindowsPath(path).drive
                    or any(part in ("", ".", "..") for part in path.split("/"))):
                raise ValueError("Select one exact repository-relative file")
            config = load_config(control.config, probe_hardware=False)
            root = authorized_repository_root(config, root)
            result = DeterministicEngine(config).git_diff(
                root, path=path, staged=layer == "staged", max_lines=240,
            )
            diff = result.get("diff")
            if not isinstance(diff, str):
                diff = ""
            return {
                "success": result.get("success") is True,
                "file_diff": True, "path": path, "layer": layer,
                "diff": diff[:18_000],
                "truncated": bool(result.get("truncated")) or len(diff) > 18_000,
                "error": str(result.get("error", ""))[:500],
            }
        offset = args.get("offset", 0)
        if mode not in {"summary", "details", "semantic", "pr", "release"}:
            raise ValueError("Invalid read-only change plan mode")
        if type(offset) is not int or not 0 <= offset <= 100000:
            raise ValueError("Invalid change plan offset")
        payload = {"root": root, "mode": mode, "offset": offset, "limit": 4}
        for name, maximum in (("base", 512), ("head", 512), ("path", 4096), ("expected_revision", 128),
                              ("continuation_token", 128)):
            value = args.get(name, "")
            if not isinstance(value, str) or len(value) > maximum or "\0" in value:
                raise ValueError(f"Invalid {name}")
            if value and name == "path":
                payload["changed_paths"] = [value]
            elif value and name != "head":
                payload[name] = value
        if payload.get("continuation_token") and (mode != "summary" or payload.get("changed_paths") or payload.get("base")):
            raise ValueError("continuation_token requires an unscoped summary request")
        if payload.get("base"):
            payload["head"] = args.get("head") or "HEAD"
        return checked_post(control, "/api/repo/split_changes", payload,
                            timeout=1800.0 if mode == "semantic" else 120.0, cancel_on_disconnect=True)
    if op == "execution_status":
        from local_ai_hub.verified_execution import MAX_PREVIEW

        root = explicit_root(args.get("root"))
        task_id = text_field(args, "id", 200)
        obligation_offset = args.get("obligation_offset", 0)
        obligation_limit = args.get("obligation_limit", MAX_PREVIEW)
        receipt_history_offset = args.get("receipt_history_offset")
        receipt_history_limit = args.get("receipt_history_limit")
        if (type(obligation_offset) is not int or not 0 <= obligation_offset <= (1 << 31) - 1
                or type(obligation_limit) is not int or not 1 <= obligation_limit <= MAX_PREVIEW):
            raise ValueError("obligation page bounds are invalid")
        if (type(receipt_history_offset) is not int or not 0 <= receipt_history_offset <= (1 << 31) - 1
                or type(receipt_history_limit) is not int or not 1 <= receipt_history_limit <= MAX_PREVIEW):
            raise ValueError("receipt history page bounds are invalid")
        result = checked_post(control, "/api/agent-state/verification", {
            "action": "completion", "root": root, "task_id": task_id,
            "obligation_offset": obligation_offset, "obligation_limit": obligation_limit,
        }, timeout=30.0)
        completion = result.get("completion")
        if (result.get("success") is not True or not isinstance(completion, dict)
                or not isinstance(completion.get("execution"), dict) or not completion["execution"]):
            raise RuntimeError("Task has no available verified execution status.")
        history = checked_post(control, "/api/agent-state/verification", {
            "action": "history", "root": root, "task_id": task_id,
            "offset": receipt_history_offset, "limit": receipt_history_limit,
        }, timeout=30.0)
        if history.get("success") is not True or not isinstance(history.get("receipts"), list):
            raise RuntimeError("Task receipt history is unavailable.")
        result["receipt_history"] = history
        return result
    if op == "execution_critic_review":
        root = explicit_root(args.get("root"))
        task_id = text_field(args, "id", 200)
        result = checked_post(control, "/api/agent-state/verification", {
            "action": "critic_review", "root": root, "task_id": task_id,
        }, timeout=30.0)
        if result.get("success") is not True or not isinstance(result.get("critic_review"), dict):
            raise RuntimeError(str(result.get("error") or "Independent critic review is unavailable"))
        status = checked_post(control, "/api/agent-state/verification", {
            "action": "completion", "root": root, "task_id": task_id,
        }, timeout=30.0)
        completion = status.get("completion")
        if status.get("success") is not True or not isinstance(completion, dict):
            raise RuntimeError(str(status.get("error") or "Updated execution status is unavailable"))
        history = checked_post(control, "/api/agent-state/verification", {
            "action": "history", "root": root, "task_id": task_id, "offset": 0, "limit": 12,
        }, timeout=30.0)
        if history.get("success") is not True or not isinstance(history.get("receipts"), list):
            raise RuntimeError(str(history.get("error") or "Task receipt history is unavailable"))
        status["receipt_history"] = history
        return status
    if op == "execution_plan":
        task_offset = args.get("task_offset", 0)
        task_limit = args.get("task_limit", 64)
        if (type(task_offset) is not int or not 0 <= task_offset <= (1 << 31) - 1
                or type(task_limit) is not int or not 1 <= task_limit <= 128):
            raise ValueError("Invalid plan task page bounds")
        return checked_post(control, "/api/coord/plan_validate", {
            "root": explicit_root(args.get("root")), "plan_id": text_field(args, "id", 200),
            "include": ["execution"], "task_offset": task_offset, "task_limit": task_limit,
        }, timeout=30.0)
    if op == "execution_graph_revise":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        root = explicit_root(args.get("root"))
        task_id = text_field(args, "id", 200)
        reason = text_field(args, "reason", 1000)
        expected_revision = args.get("expected_revision")
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("A current positive contract revision is required")
        patch_text = text_field(args, "patch", 12000)
        try:
            patch = json.loads(patch_text)
        except ValueError as exc:
            raise ValueError("Graph amendment must be valid JSON") from exc
        if type(patch) is not dict:
            raise ValueError("Graph amendment must be a JSON object")
        return checked_post(control, "/api/agent-state/tasks/checkpoint", {
            "root": root, "task_id": task_id, "action": "checkpoint",
            "checkpoint": {
                "phase": "graph_revision", "next_action": "reload_contract",
                "affected_paths": [], "evidence_ids": [], "blockers": [],
                "state_data": {"execution_graph_revision": {
                    "expected_revision": expected_revision, "reason": reason, "patch": patch,
                }},
            },
        })
    if op == "execution_plan_steer":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        root = explicit_root(args.get("root"))
        criteria_text = args.get("acceptance_criteria")
        if not isinstance(criteria_text, str) or len(criteria_text) > 12000:
            raise ValueError("Invalid acceptance criteria")
        criteria = [line.strip() for line in criteria_text.splitlines() if line.strip()]
        if not criteria:
            raise ValueError("At least one acceptance criterion is required")
        expected_revision = text_field(args, "expected_revision", 64)
        expected_spec_revision = text_field(args, "expected_spec_revision", 64)
        if (len(expected_revision) != 64 or len(expected_spec_revision) != 64
                or any(char not in "0123456789abcdef" for char in expected_revision + expected_spec_revision)):
            raise ValueError("Current plan and specification SHA-256 revisions are required")
        spec_content = args.get("spec_content")
        if not isinstance(spec_content, str) or not spec_content.strip() or len(spec_content) > 20000:
            raise ValueError("Invalid updated specification content")
        spec_path = text_field(args, "spec_rel_path", 512)
        if spec_path.startswith(("/", "\\")) or ":" in spec_path or ".." in Path(spec_path).parts:
            raise ValueError("Specification path must be repository-relative")
        payload = {
            "root": root,
            "task_id": text_field(args, "id", 200),
            "steering_id": text_field(args, "steering_id", 100),
            "spec_rel_path": spec_path,
            "spec_content": spec_content,
            "acceptance_criteria": criteria,
            "expected_revision": expected_revision,
            "expected_spec_revision": expected_spec_revision,
            "summary": text_field(args, "summary", 1000),
        }
        patch_text = args.get("execution_patch", "")
        if not isinstance(patch_text, str) or len(patch_text) > 12000:
            raise ValueError("Invalid execution patch")
        if patch_text.strip():
            try:
                execution_patch = json.loads(patch_text)
            except ValueError as exc:
                raise ValueError("Execution patch must be valid JSON") from exc
            if not isinstance(execution_patch, dict):
                raise ValueError("Execution patch must be a JSON object")
            payload["execution_patch"] = execution_patch
        return checked_post(control, "/api/coord/plan_reconcile_steering", payload)
    if op == "execution_problem_report":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        root = explicit_root(args.get("root"))
        task_id = text_field(args, "id", 200)
        report = {
            "id": text_field(args, "problem_id", 80),
            "title": text_field(args, "title", 240),
            "criterion": text_field(args, "criterion", 512),
            "blocking": True,
            "evidence_ids": [],
        }
        if type(args.get("share_repository")) is not bool:
            raise ValueError("Explicit repository-sharing choice is required")
        if args["share_repository"]:
            report["share_repository"] = True
        return checked_post(control, "/api/agent-state/tasks/checkpoint", {
            "root": root, "task_id": task_id, "action": "checkpoint",
            "checkpoint": {
                "phase": "problem_report", "next_action": "investigate_reported_problem",
                "affected_paths": [], "evidence_ids": [], "blockers": [],
                "state_data": {"execution_problem_report": report},
            },
        })
    if op == "execution_problem_disposition":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        action = text_field(args, "decision", 16)
        if action not in {"defer", "reject", "resume", "publish"}:
            raise ValueError("Unsupported problem disposition")
        disposition = {
            "id": text_field(args, "problem_id", 80),
            "decision_id": text_field(args, "decision_id", 80),
            "action": action,
            "reason": text_field(args, "reason", 1000),
            "reviewer_id": text_field(args, "reviewer_id", 128),
            "signature": text_field(args, "signature", 256),
        }
        return checked_post(control, "/api/agent-state/tasks/checkpoint", {
            "root": explicit_root(args.get("root")),
            "task_id": text_field(args, "id", 200), "action": "checkpoint",
            "checkpoint": {
                "phase": "problem_disposition", "next_action": "reload_execution_status",
                "affected_paths": [], "evidence_ids": [], "blockers": [],
                "state_data": {"execution_problem_disposition": disposition},
            },
        })
    if op == "execution_knowledge_publication":
        action = text_field(args, "action", 16)
        if action not in {"preview", "apply"}:
            raise ValueError("Unsupported execution knowledge action")
        if action == "apply" and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        root = explicit_root(args.get("root"))
        expected_revision = args.get("expected_revision", "")
        if not isinstance(expected_revision, str) or len(expected_revision) > 64:
            raise ValueError("Invalid knowledge file revision")
        payload = {
            "action": "preview_execution_problem" if action == "preview" else "save_execution_problem",
            "root": root,
            "task_id": text_field(args, "id", 200),
            "problem_id": text_field(args, "problem_id", 80),
            "expected_revision": expected_revision,
        }
        if action == "apply":
            payload.update({
                "preview_digest": text_field(args, "preview_digest", 64),
                "operation_id": text_field(args, "operation_id", 100),
                "apply": True,
            })
        return checked_post(control, "/api/repo/knowledge/manage", payload)
    if op == "telemetry_report":
        return control.telemetry_report(args.get("days"))
    from tools.desktop_dispatch import dispatch as run_operation

    return run_operation(sys.modules[__name__], control, request, progress=progress)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge", action="store_true", required=True)
    parser.add_argument("--config", default=os.environ.get("LOCAL_AI_CONFIG"))
    args = parser.parse_args()
    # One request per child: no resident Python GUI/runtime while desktop is idle.
    # Never read arbitrary files or execute user-supplied commands.
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError("Request exceeds 64 KiB")
        request = json.loads(raw)
        if not isinstance(request, dict):
            raise ValueError("Request must be an object")
        config = str(Path(args.config).expanduser().resolve()) if args.config else None
        last_reported = [0]

        def report_progress(direction: str, completed: int, total: int) -> None:
            if completed not in (0, total) and completed - last_reported[0] < 1024 * 1024:
                return
            last_reported[0] = completed
            progress_line = json.dumps({
                "direction": direction, "completed": completed, "total": total,
            }, separators=(",", ":"))
            sys.stderr.write("LOCAL_AI_PROGRESS " + progress_line + "\n")
            sys.stderr.flush()

        result = dispatch(HubControl(config), request, progress=report_progress)
        envelope = {"ok": True, "result": result}
    except DesktopOutcomeUnknownError as exc:
        envelope = _unknown_outcome_receipt(str(exc)[:4000])
    except Exception as exc:
        envelope = {"ok": False, "error": str(exc)[:4000]}
    try:
        output = json.dumps(envelope, ensure_ascii=True, allow_nan=False)
        if len(output) > 8_000_000:
            output = json.dumps(_unknown_outcome_receipt("Response exceeds desktop limit; narrow scope"))
    except (ValueError, TypeError, RecursionError):
        output = json.dumps(_unknown_outcome_receipt("Invalid Hub response"))
    sys.stdout.write(output + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
