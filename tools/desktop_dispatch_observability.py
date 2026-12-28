"""Fixed, bounded read operations for the native observability workspaces."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlencode


def optional_text(args: dict[str, Any], key: str, limit: int = 200) -> str:
    value = args.get(key, "")
    if not isinstance(value, str) or len(value) > limit or "\x00" in value or value != value.strip():
        raise ValueError(f"Invalid {key}")
    return value


def log_source(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"(?:agent_telemetry|(?:hub|hub_stderr|supervisor|llama_cpp)(?:\.[1-9][0-9]?)?)", value):
        raise ValueError("Invalid log source")
    return value


def validate_recording_metadata(source: Any, value: dict[str, Any]) -> None:
    fields = {"recording_mode", "file_recording_enabled"}.intersection(value)
    if not fields:
        return
    if source != "agent_telemetry" or len(fields) != 2:
        raise RuntimeError("Invalid log recording metadata")
    mode, enabled = value["recording_mode"], value["file_recording_enabled"]
    if mode == "unknown" and enabled is None:
        return
    if (not isinstance(mode, str) or mode not in {"off", "minimal", "compact", "full"} or type(enabled) is not bool
            or enabled != (mode in {"compact", "full"})):
        raise RuntimeError("Invalid log recording metadata")


def log_cursor(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 1024 or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid log cursor")
    return value


def read_reachable(client: Any, *, confirm_timeout: bool = True) -> bool:
    """A slow readiness check does not establish that the Hub is offline."""
    if client._online(timeout=2.0) is True:
        return True
    readiness = getattr(client, "_readiness_local", None)
    if getattr(readiness, "connection_refused", False) is True:
        return False
    retryable = getattr(readiness, "retryable", None)
    timed_out = (getattr(readiness, "transport_timeout", None) is True
                 and getattr(client, "auto_start", None) is False)
    if retryable is not True and not (confirm_timeout and timed_out and retryable is None):
        return False
    # The independent liveness endpoint is cheap. Do not retry the operation,
    # auto-start the service or infer permission to perform a write.
    health = client.get("/health", timeout=2.0, requires_heavy_work=False,
                        startup_preflight_complete=True)
    return (isinstance(health, dict) and health.get("success") is True
            and health.get("hub_online") is True and not health.get("outcome_unknown"))


def checked_get(control: Any, path: str, *, offline_fallback: Any = None) -> dict[str, Any]:
    client = control._client()
    try:
        if not read_reachable(client, confirm_timeout=offline_fallback is None):
            # A timeout alone does not establish absence. On Windows the
            # listener table can independently confirm that the port is free.
            readiness = getattr(client, "_readiness_local", None)
            absent = getattr(readiness, "connection_refused", False) is True
            if (offline_fallback is not None and not absent
                    and getattr(readiness, "transport_timeout", False) is True):
                from tools.desktop_offline_projects import listener_confirmed_absent

                absent = listener_confirmed_absent(client)
            if offline_fallback is not None and absent:
                return offline_fallback()
            raise RuntimeError("Hub is not reachable.")
        result = client.get(path, timeout=15.0, requires_heavy_work=False)
        if not isinstance(result, dict) or result.get("success") is not True or result.get("outcome_unknown"):
            error = result.get("error") if isinstance(result, dict) else None
            code = result.get("error_code") if isinstance(result, dict) else None
            raise RuntimeError(f"{code}: {error}" if code else str(error or "Observability data unavailable"))
        return result
    finally:
        client.close()


def registered_operations_request(control: Any, args: dict[str, Any]) -> dict[str, Any]:
    from local_ai_hub.registered_project_snapshot import MAX_REGISTRY_OFFSET

    if not {"kind", "offset", "limit"} <= set(args) or set(args) - {
        "kind", "offset", "limit", "scope_revision", "scope_offset", "scope_end", "registry_revision"
    }:
        raise ValueError("Invalid registered operations request")
    kind, offset, limit = args["kind"], args["offset"], args["limit"]
    if (not isinstance(kind, str) or kind not in {"async_jobs", "work_orders", "swarms"} or type(offset) is not int
            or not 0 <= offset <= MAX_REGISTRY_OFFSET or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError("Invalid registered operations scope or page")
    if "scope_revision" in args:
        revision = args["scope_revision"]
        if (not isinstance(revision, str) or len(revision) != 64
                or any(c not in "0123456789abcdef" for c in revision)):
            raise ValueError("Invalid registered operations scope revision")
    if {"scope_offset", "scope_end", "registry_revision"}.intersection(args):
        registry = args.get("registry_revision")
        start, end = args.get("scope_offset", 0), args.get("scope_end")
        if (not isinstance(registry, str) or len(registry) != 64
                or any(c not in "0123456789abcdef" for c in registry)
                or type(start) is not int or not 0 <= start <= MAX_REGISTRY_OFFSET
                or end is not None and (type(end) is not int or not start < end <= MAX_REGISTRY_OFFSET)):
            raise ValueError("Invalid registered operations project page")
    from tools.desktop_dispatch_coordination import _offline_operations
    return checked_get(control, "/api/operations/inventory?" + urlencode(args),
                       offline_fallback=lambda: _offline_operations(control, args))


def inventory_offset(args: dict[str, Any]) -> int:
    value = args.get("offset", 0)
    if type(value) is not int or not 0 <= value <= 100_000:
        raise ValueError("Invalid observability inventory offset")
    return value


def validate_inventory_page(
    result: dict[str, Any], rows: list[Any], offset: int, *, count_is_total: bool,
) -> None:
    """Verify one bounded page without relabelling a partial inventory as complete."""
    total, returned = result.get("total"), result.get("returned_count")
    if (type(result.get("offset")) is not int or result["offset"] != offset
            or type(result.get("limit")) is not int or result["limit"] != 100
            or type(total) is not int or total < 0
            or type(returned) is not int or returned != len(rows) or not 0 <= returned <= 100
            or (returned and offset + returned > total)
            or type(result.get("has_more")) is not bool
            or type(result.get("complete")) is not bool
            or type(result.get("pagination_limited")) is not bool
            or type(result.get("count")) is not int
            or result["count"] != (total if count_is_total else returned)):
        raise RuntimeError("Invalid observability inventory page")
    more = offset + returned < total
    limited = more and offset + returned > 100_000
    next_offset = result.get("next_offset")
    expected_next = offset + returned if more and not limited else None
    if (result["has_more"] != more or (more and returned == 0)
            or result["complete"] != (offset == 0 and not more)
            or result["pagination_limited"] != limited
            or "next_offset" not in result
            or (expected_next is None and next_offset is not None)
            or (expected_next is not None and (type(next_offset) is not int or next_offset != expected_next))):
        raise RuntimeError("Invalid observability inventory continuation")


def dispatch_observability(bridge: Any, control: Any, op: str, args: dict[str, Any]) -> dict[str, Any]:
    if op == "registered_operations":
        return registered_operations_request(control, args)
    if op == "log_sources":
        result = checked_get(control, "/api/logs/sources")
        rows = result.get("sources")
        if (not isinstance(rows, list) or len(rows) > 75
                or result.get("default_source") != "hub"
                or type(result.get("sources_truncated")) is not bool):
            raise RuntimeError("Invalid log source catalog")
        ids = []
        for row in rows:
            if (not isinstance(row, dict) or type(row.get("available")) is not bool
                    or type(row.get("archived")) is not bool or not isinstance(row.get("label"), str)
                    or row.get("family") not in {"hub", "hub_stderr", "supervisor", "llama_cpp", "agent_telemetry"}):
                raise RuntimeError("Invalid log source entry")
            try:
                source_id = log_source(row.get("id"))
            except ValueError as exc:
                raise RuntimeError("Invalid log source entry") from exc
            if (row["family"] != source_id.split(".", 1)[0]
                    or row["archived"] != ("." in source_id)):
                raise RuntimeError("Invalid log source identity")
            validate_recording_metadata(source_id, row)
            ids.append(source_id)
        if len(set(ids)) != len(ids):
            raise RuntimeError("Duplicate log source identity")
        return result

    if op == "repair_priorities":
        offset = args.get("offset", 0)
        if type(offset) is not int or not 0 <= offset <= 100_000:
            raise ValueError("Invalid repair evidence offset")
        result = checked_get(control, "/api/repair-priorities?" + urlencode({"error_offset": offset}))
        coverage = result.get("coverage")
        if not isinstance(result.get("priorities"), list) or not isinstance(coverage, dict):
            raise RuntimeError("Invalid repair evidence")
        next_offset = coverage.get("next_error_offset")
        if (type(coverage.get("error_offset")) is not int or coverage["error_offset"] != offset or
                (next_offset is not None and (type(next_offset) is not int or not offset < next_offset <= 100_000))):
            raise RuntimeError("Invalid repair evidence continuation")
        return result

    root = bridge.explicit_root(args.get("root"))
    if op in {"swarm_page", "swarm_detail"}:
        params: dict[str, Any] = {"root": root}
        if op == "swarm_page":
            state = optional_text(args, "state", 40)
            offset = inventory_offset(args)
            params.update({"limit": 100, "offset": offset, **({"state": state} if state else {})})
            path = "/api/agent-state/swarm"
        else:
            swarm_id = optional_text(args, "id")
            if not swarm_id:
                raise ValueError("Select a swarm first")
            path = "/api/agent-state/swarm/" + quote(swarm_id, safe="")
        result = checked_get(control, path + "?" + urlencode(params))
        if op == "swarm_page":
            rows = result.get("swarms")
            if (not isinstance(rows, list) or len(rows) > 100
                    or any(not isinstance(row, dict) or not isinstance(row.get("swarm_id"), str) for row in rows)):
                raise RuntimeError("Invalid swarm inventory")
            validate_inventory_page(result, rows, offset, count_is_total=False)
            result["desktop_limit"] = 100
            result["desktop_swarm_state"] = state
        elif result.get("swarm_id") != swarm_id or result.get("root") != root:
            raise RuntimeError("Swarm response does not match the selected repository and identity")
        result["desktop_root"] = root
        return result

    if op not in {"task_blackboard", "daemon_status"}:
        raise ValueError("Unknown observability operation")
    task = optional_text(args, "task_id")
    if not task:
        raise ValueError("Select a registered task first")
    params = {"root": root, "task_id": task}
    if op == "task_blackboard":
        board = optional_text(args, "board_id") or task
        section = optional_text(args, "section")
        params["board_id"] = board
        if section:
            params["section"] = section
        result = checked_get(control, "/api/agent-state/blackboard?" + urlencode(params))
        if (result.get("board_id") != board
                or not isinstance(result.get("section") if section else result.get("sections"), dict)
                or (section and result["section"].get("section") != section)):
            raise RuntimeError("Blackboard response does not match the selected board and section")
        result["desktop_section"] = section
    else:
        daemon = optional_text(args, "id")
        if daemon:
            params["daemon_id"] = daemon
        else:
            offset = inventory_offset(args)
            params.update({"limit": 100, "offset": offset})
        result = checked_get(control, "/api/agent-state/daemons?" + urlencode(params))
        if result.get("root") != root or result.get("task_id") != task:
            raise RuntimeError("Process response does not match the selected repository and task")
        if daemon:
            if result.get("daemon_id") != daemon:
                raise RuntimeError("Process response does not match the selected process")
        else:
            rows = result.get("daemons")
            if (not isinstance(rows, list) or len(rows) > 100
                    or any(not isinstance(row, dict) or not isinstance(row.get("daemon_id"), str)
                           or not row["daemon_id"] for row in rows)):
                raise RuntimeError("Invalid managed process inventory")
            validate_inventory_page(result, rows, offset, count_is_total=True)
    result["desktop_root"] = root
    result["desktop_task_id"] = task
    return result
