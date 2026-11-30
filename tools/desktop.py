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
    "Workflow usage": "/api/adoption",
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
            # A reachable Hub can return a valid, degraded aggregate. Preserve
            # its failure and dependency evidence for the health workspace.
            # Transport failures and unidentifiable responses remain errors.
            degraded_health = (
                view in {"Overview", "Runtime health"}
                and data.get("hub_online") is True
                and data.get("degraded") is True
                and isinstance(data.get("dependency_status"), dict)
            )
            if (data.get("success") is False and not degraded_health) or data.get("outcome_unknown"):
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
                 timeout: float = 120.0) -> dict[str, Any]:
    client = control._client()
    try:
        if not client._online(timeout=2.0):
            raise RuntimeError("Hub is not reachable. Start Hub first.")
        result = client.post(route, payload, timeout=timeout)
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


def dispatch(control: HubControl, request: dict[str, Any], progress=None) -> Any:
    from tools.desktop_dispatch import dispatch as run_operation

    return run_operation(sys.modules[__name__], control, request, progress)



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
