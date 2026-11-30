"""Local, allowlisted JSON bridge for the Rust desktop. No GUI or listening socket."""
from __future__ import annotations

import argparse
from io import BytesIO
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

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.client import HubClient
from local_ai_hub.process_utils import hidden_run_kwargs

LIFECYCLE = frozenset({"start", "stop", "restart"})
MODES = ("active", "gaming", "maintenance", "preprocessing")
MAX_VISION_IMAGE_BYTES = 8 * 1024 * 1024
MAX_VISION_IMAGE_DIMENSION = 8192
MAX_VISION_IMAGE_PIXELS = 16_000_000
VIEWS = {
<<<<<<< HEAD
    "Overview": "/api/live/status?light=1&scope=1h",
    "Requests": "/api/live/status?light=1&scope=1h",
    "Active requests": "/api/live/status?light=1&scope=1h",
    "Scheduler queue": "/api/live/status?light=1&scope=1h",
    "Scheduler running": "/api/live/status?light=1&scope=1h",
    "Recovery journal": "/api/live/status?light=1&scope=1h",
    "Async jobs": "/api/live/status?light=1&scope=1h",
    "Work orders": "/api/live/status?light=1&scope=1h",
    "Laya": "/api/live/status?light=1&scope=1h",
    "Commands": "/api/live/status?light=1&scope=1h",
    "Process sessions": "/api/metrics?scope=process",
    "Recent errors": "/api/live/status?light=1&scope=1h",
    "Models & search": "/api/live/status?light=1&scope=1h",
    "Model statistics": "/api/live/status?light=1&scope=1h",
    "Execution profiles": "/api/live/status?light=1&scope=1h",
    "Cache layers": "/api/live/status?light=1&scope=1h",
    "Agent statistics": "/api/live/status?light=1&scope=1h",
    "Execution routes": "/api/live/status?light=1&scope=1h",
    "Laya capture": "/api/live/status?light=1&scope=1h",
    "Runtime health": "/api/live/status?light=1&scope=1h",
=======
    "Overview": "/api/live/status?light=1&scope=process",
    "Requests": "/api/live/status?light=1&scope=process",
    "Active requests": "/api/live/status?light=1&scope=process",
    "Async jobs": "/api/live/status?light=1&scope=process",
    "Work orders": "/api/live/status?light=1&scope=process",
    "Laya": "/api/live/status?light=1&scope=process",
    "Commands": "/api/live/status?scope=process",
    "Models & search": "/api/live/status?light=1&scope=process",
    "Runtime health": "/api/live/status?light=1&scope=process",
>>>>>>> origin/feat/verified-execution-engine
    "Settings": "/api/config",
    "Trace index": "/api/debug-traces?limit=100",
    "Projects": "/api/live/status",
    "Tasks": "/api/agent-state/tasks?limit=100&include_stale=true",
    "Memory": "/api/agent-state/memory",
    "Activity": "/api/live",
    "Service health": "/api/logs/tail?lines=250",
    "Settings — activity mode": "/api/mode",
    "Search workspaces": "/api/rag/workspaces",
    "File leases": "/api/leases",
    "Hardware": "/api/hardware/system",
    "Model inventory": "/api/models",
    "Model configuration": "/api/config",
    "Ollama management": "/api/models/manage",
    "Endpoint analytics": "/api/telemetry/endpoint-stats",
    "Benchmark": "/api/benchmark/summary",
    "Telemetry report": "/api/telemetry/report",
    "Capabilities": "/api/capabilities",
    "Resident inventory": "/api/status?scope=process",
    "GPU": "/api/hardware/gpu",
    "Audit": "/api/audit/tail",
}

_RAG_WORKSPACE_PAGE_MAX_LIMIT = 100
_RAG_WORKSPACE_PAGE_MAX_OFFSET = 2_147_483_647
SCOPED = frozenset({"Tasks", "Memory", "Incidents", "File leases"})
MAINTENANCE = {
    "Optimize databases": ("/api/maintenance/optimize_db", {}),
    "Purge expired cache (7 days)": ("/api/maintenance/purge_cache", {"days": 7}),
    "Cleanup stale agent state": ("/api/agent-state/cleanup", {}),
    "Purge detailed traces": ("/api/debug-traces/purge", {"confirm": True}),
    "Reset all statistics": ("/api/telemetry/endpoint-stats/reset", {"root": "", "purge_telemetry": True}),
}


class HubControl:
    """Explicit, bounded operations only. Reads must never start the service."""

    def __init__(self, config: str | None = None) -> None:
        self.config = config or (str(ROOT / "config.toml") if (ROOT / "config.toml").is_file() else None)

    def _client(self) -> HubClient:
        return HubClient(config_path=self.config, auto_start=False)

    def online(self) -> bool:
        client = self._client()
        try:
            return client._online(timeout=2.0)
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
            if result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Hub did not confirm completion"))
            return result
        finally:
            client.close()

<<<<<<< HEAD
    def read(
        self,
        view: str,
        root: str = "",
        period: str = "process",
        *,
        after: int = 0,
        limit: int | None = None,
        offset: int | None = None,
    ) -> dict[str, Any]:
        path = VIEWS[view]
        if limit is not None or offset is not None:
            if view != "Search workspaces":
                raise ValueError("Paging is only supported for Search workspaces")
            if (
                type(limit) is not int
                or not 1 <= limit <= _RAG_WORKSPACE_PAGE_MAX_LIMIT
                or type(offset) is not int
                or not 0 <= offset <= _RAG_WORKSPACE_PAGE_MAX_OFFSET
            ):
                raise ValueError("Invalid Search workspaces page")
            path += "?" + urlencode({"limit": limit, "offset": offset})
        if period not in {"process", "window"}:
            raise ValueError("Invalid metrics period")
        if view == "Activity":
            if type(after) is not int or after < 0:
                raise ValueError("Activity cursor must be a non-negative integer")
            path = "/api/live?" + urlencode({"after": after, "limit": 50})
        elif view == "Projects":
            # The preprocessing GET route requires one repository. Projects is
            # the global operator inventory, including before a root is chosen.
            # Let the server choose its permitted detail level instead of
            # forcing diagnostics or discarding available indexing details.
            path = "/api/live/status?" + urlencode({"scope": period})
        elif path.startswith("/api/live/status?"):
            path = "/api/live/status?" + urlencode({"light": 1, "scope": period})
        elif view == "Process sessions":
            path = "/api/metrics?" + urlencode({"scope": period})
=======
    def read(self, view: str, root: str = "", *, offset: int = 0) -> dict[str, Any]:
        path = VIEWS[view]
        if view == "Trace index":
            if type(offset) is not int or not 0 <= offset < (1 << 63):
                raise ValueError("Trace index offset is invalid")
            path += "&offset=" + str(offset)
        elif offset != 0:
            raise ValueError("Page offset is supported only by Trace index")
>>>>>>> origin/feat/verified-execution-engine
        if view in SCOPED or (view == "Endpoint analytics" and root.strip()):
            if not root.strip():
                raise ValueError("Select an explicit repository root first.")
            root_path = Path(root).expanduser().resolve(strict=True)
            if not root_path.is_dir():
                raise ValueError("Repository root must be a directory.")
            path += ("&" if "?" in path else "?") + urlencode({"root": str(root_path)})
        client = self._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable. Use Start Hub if it is stopped.")
            data = client.get(path, timeout=15.0, requires_heavy_work=False)
            if view == "Projects" and not data.get("outcome_unknown"):
                inventory = data.get("preprocessing")
                dependencies = data.get("dependency_status")
                dependency = dependencies.get("preprocessing.status") if isinstance(dependencies, dict) else None
                if isinstance(dependency, dict) and dependency.get("degraded") is True:
                    raise RuntimeError("Project inventory is temporarily unavailable. Try refreshing again.")
                if (
                    not isinstance(inventory, dict)
                    or inventory.get("success") is not True
                    or not isinstance(inventory.get("projects"), list)
                ):
                    error = inventory.get("error") if isinstance(inventory, dict) else None
                    raise RuntimeError(str(error or data.get("error") or "Project inventory unavailable"))
                # Other live-status dependencies may be degraded independently.
                # Only this section's observed success establishes its inventory.
                data = inventory
            if data.get("success") is False or data.get("outcome_unknown"):
                raise RuntimeError(str(data.get("error") or "Hub request failed"))
            if view == "Activity":
                status_path = "/api/live/status?" + urlencode({"light": 1, "scope": period})
                try:
                    watch_status = client.get(status_path, timeout=15.0, requires_heavy_work=False)
                    if watch_status.get("success") is False or watch_status.get("outcome_unknown"):
                        watch_status = {"success": False, "error": "Live status unavailable"}
                except Exception:
                    watch_status = {"success": False, "error": "Live status unavailable"}
                data["watch_status"] = watch_status
            if view == "GPU":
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
            if not client._online(timeout=2.0):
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
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            data = client.get("/api/live?" + urlencode(params), timeout=15.0, requires_heavy_work=False)
            if data.get("success") is False or data.get("outcome_unknown"):
                raise RuntimeError(str(data.get("error") or "Activity history is unavailable"))
            return data
        finally:
            client.close()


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
    """Decode a bounded PNG/JPEG fully before issuing a vision request."""
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG")) as image:
            image_format = image.format
            width, height = image.size
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise ValueError("Choose a valid PNG or JPEG image") from exc

    mime = {"PNG": "image/png", "JPEG": "image/jpeg"}.get(image_format or "")
    if mime is None:
        raise ValueError("Unsupported image format; choose PNG or JPEG")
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
        raise ValueError("Choose a valid PNG or JPEG image") from exc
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


def plan_text_patch(args: dict[str, Any], *, task: bool, create: bool = False) -> dict[str, Any]:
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
    if not result:
        raise ValueError("No plan fields supplied")
    return result


def checked_post(control: HubControl, route: str, payload: dict[str, Any],
                 timeout: float = 120.0, *, cancel_on_disconnect: bool = False) -> dict[str, Any]:
    client = control._client()
    try:
        if not client._online(timeout=2.0):
            raise RuntimeError("Hub is not reachable. Start Hub first.")
        post_options = {"cancel_on_disconnect": True} if cancel_on_disconnect else {}
        result = client.post(route, payload, timeout=timeout, **post_options)
        if result.get("success") is False or result.get("outcome_unknown"):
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
        connection.request("POST", route, json.dumps(payload, allow_nan=False).encode("utf-8"), headers)
        response = connection.getresponse()
        raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise RuntimeError("Knowledge response too large")
        result = json.loads(raw)
        if response.status != 200 or not isinstance(result, dict) or result.get("success") is not True:
            message = result.get("error") if isinstance(result, dict) else None
            raise RuntimeError(str(message or "Knowledge operation was not confirmed"))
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
    created = False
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
                connection.request("POST", "/api/bundle/import?" + urlencode({"target_root": root}), body, headers)
                if body.remaining:
                    raise RuntimeError("Incomplete archive upload; verify outcome before retrying.")
                response = connection.getresponse()
            raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise RuntimeError("Import response too large; verify outcome before retrying.")
            result = json.loads(raw)
            if response.status != 200 or result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Import not confirmed"))
            return result
        if file.exists() or file.is_symlink():
            raise ValueError("Destination exists; select a new filename.")
        root = explicit_root(args.get("root")) if op == "bundle_export" else None
        route = "/api/bundle/export" if op == "bundle_export" else "/api/diagnostics/export"
        headers.update({"Content-Type": "application/json", "Accept": "application/zip"})
        connection.request("POST", route, json.dumps({"root": root} if root else {}).encode(), headers)
        response = connection.getresponse()
        if response.status != 200 or response.getheader("Content-Type", "").split(";")[0] != "application/zip":
            raise RuntimeError(f"Archive export rejected (HTTP {response.status}).")
        password = response.getheader("X-Local-AI-Export-Password")
        if op == "diagnostics_export" and not password:
            raise RuntimeError("Missing support archive password.")
        cap = 512 * 1024 * 1024
        length = int(response.getheader("Content-Length", "0"))
        if length <= 0 or length > cap:
            raise RuntimeError("Invalid or oversized archive length.")
        if progress is not None:
            progress("download", 0, length)
        # Exclusive creation preserves no-overwrite semantics and requests owner-only permissions on POSIX.
        with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as stream:
            created = True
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
        # HTTP success and matching length alone cannot prove the payload is
        # an archive; reject malformed transfers without decompressing data.
        if not zipfile.is_zipfile(file):
            raise RuntimeError("Server returned an invalid ZIP archive.")
        result = {"success": True, "file": str(file.resolve()), "bytes": received}
        if password:
            result["archive_password"] = password
        return result
    except Exception:
        if created:
            file.unlink(missing_ok=True)
        raise
    finally:
        if connection is not None:
            connection.close()
        client.close()


<<<<<<< HEAD
def dispatch(control: HubControl, request: dict[str, Any], progress=None) -> Any:
    from tools.desktop_dispatch import dispatch as run_operation

    return run_operation(sys.modules[__name__], control, request, progress)

=======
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


def dispatch(control: HubControl, request: dict[str, Any]) -> Any:
    """No caller-supplied route, executable, shell, or arbitrary action payload."""
    op = request.get("op")
    args = request.get("args", {})
    if not isinstance(args, dict):
        raise ValueError("args must be an object")
    if op in {"bundle_import", "bundle_export", "diagnostics_export"}:
        return transfer(control, op, args)
<<<<<<< HEAD
    if op == "change_transaction":
        return change_transaction(control, args)
    if op == "change_plan":
        root = explicit_root(args.get("root"))
        mode = args.get("mode", "summary")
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
=======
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
            "action": "history", "task_id": task_id,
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
            "action": "history", "task_id": task_id, "offset": 0, "limit": 12,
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
>>>>>>> origin/feat/verified-execution-engine
    if op == "task_page":
        root = explicit_root(args.get("root"))
        offset = args.get("offset", 0)
        if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
            raise ValueError("Invalid task offset")
        query = args.get("query", "")
        if not isinstance(query, str) or len(query) > 4096:
            raise ValueError("Invalid task query")
        client = control._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            result = client.get("/api/agent-state/tasks?" + urlencode({
                "root": root, "limit": 100, "offset": offset, "include_stale": "true", "query": query
            }), timeout=15.0, requires_heavy_work=False)
            if result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Task page unavailable"))
            return result
        finally:
            client.close()
    if op == "event_page" or op == "event_stream":
        root = explicit_root(args.get("root"))
        stream = text_field(args, "stream", 200)
        cursor = args.get("after", 0)
        if type(cursor) is not int or not 0 <= cursor <= (1 << 63) - 1:
            raise ValueError("Invalid event cursor")
        client = control._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            if op == "event_page":
                result = client.get("/api/agent-state/events?" + urlencode({
                    "root": root, "stream_id": stream, "after_seq": cursor, "limit": 100,
                }), timeout=15.0, requires_heavy_work=False)
                if result.get("success") is not True:
                    raise RuntimeError(str(result.get("error") or "Event history unavailable"))
                return result
            events: list[dict[str, Any]] = []
            controls: list[dict[str, Any]] = []
            next_seq = cursor
            size = 0
            with closing(client.stream_events(stream_id=stream, after_seq=cursor,
                                              timeout=5.0, root=root)) as stream_events:
                for kind, event in stream_events:
                    if kind in {"error", "replay_error"}:
                        raise RuntimeError(str(event.get("error") or "Event stream disconnected; retry from prior cursor"))
                    if kind in {"stream_timeout", "replay_page", "replay_limit", "replay_cursor_reset",
                                "cursor_reset", "retention_gap", "stream.gap"}:
                        # Keep compact control metadata; replay_page includes the replayed events again.
                        controls.append({"kind": kind, **{k: event[k] for k in (
                            "next_seq", "last_seq", "first_retained_seq", "gap_ranges",
                            "cursor_reset", "requested_after_seq", "has_more") if k in event}})
                        checkpoint = event.get("next_seq", event.get("last_seq"))
                        if type(checkpoint) is int and checkpoint >= 0:
                            if kind in {"replay_cursor_reset", "cursor_reset"}:
                                next_seq = checkpoint
                                events.clear()
                                size = 0
                            elif kind != "replay_limit":
                                next_seq = max(next_seq, checkpoint)
                        continue
                    seq = event.get("seq")
                    if type(seq) is not int or seq <= next_seq:
                        continue
                    size += len(json.dumps(event, ensure_ascii=True))
                    if size > 4_000_000:
                        if not events:
                            raise RuntimeError("Single event exceeds desktop response limit")
                        break
                    events.append(event)
                    next_seq = seq
                    if len(events) >= 100:
                        break
            return {"success": True, "events": events, "controls": controls, "next_seq": next_seq}
        finally:
            client.close()
    if op == "activity_page":
        after = args.get("after", 0)
        before = args.get("before")
        if type(after) is not int or not 0 <= after < (1 << 63):
            raise ValueError("Invalid activity cursor")
        if before is not None and (type(before) is not int or not 1 <= before < (1 << 63) or after != 0):
            raise ValueError("Invalid activity cursor")
        return control.activity_page(after=after, before=before)
    if op in {"update_status", "update_check", "update_install"}:
        # Native-only fixed local route, with a server-side loopback/non-browser guard.
        if op != "update_status" and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        body = None
        if op == "update_check":
            body = {"action": "check"}
        if op == "update_install":
            body = {"action": "install", "version": text_field(args, "version", 50),
                    "revision": text_field(args, "revision", 40), "confirm_restart": True}
        client = control._client()
        connection = None
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            connection = http.client.HTTPConnection("127.0.0.1", client._http_port, timeout=30)
            headers = {"Content-Type": "application/json",
                       "X-LocalAI-Agent": client.agent, "X-LocalAI-Request-ID": "req_" + uuid.uuid4().hex[:12]}
            connection.request("GET" if body is None else "POST", "/api/managed-updates",
                               None if body is None else json.dumps(body).encode(), headers)
            response = connection.getresponse()
            raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise RuntimeError("Update response too large")
            result = json.loads(raw)
            if response.status not in {200, 202} or result.get("success") is not True:
                raise RuntimeError(str(result.get("error") or "Update operation not confirmed"))
            return result
        finally:
            if connection is not None:
                connection.close()
            client.close()
    if op == "vision_review":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        prompt = text_field(args, "prompt", 12000)
        file = Path(text_field(args, "file", 4096)).expanduser()
        if not file.is_file() or file.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Choose an existing PNG or JPEG of at most 8 MiB")
        with file.open("rb") as source:
            raw = source.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Image exceeds 8 MiB")
        mime = "image/png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else (
            "image/jpeg" if raw.startswith(b"\xff\xd8\xff") else "")
        if not mime:
            raise ValueError("Unsupported image format; choose PNG or JPEG")
        image = "data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii")
        return checked_post(control, "/api/task/vision", {"prompt": prompt, "source": "upload",
                            "image": image}, timeout=360.0)
    if op in {"async_job", "work_order"}:
        action = text_field(args, "action", 20)
        if action not in ({"status", "result", "cancel"} if op == "async_job" else {"status", "get", "cancel", "continue"}):
            raise ValueError("Unsupported work action")
        if action in {"cancel", "continue"} and args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        payload = {"action": action, "job_id" if op == "async_job" else "work_id": text_field(args, "id", 200)}
        if action == "continue":
            payload["answer"] = text_field(args, "answer", 12000)
        return checked_post(control, "/api/async-jobs" if op == "async_job" else "/api/work-orders", payload)
    if op == "setting":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        key = text_field(args, "key", 100)
        value = args.get("value")
<<<<<<< HEAD
        from local_ai_hub.operator_settings import operator_settings_patch
        operator_settings_patch({key: value})
=======
        from local_ai_hub.settings_contracts import settings_patch
        settings_patch({key: value})
>>>>>>> origin/feat/verified-execution-engine
        return checked_post(control, "/api/config/update", {"action": "update", "settings": {key: value}})
    if op == "trace_detail":
        trace_id = text_field(args, "id", 200)
        if not all(c.isalnum() or c in "_-" for c in trace_id):
            raise ValueError("Invalid trace identifier")
        client = control._client()
        try:
            if not client._online(timeout=2.0):
                raise RuntimeError("Hub is not reachable.")
            cursor = args.get("after", 0)
            if type(cursor) is not int or cursor < 0:
                raise ValueError("Invalid trace cursor")
            result = client.get("/api/debug-traces/" + quote(trace_id, safe="") + "?" +
                                urlencode({"since_seq": cursor, "limit": 100, "max_bytes": 4_000_000}))
            if result.get("success") is False:
                raise RuntimeError(str(result.get("error") or "Trace unavailable"))
            return result
        finally:
            client.close()
    if op in {"plan_update", "plan_task_create", "plan_task_edit", "plan_task_move", "plan_task_delete", "lease_release",
              "semaphore_acquire", "semaphore_release", "worktree_prune", "worktree_release", "session_briefing"}:
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        if op == "lease_release":
            return checked_post(control, "/api/leases/release", {"lease_id": text_field(args, "id", 200)})
        if op == "session_briefing":
            return checked_post(control, "/api/coord/session_briefing", {"agent_id": text_field(args, "id", 200)})
        if op.startswith("semaphore_"):
            payload = {"name": text_field(args, "name", 200)}
            if op == "semaphore_release":
                payload["lease_id"] = text_field(args, "id", 200)
            else:
                capacity = args.get("capacity", 1)
                if type(capacity) is not int or not 1 <= capacity <= 100:
                    raise ValueError("Capacity must be 1–100")
                payload.update({"owner": text_field(args, "id", 200), "capacity": capacity, "ttl_seconds": 300})
            return checked_post(control, "/api/coord/" + op, payload)
        root = explicit_root(args.get("root"))
        if op.startswith("worktree_"):
            payload = {"root": root}
            if op == "worktree_release":
                payload["worktree_path"] = explicit_root(args.get("id"))
            return checked_post(control, "/api/coord/" + op, payload)
        payload = {"root": root, "plan_id": text_field(args, "id", 85),
                   "expected_revision": text_field(args, "revision", 200),
                   "owner": "desktop", "idempotency_key": "desktop-" + uuid.uuid4().hex}
        if op == "plan_update":
            payload.update({"title": text_field(args, "title", 160), "description": str(args.get("description", ""))[:12000]})
        else:
            payload["task_id"] = text_field(args, "task_id", 200)
            if op in {"plan_task_create", "plan_task_edit"}:
                data = {"title": text_field(args, "title", 240),
                        "description": str(args.get("description", ""))[:12000]}
                for key in ("next_action", "accountable_role", "blocker"):
                    if key in args:
                        data[key] = str(args[key])[:2000] or None
                if "criteria" in args:
                    data["acceptance_criteria"] = [line.strip() for line in str(args["criteria"])[:12000].splitlines() if line.strip()]
                if op == "plan_task_create":
                    data.update({"kind": "code", "work_status": "planned", "depends_on": [], "clarifications": []})
                    op = "plan_task_edit"
                payload["task_data"] = data
            if op == "plan_task_move":
                status = text_field(args, "status", 30)
                if status not in {"planned", "ready", "in_progress", "blocked"}:
                    raise ValueError("Only ordinary work states may be changed here; completion requires evidence")
                payload["task_data"] = {"work_status": status}
                op = "plan_task_edit"
        return checked_post(control, "/api/coord/" + op, payload)
    if op == "probe":
        return {"online": control.online()}
    if op == "read":
        return control.read(text_field(args, "view", 100), args.get("root", ""), offset=args.get("offset", 0))
    if op == "lifecycle":
        return control.lifecycle(text_field(args, "action", 20))
    if op == "mode":
        return control.mode(text_field(args, "mode", 20))
    if op == "maintenance":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        return control.maintenance(text_field(args, "action", 100))
    if op in {"plans", "plan_board", "worktrees", "project_config"}:
        root = explicit_root(args.get("root"))
        if op == "plans":
            return checked_post(control, "/api/coord/plan_list", {"root": root})
        if op == "plan_board":
            return checked_post(control, "/api/coord/plan_board_view",
                                {"root": root, "plan_id": text_field(args, "id", 100)})
        return scoped_read(control, "/api/coord/worktrees" if op == "worktrees"
                           else "/api/project/config", root)
    if op == "semaphores":
        return checked_post(control, "/api/coord/semaphore_status", {})
    if op == "project":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        action = text_field(args, "action", 30)
        if action not in {"register", "refresh", "unregister", "pause", "resume"}:
            raise ValueError("Unsupported project action")
        return checked_post(control, "/api/preprocess",
                            {"root": explicit_root(args.get("root")), "action": action,
                             **({"purge_data": False} if action == "unregister" else {})})
    if op == "task":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        action = text_field(args, "action", 20)
        if action not in {"get", "complete", "fail"}:
            raise ValueError("Unsupported task action")
        payload = {"root": explicit_root(args.get("root")), "action": action,
                   "task_id": text_field(args, "id", 200)}
        if action != "get":
            payload["reason"] = text_field(args, "reason")
        return checked_post(control, "/api/agent-state/tasks", payload)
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
    if op in {"task_create", "memory_record", "memory_delete", "plan_create",
              "global_preprocess", "feature"}:
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        if op == "global_preprocess":
            action = text_field(args, "action", 30)
            if action not in {"pause", "resume", "cleanup_deleted"}:
                raise ValueError("Unsupported preprocessing action")
            return checked_post(control, "/api/preprocess", {"action": action})
        if op == "feature":
            feature = text_field(args, "feature", 100)
            if feature not in {"status", "repo", "tasks", "rag", "commands", "coord",
                               "artifacts", "subagents", "agent_os"} or type(args.get("enabled")) is not bool:
                raise ValueError("Unsupported feature or invalid boolean")
            return checked_post(control, "/api/config/update",
                                {"action": "update", "settings": {f"features.{feature}": args["enabled"]}})
        root = explicit_root(args.get("root"))
        if op == "task_create":
            criteria = args.get("criteria", "")
            scope, risk = args.get("scope", "task"), args.get("risk", "normal")
            if not isinstance(criteria, str) or len(criteria) > 12000:
                raise ValueError("Invalid acceptance criteria")
            if scope not in {"task", "session", "repository", "system"} or risk not in {"low", "normal", "high"}:
                raise ValueError("Invalid task scope or risk")
            session_id = text_field(args, "session_id", 200) if scope == "session" else ""
            if scope != "session" and args.get("session_id", "") != "":
                raise ValueError("Session ID is only valid for session-scoped tasks")
            from local_ai_hub.verified_execution import EVIDENCE_TYPES
            units = {}
            for line in (line.strip() for line in criteria.splitlines() if line.strip()):
                evidence_type, separator, criterion = line.partition(":")
                evidence_type, criterion = evidence_type.strip(), criterion.strip()
                if (not separator or evidence_type not in EVIDENCE_TYPES
                        or not criterion or criterion in units):
                    raise ValueError("Task criteria require unique names and supported evidence types")
                units[criterion] = {"evidence_type": evidence_type}
            if not units:
                raise ValueError("At least one typed acceptance criterion is required")
            payload = {"root": root, "action": "create",
                "contract": {"goal": text_field(args, "goal", 12000),
                             "acceptance_criteria": list(units),
                             "slo_profile": {"verified_execution": {"version": 1, "units": units}},
                             "scope": scope, "risk_profile": risk}}
            if session_id:
                payload["context"] = {"session_id": session_id}
            return checked_post(control, "/api/agent-state/tasks", payload)
        if op in {"memory_record", "memory_delete"}:
            from local_ai_hub.agent_identity import AgentScope, MemoryKind
            scope = AgentScope(args.get("scope", "repository")).value
            payload = {"root": root, "action": "record" if op == "memory_record" else "delete",
                       "key": text_field(args, "key", 200), "scope": scope}
            if scope == "task":
                payload["task_id"] = text_field(args, "task_id", 200)
            if scope == "session":
                payload["session_id"] = text_field(args, "session_id", 200)
            if op == "memory_record":
                raw = text_field(args, "value", 12000)
                try:
                    value = json.loads(raw)
                except ValueError:
                    value = raw
                payload.update({"value": value, "kind": MemoryKind(args.get("kind", "fact")).value, "confidence": 1.0})
            return checked_post(control, "/api/agent-state/memory", payload)
        return checked_post(control, "/api/coord/plan_create", {"root": root,
            "plan_id": text_field(args, "id", 85), "title": text_field(args, "title", 160),
            "description": str(args.get("description", ""))[:12000], "lifecycle": "active", "owner": "desktop",
            "idempotency_key": "desktop-" + uuid.uuid4().hex})
    if op == "incident":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        return checked_post(control, "/api/agent-state/incidents", {
            "root": explicit_root(args.get("root")), "action": "record",
            "operation_class": text_field(args, "kind", 200),
            "message": text_field(args, "message"),
            "root_cause": args.get("cause", ""), "verified_fix": args.get("fix", ""),
        })
    if op == "telemetry":
        if args.get("confirmed") is not True or args.get("mode") not in {"off", "minimal", "full"}:
            raise ValueError("Explicit confirmation and valid mode required")
        return checked_post(control, "/api/config/update",
                            {"settings": {"telemetry.mode": args["mode"]}})
    if op == "telemetry_report":
        return control.telemetry_report(args.get("days"))
    if op == "config_reset":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        return checked_post(control, "/api/config/update", {"action": "reset"})
    if op == "compare":
        prompt = text_field(args, "prompt", 12000)
        results = {}
        for tier in ("auto", "high"):
            import time
            start = time.monotonic()
            result = checked_post(control, "/api/delegate", {"task": prompt, "complexity": tier},
                                  timeout=360.0)
            results[tier] = {"elapsed_seconds": time.monotonic() - start, "result": result}
        return results
    raise ValueError("Unsupported desktop operation")
>>>>>>> origin/feat/git-change-intelligence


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
    except Exception as exc:
        envelope = {"ok": False, "error": str(exc)[:4000]}
    try:
        output = json.dumps(envelope, ensure_ascii=True, allow_nan=False)
        if len(output) > 8_000_000:
            output = json.dumps({"ok": False, "error": "Response exceeds desktop limit; narrow scope."})
    except (ValueError, TypeError):
        output = json.dumps({"ok": False, "error": "Invalid Hub response"})
    sys.stdout.write(output + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
