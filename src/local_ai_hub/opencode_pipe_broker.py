"""Small, fail-closed primitives for the managed OpenCode pipe broker."""

from __future__ import annotations

import hmac
import math
import http.client
import json
import ntpath
import os
import re
import time
import threading
from collections.abc import Callable
from typing import Any

from .verified_execution import EXECUTION_KEY, normalize_execution


MAX_PIPE_FRAME_BYTES = 65_536
SESSION_SECRET_BYTES = 32
MAX_HTTP_HEADER_BYTES = 16_384
MAX_HTTP_BODY_BYTES = 4 * 1024 * 1024
MAX_HUB_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_MCP_REQUEST_BYTES = 65_536
MAX_MCP_RESPONSE_BYTES = 65_536
MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_STATUS_TOOL_NAME = "local_ai_status"
MCP_REPO_TOOL_NAME = "local_ai_repo"
MCP_GOAL_TASK_TOOL_NAME = "local_ai_goal_task"
_MANAGED_GOAL_ACTOR = "opencode-local"
_OPENCODE_SESSION_META = "ai.opencode/sessionID"
_OPENCODE_CLIENT_META = "ai.opencode/clientInstanceID"
_MANAGED_GOAL_BINDING_FIELDS = {"expected_binding", "expected_root", "expected_criteria", "idempotency_key", "attempt_fence"}
_MANAGED_GOAL_ACTION_FIELDS = {
    "create": {"contract", "idempotency_key"},
    "get": set(),
    "claim": set(),
    "checkpoint": _MANAGED_GOAL_BINDING_FIELDS | {"checkpoint", "expected_revision"},
    "resume": _MANAGED_GOAL_BINDING_FIELDS | {"reason"},
    "transition": _MANAGED_GOAL_BINDING_FIELDS | {"status", "reason"},
    "complete": _MANAGED_GOAL_BINDING_FIELDS,
    "completion": set(),
    "project_command": {"alias", "request_id", "attempt_fence"},
}
MCP_STATUS_TOOL_SCHEMA = {
    "name": MCP_STATUS_TOOL_NAME,
    "description": "Read-only Hub and local-model readiness status.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "detail": {"type": "string", "enum": ["brief"], "default": "brief"},
            "response_profile": {"type": "string", "enum": ["minimal", "compact"], "default": "minimal"},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}
MCP_REPO_TOOL_SCHEMA = {
    "name": MCP_REPO_TOOL_NAME,
    "description": "Read-only status of the managed project repository.",
    "inputSchema": {
        "type": "object",
        "properties": {"action": {"type": "string", "const": "git_status"}},
        "required": ["action"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}
MCP_GOAL_TASK_TOOL_SCHEMA = {
    "name": MCP_GOAL_TASK_TOOL_NAME,
    "description": "Operate on the fixed managed repository and authenticated OpenCode session with Agent OS binding, attempt, and receipt checks.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(_MANAGED_GOAL_ACTION_FIELDS)},
            "root": {"type": "string", "maxLength": 4096},
            "task_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "contract": {"type": "object"},
            "checkpoint": {"type": "object"},
            "expected_binding": {"type": "object"},
            "expected_root": {"type": "string", "maxLength": 4096},
            "expected_criteria": {"type": "array", "items": {"type": "string"}},
            "expected_revision": {"type": "number"},
            "idempotency_key": {"type": "string", "maxLength": 256},
            "attempt_fence": {"type": "object"},
            "status": {"type": "string", "const": "cancelled"},
            "reason": {"type": "string", "maxLength": 1024},
            "alias": {"type": "string", "minLength": 1, "maxLength": 128},
            "request_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
        },
        "required": ["action", "root", "task_id"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}


def _managed_goal_text(value: Any, limit: int) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and value == value.strip() and "\x00" not in value


def _managed_goal_root_matches(value: Any, root: str) -> bool:
    return (
        _managed_goal_text(value, 4096)
        and _is_local_absolute_windows_path(value)
        and ntpath.normcase(ntpath.normpath(value)) == ntpath.normcase(ntpath.normpath(root))
    )


def _managed_goal_fence_matches(value: Any, task_id: str, session_id: str, client_id: str) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == {"resource", "work_id", "attempt_id", "owner_id", "fencing_token", "expires_at", "scope_id"}
        and _managed_goal_text(value["resource"], 4096)
        and isinstance(value["attempt_id"], str)
        and _OPENCODE_CLIENT_INSTANCE_ID.fullmatch(value["attempt_id"]) is not None
        and value["work_id"] == task_id
        and value["owner_id"] == f"{_MANAGED_GOAL_ACTOR}:{client_id}"
        and value["scope_id"] == f"project:{session_id}"
        and type(value["fencing_token"]) is int and value["fencing_token"] > 0
        and type(value["expires_at"]) in (int, float) and 0 < value["expires_at"] < math.inf
    )


def _valid_managed_goal_task_arguments(arguments: Any, metadata: Any, repository_root: str) -> bool:
    if (
        not isinstance(arguments, dict)
        or not isinstance(metadata, dict) or set(metadata) != {_OPENCODE_SESSION_META, _OPENCODE_CLIENT_META}
        or not isinstance(metadata[_OPENCODE_SESSION_META], str)
        or _OPENCODE_SESSION_ID.fullmatch(metadata[_OPENCODE_SESSION_META]) is None
        or not isinstance(metadata[_OPENCODE_CLIENT_META], str)
        or _OPENCODE_CLIENT_INSTANCE_ID.fullmatch(metadata[_OPENCODE_CLIENT_META]) is None
    ):
        return False
    action = arguments.get("action")
    if not isinstance(action, str) or action not in _MANAGED_GOAL_ACTION_FIELDS:
        return False
    if (
        set(arguments) != {"action", "root", "task_id"} | _MANAGED_GOAL_ACTION_FIELDS[action]
        or not _managed_goal_root_matches(arguments["root"], repository_root)
        or not _managed_goal_text(arguments["task_id"], 128)
    ):
        return False
    session_id = metadata[_OPENCODE_SESSION_META]
    if "idempotency_key" in arguments and not _managed_goal_text(arguments["idempotency_key"], 256):
        return False
    if "attempt_fence" in arguments and not _managed_goal_fence_matches(
        arguments["attempt_fence"], arguments["task_id"], session_id, metadata[_OPENCODE_CLIENT_META],
    ):
        return False
    if "expected_binding" in arguments:
        binding = arguments["expected_binding"]
        criteria = arguments["expected_criteria"]
        if (
            not isinstance(binding, dict) or set(binding) != {"goal", "session_id"}
            or binding["session_id"] != session_id or not _managed_goal_text(binding["goal"], 2048)
            or not _managed_goal_root_matches(arguments["expected_root"], repository_root)
            or not _managed_goal_criteria(criteria)
        ):
            return False
    if action == "create":
        return _valid_managed_goal_contract(arguments["contract"])
    if action == "checkpoint":
        revision = arguments["expected_revision"]
        return isinstance(arguments["checkpoint"], dict) and type(revision) in (int, float) and 0 <= revision < math.inf
    if action == "transition":
        return arguments["status"] == "cancelled" and _managed_goal_text(arguments["reason"], 1024)
    if action == "resume":
        return _managed_goal_text(arguments["reason"], 1024)
    if action == "project_command":
        return (
            isinstance(arguments["alias"], str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", arguments["alias"]) is not None
            and isinstance(arguments["request_id"], str)
            and _OPENCODE_CLIENT_INSTANCE_ID.fullmatch(arguments["request_id"]) is not None
        )
    return True


def _managed_goal_criteria(value: Any) -> bool:
    return isinstance(value, list) and 1 <= len(value) <= 32 and all(
        _managed_goal_text(item, 512) for item in value
    ) and len(set(value)) == len(value)


def _valid_managed_goal_contract(contract: Any) -> bool:
    if (
        not isinstance(contract, dict) or set(contract) != {"goal", "acceptance_criteria", "slo_profile"}
        or not _managed_goal_text(contract["goal"], 2048) or not _managed_goal_criteria(contract["acceptance_criteria"])
    ):
        return False
    profile = contract["slo_profile"]
    if not isinstance(profile, dict) or set(profile) != {EXECUTION_KEY}:
        return False
    try:
        normalize_execution(contract["acceptance_criteria"], profile[EXECUTION_KEY])
    except ValueError:
        return False
    return True


def _task_is_bound_to_opencode_session(
    task: Any, *, task_id: str, session_id: str, repository_root: str,
) -> bool:
    if not isinstance(task, dict) or task.get("task_id") != task_id or task.get("owner") != _MANAGED_GOAL_ACTOR:
        return False
    context = task.get("context")
    contract = task.get("contract")
    checkpoint = task.get("checkpoint")
    state_data = checkpoint.get("state_data") if isinstance(checkpoint, dict) else None
    scope = state_data.get("_agent_task_scope") if isinstance(state_data, dict) else None
    criteria = contract.get("acceptance_criteria") if isinstance(contract, dict) else None
    return (
        task.get("repo_root") == repository_root
        and isinstance(context, dict) and context.get("session_id") == session_id
        and isinstance(contract, dict) and isinstance(contract.get("goal"), str) and bool(contract["goal"])
        and isinstance(criteria, list) and all(isinstance(item, str) for item in criteria)
        and isinstance(scope, dict) and scope.get("version") == 4 and scope.get("repo_root") == repository_root
        and all(isinstance(scope.get(key), str) and scope[key] for key in ("project_id", "worktree_id", "snapshot_id"))
    )


def _is_local_absolute_windows_path(value: str) -> bool:
    if not ntpath.isabs(value):
        return False
    drive, tail = ntpath.splitdrive(value)
    return (
        len(drive) == 2
        and drive[0].isascii()
        and drive[0].isalpha()
        and drive[1] == ":"
        and tail.startswith(("\\", "/"))
        and ":" not in tail
    )

MAX_MCP_MESSAGE_BYTES = 65_536
_MCP_PROTOCOL_VERSIONS = frozenset({"2025-03-26", "2025-11-25"})
_APPCONTAINER_SID = re.compile(r"S-1-15-2-(?:0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*))*\Z")
_ANY_SID = re.compile(r"S-1-(?:0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*))*\Z")
_LOGON_SID = re.compile(r"S-1-5-5-(?:0|[1-9][0-9]*)-(?:0|[1-9][0-9]*)\Z")
_SESSION_ID = re.compile(r"[0-9a-f]{32}\Z")
_OPENCODE_SESSION_ID = re.compile(r"ses_[A-Za-z0-9_-]{1,120}\Z")
_OPENCODE_CLIENT_INSTANCE_ID = re.compile(r"[a-f0-9]{32}\Z")
_GOAL_ACTION_FIELDS = {
    "create": {"action", "root", "task_id", "contract", "idempotency_key"},
    "get": {"action", "root", "task_id", "session_id"},
    "claim": {"action", "root", "task_id"},
    "checkpoint": {"action", "root", "task_id", "session_id", "checkpoint", "expected_revision", "idempotency_key", "attempt_fence", "expected_binding", "expected_root", "expected_criteria"},
    "resume": {
        "action", "root", "task_id", "session_id", "reason", "attempt_fence",
        "expected_binding", "expected_root", "expected_criteria", "idempotency_key",
    },
    "transition": {"action", "root", "task_id", "session_id", "status", "reason", "expected_status", "expected_binding", "attempt_fence"},
    "complete": {"action", "root", "task_id", "expected_criteria", "expected_binding", "attempt_fence"},
    "completion": {"action", "root", "task_id", "session_id", "repository_revision"},
    "project_command": {"action", "root", "task_id", "session_id", "alias", "request_id", "attempt_fence"},
    "native_receipt": {"action", "root", "task_id", "criterion", "command_id"},
}
_GOAL_REQUIRED_FIELDS = {
    "create": {"contract", "idempotency_key"},
    "get": {"session_id"}, "claim": set(),
    "checkpoint": {"session_id", "checkpoint", "expected_revision", "idempotency_key", "attempt_fence"},
    "resume": {
        "session_id", "reason", "attempt_fence", "expected_binding", "expected_root",
        "expected_criteria", "idempotency_key",
    },
    "transition": {"session_id", "status", "reason", "expected_binding", "attempt_fence"},
    "complete": {"expected_criteria", "expected_binding", "attempt_fence"},
    "completion": {"session_id"},
    "project_command": {"session_id", "alias", "request_id", "attempt_fence"},
    "native_receipt": {"criterion", "command_id"},
}


def build_pipe_name(session_id: str) -> str:
    """Return a per-session host pipe path for the AppContainer client."""
    if not isinstance(session_id, str) or _SESSION_ID.fullmatch(session_id) is None:
        raise ValueError("invalid session ID")
    return rf"\\.\pipe\lah-opencode-{session_id}"


def _appcontainer_sid(value: object) -> str:
    if (not isinstance(value, str) or len(value) > 184
            or _APPCONTAINER_SID.fullmatch(value) is None):
        raise ValueError("expected an AppContainer SID")
    return value


def _goal_mcp_arguments_valid(arguments: object, metadata: object, goal_root: object) -> bool:
    if not isinstance(arguments, dict) or not isinstance(metadata, dict):
        return False
    action = arguments.get("action")
    session_id = metadata.get("ai.opencode/sessionID")
    client_instance_id = metadata.get("ai.opencode/clientInstanceID")
    if (action not in _GOAL_ACTION_FIELDS or set(arguments) - _GOAL_ACTION_FIELDS[action]
            or _GOAL_REQUIRED_FIELDS[action] - set(arguments)
            or not isinstance(goal_root, str) or not goal_root or not os.path.isabs(goal_root)
            or not isinstance(arguments.get("root"), str)
            or not os.path.isabs(arguments["root"])
            or os.path.normcase(os.path.abspath(arguments["root"])) != os.path.normcase(os.path.abspath(goal_root))
            or not isinstance(arguments.get("task_id"), str)
            or not arguments["task_id"] or len(arguments["task_id"]) > 256
            or "\x00" in arguments["task_id"]
            or set(metadata) != {"ai.opencode/sessionID", "ai.opencode/clientInstanceID"}
            or not isinstance(session_id, str) or _OPENCODE_SESSION_ID.fullmatch(session_id) is None
            or not isinstance(client_instance_id, str)
            or _OPENCODE_CLIENT_INSTANCE_ID.fullmatch(client_instance_id) is None
            or ("session_id" in arguments and arguments["session_id"] != session_id)):
        return False
    if action in {"get", "checkpoint", "resume", "transition", "completion", "project_command"} and arguments["session_id"] != session_id:
        return False
    if action == "create" and (
        not isinstance(arguments["contract"], dict)
        or not isinstance(arguments["idempotency_key"], str) or not arguments["idempotency_key"]
    ):
        return False
    if action == "checkpoint" and (
        not isinstance(arguments["checkpoint"], dict)
        or not isinstance(arguments["expected_revision"], str)
        or re.fullmatch(r"[a-f0-9]{64}", arguments["expected_revision"]) is None
        or not isinstance(arguments["idempotency_key"], str) or not arguments["idempotency_key"]
        or not isinstance(arguments["attempt_fence"], dict)
    ):
        return False
    if action == "resume" or (action == "checkpoint" and any(
        key in arguments for key in ("expected_binding", "expected_root", "expected_criteria")
    )):
        binding = arguments.get("expected_binding")
        criteria = arguments.get("expected_criteria")
        expected_root = arguments.get("expected_root")
        key = arguments["idempotency_key"]
        if (
            (action == "resume" and (not isinstance(arguments["reason"], str) or not arguments["reason"]))
            or not isinstance(arguments["attempt_fence"], dict)
            or not isinstance(binding, dict) or set(binding) != {"goal", "session_id"}
            or not isinstance(binding.get("goal"), str) or not binding["goal"]
            or binding.get("session_id") != session_id
            or not isinstance(expected_root, str) or not expected_root
            or not os.path.isabs(expected_root)
            or os.path.normcase(os.path.abspath(expected_root)) != os.path.normcase(os.path.abspath(goal_root))
            or not isinstance(criteria, list) or not criteria
            or any(not isinstance(item, str) or not item or "\x00" in item for item in criteria)
            or not isinstance(key, str) or not key or len(key) > 256 or "\x00" in key
        ):
            return False
    if action == "transition" and (
        arguments["status"] != "cancelled" or not isinstance(arguments["reason"], str)
        or not isinstance(arguments["expected_binding"], dict)
        or set(arguments["expected_binding"]) != {"goal", "session_id"}
        or arguments["expected_binding"].get("session_id") != session_id
        or not isinstance(arguments["expected_binding"].get("goal"), str)
        or not isinstance(arguments["attempt_fence"], dict)
    ):
        return False
    if action == "complete" and (
        not isinstance(arguments["expected_criteria"], list)
        or not arguments["expected_criteria"]
        or any(not isinstance(item, str) or not item for item in arguments["expected_criteria"])
        or not isinstance(arguments["expected_binding"], dict)
        or set(arguments["expected_binding"]) != {"goal", "session_id"}
        or arguments["expected_binding"].get("session_id") != session_id
        or not isinstance(arguments["expected_binding"].get("goal"), str)
        or not isinstance(arguments["attempt_fence"], dict)
    ):
        return False
    if action == "project_command" and (
        not isinstance(arguments["alias"], str) or not arguments["alias"]
        or not isinstance(arguments["request_id"], str)
        or re.fullmatch(r"[a-f0-9]{32}", arguments["request_id"]) is None
        or not isinstance(arguments["attempt_fence"], dict)
    ):
        return False
    if action == "native_receipt" and (
        not isinstance(arguments["criterion"], str) or not arguments["criterion"]
        or not isinstance(arguments["command_id"], str) or not arguments["command_id"]
    ):
        return False
    return True


def _send_hub_goal_request(
    *, hub_port: int, route: str, payload: dict[str, Any], actor: str, api_token: str | None,
    timeout: float, request_id: str | None = None,
) -> tuple[int | None, dict[str, Any]]:
    mutating = payload["action"] not in {"get", "completion"}
    try:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        return None, {"success": False, "outcome_unknown": False, "error": "Hub goal request is not valid JSON"}
    if len(body) > MAX_MCP_MESSAGE_BYTES:
        return None, {"success": False, "outcome_unknown": False, "error": "goal request exceeds the permitted size"}
    headers = {"Content-Type": "application/json", "Content-Length": str(len(body)),
               "X-LocalAI-Agent": actor, "Connection": "close"}
    if request_id is not None:
        headers["X-LocalAI-Request-ID"] = request_id
    if api_token:
        headers["Authorization"] = f"Bearer {api_token}"
    status = None
    connection = http.client.HTTPConnection("127.0.0.1", hub_port, timeout=float(timeout))
    try:
        connection.request("POST", route, body=body, headers=headers)
        response = connection.getresponse()
        status = response.status
        raw = response.read(MAX_MCP_MESSAGE_BYTES + 1)
        if len(raw) > MAX_MCP_MESSAGE_BYTES:
            return status, {"success": False, "outcome_unknown": mutating, "error": "Hub goal response exceeds the permitted size"}
        if response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            return status, {"success": False, "outcome_unknown": mutating, "error": "Hub goal response is not JSON"}
        result = json.loads(raw)
        if not isinstance(result, dict):
            return status, {"success": False, "outcome_unknown": mutating, "error": "Hub goal response is invalid"}
        if status >= 500 and mutating and result.get("success") is not True:
            result.setdefault("outcome_unknown", not isinstance(result.get("mutation_applied"), bool))
        return status, result
    except (OSError, http.client.HTTPException, ValueError):
        return status, {"success": False, "outcome_unknown": mutating, "error": "Hub goal request was not confirmed"}
    finally:
        connection.close()


def _make_managed_goal_task_handler(
    *, hub_port: int, repository_root: str, api_token: str | None, timeout: float,
) -> Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]:
    tasks_route = "/api/agent-state/tasks"
    verification_route = "/api/agent-state/verification"

    def send(route: str, payload: dict[str, Any], request_id: str | None = None) -> dict[str, Any]:
        status, result = _send_hub_goal_request(
            hub_port=hub_port, route=route, payload=payload, actor=_MANAGED_GOAL_ACTOR,
            api_token=api_token, timeout=timeout, request_id=request_id,
        )
        if status is not None and not 200 <= status < 300:
            if result.get("success") is True:
                result = {"success": False, "outcome_unknown": payload["action"] not in {"get", "completion"},
                          "error": "Hub goal response did not confirm the operation"}
            result["status_code"] = status
        return result

    def handle(arguments: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
        action = arguments["action"]
        task_id = arguments["task_id"]
        session_id = metadata[_OPENCODE_SESSION_META]
        client_id = metadata[_OPENCODE_CLIENT_META]
        payload = {**arguments, "root": repository_root}
        request_id = payload.pop("request_id", None)
        if action == "create":
            payload["context"] = {"session_id": session_id}
        else:
            payload["session_id"] = session_id
        if "expected_root" in payload:
            payload["expected_root"] = repository_root
        if action == "claim":
            payload.update(owner=_MANAGED_GOAL_ACTOR, client_instance_id=client_id, same_owner_only=True)
        if action == "completion":
            binding = send(tasks_route, {"action": "get", "root": repository_root,
                                         "task_id": task_id, "session_id": session_id})
            if binding.get("success") is not True:
                return binding
            if not _task_is_bound_to_opencode_session(
                binding.get("task"), task_id=task_id, session_id=session_id, repository_root=repository_root,
            ):
                return {"success": False, "status_code": 409, "terminal": True, "retryable": False,
                        "mutation_applied": False, "error": "task owner or session binding did not match",
                        "error_code": "task_owner_or_session_mismatch"}

        result = send(verification_route if action in {"project_command", "completion"} else tasks_route, payload, request_id)
        confirmed = result.get("success") is True
        if confirmed and action not in {"project_command", "completion"} and not _task_is_bound_to_opencode_session(
            result.get("task"), task_id=task_id, session_id=session_id, repository_root=repository_root,
        ):
            return {"success": False, "status_code": 409, "terminal": True, "retryable": False,
                    "outcome_unknown": action != "get", "error": "task/session binding did not match"}
        expected_status = {"create": "planned", "complete": "completed", "transition": "cancelled"}.get(action)
        if confirmed and expected_status is not None and result["task"].get("status") != expected_status:
            return {"success": False, "status_code": 409, "terminal": True, "retryable": False,
                    "outcome_unknown": True, "error": "Hub goal task status was not confirmed"}
        if "attempt_fence" in result or (action == "claim" and confirmed):
            if not _managed_goal_fence_matches(result.get("attempt_fence"), task_id, session_id, client_id):
                result.pop("attempt_fence", None)
                if confirmed:
                    return {"success": False, "status_code": 409, "terminal": True, "retryable": False,
                            "outcome_unknown": True, "error": "Hub attempt fence was not confirmed for this client"}
        return result

    return handle


def make_hub_goal_handler(
    *, hub_port: int, goal_root: str, api_token: str | None = None,
    actor: str = "opencode-local", timeout: float = 15.0,
):
    """Expose only task and verification routes required by the OpenCode goal plugin."""
    if isinstance(hub_port, bool) or not isinstance(hub_port, int) or not 1 <= hub_port <= 65535:
        raise ValueError("Hub port must be an integer from 1 to 65535")
    if not isinstance(goal_root, str) or not goal_root or not os.path.isabs(goal_root):
        raise ValueError("goal root must be an absolute path")
    if api_token is not None and (
        not isinstance(api_token, str) or not api_token or len(api_token) > 4096
        or any(ord(char) < 0x21 or ord(char) > 0x7E for char in api_token)
    ):
        raise ValueError("Hub API token is invalid")
    if not isinstance(actor, str) or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", actor) is None:
        raise ValueError("Hub actor is invalid")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 120:
        raise ValueError("goal request timeout must be greater than 0 and at most 120 seconds")

    def handle(*, action: str, arguments: dict, metadata: dict) -> dict:
        if not _goal_mcp_arguments_valid(arguments, metadata, goal_root):
            return {"success": False, "outcome_unknown": False, "error": "goal request is not bound to this repository and session"}
        session_id = metadata["ai.opencode/sessionID"]
        payload = dict(arguments)
        payload["root"] = goal_root
        if action == "create":
            payload["context"] = {"session_id": session_id}
            route = "/api/agent-state/tasks"
        elif action in {"get", "claim", "checkpoint", "resume", "transition", "complete"}:
            if action == "claim":
                payload.update(owner=actor, session_id=session_id,
                               client_instance_id=metadata["ai.opencode/clientInstanceID"])
            elif action in {"checkpoint", "resume", "transition"}:
                payload["session_id"] = session_id
            route = "/api/agent-state/tasks"
        else:
            payload["action"] = action
            if action == "project_command":
                payload["session_id"] = session_id
                payload.pop("request_id", None)
            route = "/api/agent-state/verification"
        return _send_hub_goal_request(
            hub_port=hub_port, route=route, payload=payload, actor=actor, api_token=api_token,
            timeout=timeout, request_id=arguments.get("request_id") if action == "project_command" else None,
        )[1]

    return handle


def build_pipe_sddl(appcontainer_sid: str, owner_sid: str) -> str:
    """Keep owner access and grant the package only pipe data rights."""
    package_sid = _appcontainer_sid(appcontainer_sid)
    if (not isinstance(owner_sid, str) or len(owner_sid) > 184
            or _ANY_SID.fullmatch(owner_sid) is None):
        raise ValueError("expected a Windows token owner SID")
    # 0x12019B = read/write data, read-control, synchronize and attributes;
    # it excludes FILE_CREATE_PIPE_INSTANCE, WRITE_DAC and WRITE_OWNER.
    return f"D:P(A;;GA;;;SY)(A;;GA;;;{owner_sid})(A;;0x12019B;;;{package_sid})"


def _token_logon_sid(token_handle: int) -> str:
    """Return the unique Windows logon SID from a token's enabled logon groups."""
    import win32security

    groups = win32security.GetTokenInformation(token_handle, win32security.TokenGroups)
    values = [
        win32security.ConvertSidToStringSid(sid)
        for sid, attributes in groups
        if attributes & 0xC0000000 == 0xC0000000
    ]
    if len(values) != 1 or _LOGON_SID.fullmatch(values[0]) is None:
        raise PermissionError("Windows token did not contain exactly one valid logon SID")
    return values[0]


def verify_client_identity(
    observed_appcontainer_sid: str | None,
    expected_appcontainer_sid: str,
    observed_session_id: int,
    expected_session_id: int,
    observed_logon_sid: str | None,
    expected_logon_sid: str,
) -> bool:
    """Require the exact AppContainer and logon session; unknown fails closed."""
    try:
        observed = _appcontainer_sid(observed_appcontainer_sid)
        expected = _appcontainer_sid(expected_appcontainer_sid)
    except ValueError:
        return False
    if (not isinstance(observed_logon_sid, str) or not isinstance(expected_logon_sid, str)
            or _LOGON_SID.fullmatch(observed_logon_sid) is None
            or _LOGON_SID.fullmatch(expected_logon_sid) is None):
        return False
    if (isinstance(observed_session_id, bool) or not isinstance(observed_session_id, int)
            or isinstance(expected_session_id, bool) or not isinstance(expected_session_id, int)):
        return False
    return (
        hmac.compare_digest(observed, expected)
        and hmac.compare_digest(observed_logon_sid, expected_logon_sid)
        and observed_session_id == expected_session_id
    )


def verify_session_secret(observed: bytes, expected: bytes) -> bool:
    """Verify the one-session 256-bit bearer nonce without accepting short keys."""
    return (
        isinstance(observed, bytes)
        and isinstance(expected, bytes)
        and len(observed) == SESSION_SECRET_BYTES
        and len(expected) == SESSION_SECRET_BYTES
        and hmac.compare_digest(observed, expected)
    )


def encode_response_frame(payload: bytes, *, end: bool = False) -> bytes:
    """Encode the bounded length-prefixed response format used by the bridge."""
    if not isinstance(payload, bytes):
        raise ValueError("frame payload must be bytes")
    if end:
        if payload:
            raise ValueError("end frame must be empty")
        return b"\x00\x00\x00\x00"
    if not 1 <= len(payload) <= MAX_PIPE_FRAME_BYTES:
        raise ValueError("frame payload exceeds the permitted frame size")
    return len(payload).to_bytes(4, "big") + payload


def _parse_pipe_http_request(raw: bytes) -> tuple[str, dict[str, str], bytes]:
    if not isinstance(raw, bytes) or len(raw) > MAX_HTTP_HEADER_BYTES + MAX_HTTP_BODY_BYTES:
        raise ValueError("HTTP request exceeds the permitted length")
    head, separator, body = raw.partition(b"\r\n\r\n")
    if not separator or len(head) > MAX_HTTP_HEADER_BYTES:
        raise ValueError("invalid HTTP request header length")
    if b"\n" in head.replace(b"\r\n", b"") or b"\r" in head.replace(b"\r\n", b""):
        raise ValueError("invalid HTTP line endings")
    lines = head.split(b"\r\n")
    try:
        request_line = lines[0].decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("invalid HTTP request line") from exc
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line or b":" not in line or line[:1] in (b" ", b"\t"):
            raise ValueError("invalid HTTP header")
        key, value = line.split(b":", 1)
        try:
            name = key.decode("ascii").lower()
            text = value.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise ValueError("invalid HTTP header encoding") from exc
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9a-z-]+", name):
            raise ValueError("invalid HTTP header name")
        if name in headers:
            raise ValueError("duplicate HTTP header")
        if any(ord(char) < 0x20 and char != "\t" for char in text):
            raise ValueError("invalid HTTP header value")
        headers[name] = text

    return request_line, headers, body


def parse_hub_chat_request(raw: bytes) -> bytes:
    """Validate one bounded chat request; return only its JSON body."""
    request_line, headers, body = _parse_pipe_http_request(raw)
    if request_line != "POST /api/chat/completions HTTP/1.1":
        raise ValueError("HTTP route is not allowed")
    if "transfer-encoding" in headers:
        raise ValueError("HTTP transfer encoding is not supported")
    if "expect" in headers:
        raise ValueError("HTTP expectations are not supported")
    if headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise ValueError("HTTP content type must be application/json")
    raw_length = headers.get("content-length")
    if not raw_length or not raw_length.isascii() or not raw_length.isdecimal():
        raise ValueError("HTTP content length is invalid")
    length = int(raw_length)
    if not 1 <= length <= MAX_HTTP_BODY_BYTES or len(body) != length:
        raise ValueError("HTTP body length does not match its content length")
    return body


def parse_hub_mcp_request(raw: bytes) -> dict[str, Any]:
    """Parse only a bounded MCP JSON-RPC message on the fixed `/mcp` route."""
    if not isinstance(raw, bytes):
        raise ValueError("MCP HTTP request must be bytes")
    request_line, separator, remaining = raw.partition(b"\r\n")
    if not separator or request_line != b"POST /mcp HTTP/1.1":
        raise ValueError("HTTP route is not allowed")
    normalized = b"POST /api/chat/completions HTTP/1.1\r\n" + remaining
    body = parse_hub_chat_request(normalized)
    if len(body) > MAX_MCP_REQUEST_BYTES:
        raise ValueError("MCP request exceeds the permitted length")

    def object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON property")
            result[key] = value
        return result

    try:
        payload = json.loads(body, object_pairs_hook=object_without_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("MCP request body must be valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("MCP request body must be a JSON object")
    return payload


def dispatch_managed_mcp_request(
    payload: dict[str, Any], status_handler: Callable[[dict[str, Any]], Any],
    *, session_state: dict[str, Any] | None = None,
    repo_status_handler: Callable[[str], Any] | None = None,
    goal_task_handler: Callable[[dict[str, Any], dict[str, Any]], Any] | None = None,
    repository_root: str | None = None,
) -> dict[str, Any] | None:
    """Implement a deliberately narrow MCP surface for one managed session.

    Only initialize, initialized notification, tools/list, local_ai_status,
    fixed-root read-only local_ai_repo git_status, and the typed session-bound
    local_ai_goal_task capability are reachable. All else fails closed.
    """
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    if set(payload) - {"jsonrpc", "id", "method", "params"}:
        request_id = payload.get("id")
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32600, "message": "Invalid Request"}}
    method = payload.get("method")
    if not isinstance(method, str) or len(method) > 128:
        request_id = payload.get("id")
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32600, "message": "Invalid Request"}}
    request_id = payload.get("id")
    has_id = "id" in payload
    if has_id and (
        isinstance(request_id, bool)
        or not isinstance(request_id, (str, int))
        or (isinstance(request_id, str) and (not request_id or len(request_id) > 128))
        or (isinstance(request_id, int) and abs(request_id) > 2**53 - 1)
    ):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    params = payload.get("params", {})
    state = session_state if isinstance(session_state, dict) else {}
    if not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": request_id if has_id else None,
                "error": {"code": -32602, "message": "Invalid params"}}
    if not has_id:
        if method == "notifications/initialized" and not params and state.get("initialized") is True:
            return None
        return None

    if method == "initialize":
        if (set(params) != {"protocolVersion", "capabilities", "clientInfo"}
                or params.get("protocolVersion") != MCP_PROTOCOL_VERSION
                or not isinstance(params.get("capabilities"), dict)
                or not isinstance(params.get("clientInfo"), dict)):
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": "Unsupported initialize parameters"}}
        client_info = params["clientInfo"]
        if (set(client_info) - {"name", "version"}
                or not isinstance(client_info.get("name"), str) or not client_info["name"]
                or len(client_info["name"]) > 128
                or not isinstance(client_info.get("version"), str) or len(client_info["version"]) > 64):
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": "Invalid client information"}}
        state["initialized"] = True
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "local-ai-hub-managed-pipe", "version": "0.1.0"},
        }}

    if method == "tools/list":
        if state.get("initialized") is not True:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32002, "message": "Server not initialized"}}
        if params:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": "Pagination is not supported"}}
        tools = [MCP_STATUS_TOOL_SCHEMA]
        if repo_status_handler is not None and repository_root is not None:
            tools.append(MCP_REPO_TOOL_SCHEMA)
        if goal_task_handler is not None and repository_root is not None:
            tools.append(MCP_GOAL_TASK_TOOL_SCHEMA)
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}}

    if method == "tools/call":
        if state.get("initialized") is not True:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32002, "message": "Server not initialized"}}
        if set(params) - {"name", "arguments", "_meta"} or not {"name", "arguments"}.issubset(params):
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": "Invalid tool parameters"}}
        metadata = None
        if "_meta" in params:
            metadata = params["_meta"]
            session_id = metadata.get("ai.opencode/sessionID") if isinstance(metadata, dict) else None
            client_instance_id = metadata.get("ai.opencode/clientInstanceID") if isinstance(metadata, dict) else None
            if (not isinstance(metadata, dict) or set(metadata) - {"ai.opencode/sessionID", "ai.opencode/clientInstanceID"}
                    or not isinstance(session_id, str) or not session_id
                    or session_id != session_id.strip() or "\x00" in session_id or len(session_id) > 128
                    or ("ai.opencode/clientInstanceID" in metadata and (
                        not isinstance(client_instance_id, str)
                        or re.fullmatch(r"[a-f0-9]{32}", client_instance_id) is None))):
                return {"jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32602, "message": "Invalid OpenCode session metadata"}}
        arguments = params.get("arguments")
        tool_name = params.get("name")
        if tool_name == MCP_STATUS_TOOL_NAME:
            if not isinstance(arguments, dict) or set(arguments) - {"detail", "response_profile"}:
                return {"jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32602, "message": "Invalid status arguments"}}
            if (arguments.get("detail", "brief") != "brief"
                    or arguments.get("response_profile", "minimal") not in {"minimal", "compact"}):
                return {"jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32602, "message": "Invalid status arguments"}}
            handler = status_handler
            safe_arguments: Any = {
                "detail": arguments.get("detail", "brief"),
                "response_profile": arguments.get("response_profile", "minimal"),
            }
            error_label = "local_ai_status"
        elif tool_name == MCP_REPO_TOOL_NAME:
            if (not isinstance(arguments, dict) or arguments != {"action": "git_status"}
                    or repo_status_handler is None or repository_root is None
                    or not _is_local_absolute_windows_path(repository_root)):
                return {"jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32602, "message": "Invalid or unavailable repository status request"}}
            handler = repo_status_handler
            safe_arguments = repository_root
            error_label = "local_ai_repo"
        elif tool_name == MCP_GOAL_TASK_TOOL_NAME:
            if (goal_task_handler is None or not isinstance(repository_root, str)
                    or not _is_local_absolute_windows_path(repository_root)
                    or not _valid_managed_goal_task_arguments(arguments, metadata, repository_root)):
                return {"jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32602, "message": "Invalid or unavailable session-bound task request"}}
            handler = lambda safe: goal_task_handler(safe, metadata)
            safe_arguments = dict(arguments)
            error_label = MCP_GOAL_TASK_TOOL_NAME
        else:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "Tool is unavailable"}}
        try:
            result = handler(safe_arguments)
            if not isinstance(result, dict):
                raise TypeError("managed MCP handler returned a non-object")
            encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if tool_name != MCP_GOAL_TASK_TOOL_NAME and len(encoded.encode("utf-8")) > MAX_MCP_RESPONSE_BYTES - 512:
                raise ValueError("managed MCP response exceeds limit")
        except Exception:
            return {"jsonrpc": "2.0", "id": request_id, "result": {
                "content": [{"type": "text", "text": f"{error_label} failed"}], "isError": True,
            }}
        response = {"jsonrpc": "2.0", "id": request_id, "result": {
            "content": [{"type": "text", "text": encoded}], "isError": False,
        }}
        if tool_name == MCP_GOAL_TASK_TOOL_NAME:
            response["result"]["structuredContent"] = result
            if len(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_MCP_RESPONSE_BYTES:
                response["result"]["content"] = []
                if len(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_MCP_RESPONSE_BYTES:
                    result = {key: result[key] for key in ("mutation_applied", "operation_not_started") if type(result.get(key)) is bool}
                    response["result"]["structuredContent"] = {
                        **result, "success": False, "status_code": 413,
                        "outcome_unknown": arguments["action"] not in {"get", "completion"} and "mutation_applied" not in result,
                        "error": "Hub goal response exceeds the managed pipe budget",
                    }
        return response

    return {"jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": "Method is unavailable"}}

def parse_hub_status_request(raw: bytes) -> None:
    """Accept only the bodyless, lightweight status read used by local_ai_status."""
    request_line, headers, body = _parse_pipe_http_request(raw)
    if request_line != "GET /api/live/status?light=1 HTTP/1.1":
        raise ValueError("HTTP route is not allowed")
    if "transfer-encoding" in headers or "expect" in headers:
        raise ValueError("HTTP transfer encoding and expectations are not supported")
    content_length = headers.get("content-length")
    if content_length is not None and (not content_length.isascii() or not content_length.isdecimal()
                                       or int(content_length) != 0):
        raise ValueError("status GET must not contain a request body")
    if body:
        raise ValueError("status GET must not contain a request body")


def handle_hub_mcp_request(
    raw: bytes, *, status_handler=None, repo_search_handler=None,
    goal_handler=None, goal_root=None,
) -> tuple[int, str, bytes]:
    """Dispatch MCP lifecycle/catalog, status, and optional bounded repo search over the owned pipe."""
    request_line, headers, body = _parse_pipe_http_request(raw)
    if request_line != "POST /api/opencode/mcp HTTP/1.1":
        raise ValueError("MCP HTTP route is not allowed")
    if "transfer-encoding" in headers or "expect" in headers:
        raise ValueError("MCP HTTP transfer encoding and expectations are not supported")
    if headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise ValueError("MCP HTTP content type must be application/json")
    raw_length = headers.get("content-length")
    if not raw_length or not raw_length.isascii() or not raw_length.isdecimal():
        raise ValueError("MCP HTTP content length is invalid")
    length = int(raw_length)
    if not 1 <= length <= MAX_MCP_MESSAGE_BYTES or len(body) != length:
        raise ValueError("MCP HTTP body length is invalid")
    try:
        request = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("MCP request is not valid JSON") from exc
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        raise ValueError("MCP request must be one JSON-RPC 2.0 object")
    method = request.get("method")
    params = request.get("params", {})
    if set(request) - {"jsonrpc", "id", "method", "params"}:
        raise ValueError("MCP request contains unsupported fields")
    if "id" not in request:
        if method == "notifications/initialized" and isinstance(params, dict) and set(params) <= {"_meta"}:
            return 202, "application/json", b""
        raise ValueError("MCP request ID is invalid")
    request_id = request["id"]
    if (type(request_id) is not int and not isinstance(request_id, str)) or (
        isinstance(request_id, str) and (not request_id or len(request_id) > 128)
    ):
        raise ValueError("MCP request ID is invalid")
    response: dict[str, object] = {"jsonrpc": "2.0", "id": request_id}

    def error(code: int, message: str) -> tuple[int, str, bytes]:
        response.pop("result", None)
        response["error"] = {"code": code, "message": message}
        return _mcp_json_response(response)

    if not isinstance(method, str) or not isinstance(params, dict):
        return error(-32600, "Invalid request")
    if method == "initialize":
        if set(params) - {"protocolVersion", "capabilities", "clientInfo", "_meta"}:
            return error(-32602, "Invalid initialize parameters")
        protocol_version = params.get("protocolVersion")
        if protocol_version not in _MCP_PROTOCOL_VERSIONS:
            return error(-32602, "Unsupported MCP protocol version")
        response["result"] = {
            "protocolVersion": protocol_version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "local-ai-hub-managed", "version": "1"},
        }
    elif method == "ping":
        metadata = params.get("_meta", {})
        if (set(params) - {"_meta"} or not isinstance(metadata, dict)
                or len(json.dumps(metadata, separators=(",", ":"))) > 4096):
            return error(-32602, "Invalid ping parameters")
        response["result"] = {}
    elif method == "tools/list":
        if set(params) - {"cursor", "_meta"} or params.get("cursor") not in (None, ""):
            return error(-32602, "Invalid tools/list parameters")
        tools = [{
            "name": "local_ai_status",
            "description": "Read bounded Local AI Hub and model readiness status.",
            "inputSchema": {
                "type": "object", "properties": {"detail": {"type": "string", "enum": ["brief"]}},
                "additionalProperties": False,
            },
        }]
        if callable(repo_search_handler):
            tools.append({
                "name": "local_ai_repo",
                "description": "Search the launcher's bound repository with bounded lexical lookup.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "const": "search"},
                        "query": {"type": "string", "minLength": 1, "maxLength": 2048},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 8, "default": 8},
                    },
                    "required": ["action", "query"],
                    "additionalProperties": False,
                },
            })
        if callable(goal_handler) and isinstance(goal_root, str) and goal_root and os.path.isabs(goal_root):
            tools.append({
                "name": "local_ai_goal",
                "description": "Perform a bounded Agent OS task lifecycle operation for this managed repository and OpenCode session.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": sorted(_GOAL_ACTION_FIELDS)},
                        "root": {"type": "string", "const": goal_root},
                        "task_id": {"type": "string", "minLength": 1, "maxLength": 256},
                        "session_id": {"type": "string", "minLength": 1, "maxLength": 256},
                        "contract": {"type": "object"}, "checkpoint": {"type": "object"},
                        "expected_revision": {"type": "string"}, "idempotency_key": {"type": "string"},
                        "expected_root": {"type": "string", "const": goal_root},
                        "attempt_fence": {"type": "object"}, "expected_binding": {"type": "object"},
                        "expected_criteria": {"type": "array", "items": {"type": "string"}},
                        "expected_status": {"type": "string"}, "status": {"type": "string"},
                        "reason": {"type": "string"},
                        "repository_revision": {"type": "string"}, "alias": {"type": "string"},
                        "request_id": {"type": "string"}, "criterion": {"type": "string"},
                        "command_id": {"type": "string"},
                    },
                    "required": ["action", "root", "task_id"],
                    "additionalProperties": False,
                },
            })
        response["result"] = {"tools": tools}
    elif method == "tools/call":
        if set(params) - {"name", "arguments", "_meta"}:
            return error(-32602, "Invalid tools/call parameters")
        name = params.get("name")
        if name == "local_ai_repo":
            arguments = params.get("arguments", {})
            metadata = params.get("_meta", {})
            if not callable(repo_search_handler):
                response["result"] = {"isError": True, "content": [{"type": "text", "text": "Tool is unavailable in this managed pipe session."}]}
                return _mcp_json_response(response)
            query = arguments.get("query") if isinstance(arguments, dict) else None
            limit = arguments.get("limit", 8) if isinstance(arguments, dict) else None
            client_instance_id = metadata.get("ai.opencode/clientInstanceID") if isinstance(metadata, dict) else None
            if (not isinstance(arguments, dict) or set(arguments) - {"action", "query", "limit"}
                    or arguments.get("action") != "search"
                    or not isinstance(query, str) or not query.strip() or len(query) > 2048
                    or type(limit) is not int or not 1 <= limit <= 8
                    or not isinstance(metadata, dict)
                    or set(metadata) - {"ai.opencode/sessionID", "ai.opencode/clientInstanceID", "progressToken"}
                    or "ai.opencode/sessionID" not in metadata
                    or not isinstance(metadata.get("ai.opencode/sessionID"), str)
                    or not metadata["ai.opencode/sessionID"]
                    or len(metadata["ai.opencode/sessionID"]) > 128
                    or ("ai.opencode/clientInstanceID" in metadata and (
                        not isinstance(client_instance_id, str)
                        or not re.fullmatch(r"[a-f0-9]{32}", client_instance_id)
                    ))
                    or ("progressToken" in metadata and not (
                        (isinstance(metadata["progressToken"], str) and len(metadata["progressToken"]) <= 256)
                        or (type(metadata["progressToken"]) is int and metadata["progressToken"] >= 0)
                    ))
                    or len(json.dumps(metadata, separators=(",", ":"))) > 4096):
                return error(-32602, "Invalid local_ai_repo search arguments")
            try:
                result = repo_search_handler(query=query.strip(), limit=limit, metadata=metadata)
                if not isinstance(result, dict):
                    raise TypeError("repository search handler returned a non-object")
                text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
                response["result"] = {"structuredContent": result, "content": [{"type": "text", "text": text}]}
            except Exception:
                return error(-32603, "local_ai_repo search failed")
        elif name == "local_ai_goal":
            arguments = params.get("arguments", {})
            metadata = params.get("_meta", {})
            action = arguments.get("action") if isinstance(arguments, dict) else None
            if not callable(goal_handler) or not isinstance(goal_root, str) or not os.path.isabs(goal_root):
                response["result"] = {"isError": True, "content": [{"type": "text", "text": "Tool is unavailable in this managed pipe session."}]}
                return _mcp_json_response(response)
            if (not _goal_mcp_arguments_valid(arguments, metadata, goal_root)
                    or len(json.dumps(metadata, separators=(",", ":"))) > 4096):
                return error(-32602, "Invalid local_ai_goal arguments or session binding")
            try:
                result = goal_handler(action=action, arguments=arguments, metadata=metadata)
                if not isinstance(result, dict):
                    raise TypeError("goal handler returned a non-object")
                text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
                response["result"] = {"structuredContent": result, "content": [{"type": "text", "text": text}]}
            except Exception:
                return error(-32603, "local_ai_goal failed")
        elif name != "local_ai_status":
            response["result"] = {"isError": True, "content": [{"type": "text", "text": "Tool is unavailable in this managed pipe session."}]}
        else:
            arguments = params.get("arguments", {})
            metadata = params.get("_meta", {})
            if (not isinstance(arguments, dict) or set(arguments) - {"detail"}
                    or arguments.get("detail", "brief") != "brief"
                    or not isinstance(metadata, dict)
                    or len(json.dumps(metadata, separators=(",", ":"))) > 4096):
                return error(-32602, "Invalid local_ai_status arguments")
            if not callable(status_handler):
                response["result"] = {"isError": True, "content": [{"type": "text", "text": "Status handler is unavailable."}]}
            else:
                try:
                    status = status_handler()
                    if not isinstance(status, dict):
                        raise TypeError("status handler returned a non-object")
                    text = json.dumps(status, ensure_ascii=False, separators=(",", ":"))
                    response["result"] = {"structuredContent": status, "content": [{"type": "text", "text": text}]}
                except Exception:
                    return error(-32603, "local_ai_status failed")
    else:
        return error(-32601, "Method not found")
    try:
        return _mcp_json_response(response)
    except ValueError:
        return error(-32603, "MCP response exceeds the permitted length")


def _mcp_json_response(response: dict[str, object]) -> tuple[int, str, bytes]:
    try:
        body = json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise ValueError("MCP result is not JSON serializable") from exc
    if len(body) > MAX_MCP_MESSAGE_BYTES:
        raise ValueError("MCP response exceeds the permitted length")
    return 200, "application/json", body


def forward_hub_chat(
    body: bytes,
    *,
    hub_port: int,
    api_token: str | None = None,
    repository_root: str | None = None,
    timeout: float = 120.0,
) -> tuple[int, str, bytes]:
    """Forward JSON to the fixed loopback Hub endpoint with bounded output.

    The caller supplies the Hub's configured port and optional configured API
    token. No client-provided authority, path, proxy, or headers are accepted.
    """
    if isinstance(hub_port, bool) or not isinstance(hub_port, int) or not 1 <= hub_port <= 65535:
        raise ValueError("Hub port must be an integer from 1 to 65535")
    if not isinstance(body, bytes) or not 1 <= len(body) <= MAX_HTTP_BODY_BYTES:
        raise ValueError("Hub request body exceeds the permitted length")
    if api_token is not None and (
        not isinstance(api_token, str)
        or not api_token
        or len(api_token) > 4096
        or any(ord(char) < 0x21 or ord(char) > 0x7E for char in api_token)
    ):
        raise ValueError("Hub API token is invalid")
    if repository_root is not None and (
        not isinstance(repository_root, str)
        or not repository_root
        or repository_root != repository_root.strip()
        or "\x00" in repository_root
        or len(repository_root) > 4096
        or not _is_local_absolute_windows_path(repository_root)
    ):
        raise ValueError("managed repository root must be a local absolute Windows path")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 600:
        raise ValueError("Hub timeout must be greater than 0 and at most 600 seconds")

    if repository_root is not None:
        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("managed OpenCode request body must be JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("managed OpenCode request body must be a JSON object")
        payload["root"] = repository_root
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_HTTP_BODY_BYTES:
            raise ValueError("Hub request body exceeds the permitted length")

    headers = {
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "Connection": "close",
        "Accept": "application/json, text/event-stream",
    }
    if api_token is not None:
        headers["Authorization"] = f"Bearer {api_token}"

    connection = http.client.HTTPConnection("127.0.0.1", hub_port, timeout=float(timeout))
    try:
        connection.request("POST", "/api/chat/completions", body=body, headers=headers)
        response = connection.getresponse()
        content_type = response.getheader("Content-Type", "").strip()
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type not in {"application/json", "text/event-stream"}:
            raise ValueError("Hub returned an unsupported content type")
        declared = response.getheader("Content-Length")
        if declared is not None:
            if not declared.isascii() or not declared.isdecimal() or int(declared) > MAX_HUB_RESPONSE_BYTES:
                raise ValueError("Hub response exceeds the permitted length")
        result = response.read(MAX_HUB_RESPONSE_BYTES + 1)
        if len(result) > MAX_HUB_RESPONSE_BYTES:
            raise ValueError("Hub response exceeds the permitted length")
        return response.status, content_type, result
    finally:
        connection.close()


def forward_hub_status(
    *,
    hub_port: int,
    api_token: str | None = None,
    timeout: float = 5.0,
) -> tuple[int, str, bytes]:
    """Forward only the fixed lightweight status GET with host-held credentials."""
    if isinstance(hub_port, bool) or not isinstance(hub_port, int) or not 1 <= hub_port <= 65535:
        raise ValueError("Hub port must be an integer from 1 to 65535")
    if api_token is not None and (
        not isinstance(api_token, str) or not api_token or len(api_token) > 4096
        or any(ord(char) < 0x21 or ord(char) > 0x7E for char in api_token)
    ):
        raise ValueError("Hub API token is invalid")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 600:
        raise ValueError("Hub timeout must be greater than 0 and at most 600 seconds")

    headers = {"Connection": "close", "Accept": "application/json", "X-LocalAI-Agent": "opencode"}
    if api_token is not None:
        headers["Authorization"] = f"Bearer {api_token}"
    connection = http.client.HTTPConnection("127.0.0.1", hub_port, timeout=float(timeout))
    try:
        connection.request("GET", "/api/live/status?light=1", headers=headers)
        response = connection.getresponse()
        content_type = response.getheader("Content-Type", "").strip()
        if content_type.split(";", 1)[0].strip().lower() != "application/json":
            raise ValueError("Hub returned an unsupported status content type")
        declared = response.getheader("Content-Length")
        if declared is not None and (not declared.isascii() or not declared.isdecimal()
                                     or int(declared) > MAX_HUB_RESPONSE_BYTES):
            raise ValueError("Hub status response exceeds the permitted length")
        body = response.read(MAX_HUB_RESPONSE_BYTES + 1)
        if len(body) > MAX_HUB_RESPONSE_BYTES:
            raise ValueError("Hub status response exceeds the permitted length")
        return response.status, content_type, body
    finally:
        connection.close()


def frame_http_response(status: int, content_type: str, body: bytes) -> tuple[bytes, ...]:
    """Encode a bounded HTTP response as bridge frames plus the terminal frame."""
    if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status <= 599:
        raise ValueError("Hub response status is invalid")
    if (not isinstance(content_type, str) or len(content_type) > 256
            or any(ord(char) < 0x20 or ord(char) > 0x7E for char in content_type)):
        raise ValueError("Hub response content type is invalid")
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type not in {"application/json", "text/event-stream"}:
        raise ValueError("Hub response content type is not allowed")
    if not isinstance(body, bytes) or len(body) > MAX_HUB_RESPONSE_BYTES:
        raise ValueError("Hub response exceeds the permitted length")

    reason = http.client.responses.get(status, "Response")
    header = (
        f"HTTP/1.1 {status} {reason}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    wire = header + body
    if len(wire) > MAX_HUB_RESPONSE_BYTES:
        raise ValueError("Hub response exceeds the permitted wire length")
    frames = tuple(
        encode_response_frame(wire[offset:offset + MAX_PIPE_FRAME_BYTES])
        for offset in range(0, len(wire), MAX_PIPE_FRAME_BYTES)
    )
    return frames + (encode_response_frame(b"", end=True),)


def _token_appcontainer_sid(token_handle: int) -> str | None:
    """Read TokenAppContainerSid (31), which pywin32 does not expose yet."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    get_token_information = advapi32.GetTokenInformation
    get_token_information.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    get_token_information.restype = wintypes.BOOL
    required = wintypes.DWORD(0)
    get_token_information(wintypes.HANDLE(token_handle), 31, None, 0, ctypes.byref(required))
    if required.value == 0:
        return None
    buffer = ctypes.create_string_buffer(required.value)
    if not get_token_information(
        wintypes.HANDLE(token_handle), 31, buffer, required.value, ctypes.byref(required)
    ):
        raise ctypes.WinError(ctypes.get_last_error())

    class _TokenAppContainerInformation(ctypes.Structure):
        _fields_ = [("AppContainerSid", wintypes.LPVOID)]

    sid_pointer = ctypes.cast(buffer, ctypes.POINTER(_TokenAppContainerInformation)).contents.AppContainerSid
    if not sid_pointer:
        return None
    sid_text = wintypes.LPWSTR()
    convert_sid = advapi32.ConvertSidToStringSidW
    convert_sid.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
    convert_sid.restype = wintypes.BOOL
    if not convert_sid(sid_pointer, ctypes.byref(sid_text)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return sid_text.value
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(sid_text, wintypes.HLOCAL))


def _create_windows_opencode_pipe(pipe_name: str, appcontainer_sid: str):
    """Create one first-instance pipe for SYSTEM, owner and one package SID."""
    if __import__("sys").platform != "win32":
        raise OSError("OpenCode named-pipe listener requires Windows")
    import pywintypes
    import win32api
    import win32con
    import win32pipe
    import win32security

    owner_token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
    )
    try:
        owner_sid = win32security.ConvertSidToStringSid(
            win32security.GetTokenInformation(owner_token, win32security.TokenOwner)
        )
    finally:
        win32api.CloseHandle(owner_token)
    descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        build_pipe_sddl(appcontainer_sid, owner_sid), win32security.SDDL_REVISION_1
    )
    attributes = pywintypes.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = descriptor
    attributes.bInheritHandle = False
    open_mode = (
        win32pipe.PIPE_ACCESS_DUPLEX
        | win32pipe.FILE_FLAG_FIRST_PIPE_INSTANCE
        | win32con.FILE_FLAG_OVERLAPPED
    )
    pipe_mode = (
        win32pipe.PIPE_TYPE_BYTE
        | win32pipe.PIPE_READMODE_BYTE
        | win32pipe.PIPE_WAIT
        | win32pipe.PIPE_REJECT_REMOTE_CLIENTS
    )
    return win32pipe.CreateNamedPipe(
        pipe_name,
        open_mode,
        pipe_mode,
        1,
        MAX_PIPE_FRAME_BYTES,
        MAX_PIPE_FRAME_BYTES,
        0,
        attributes,
    )


def _call_local_ai_status(arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Invoke the Hub's read-only status tool; the broker never dispatches other tools."""
    from .mcp_tools_status import local_ai_status

    return local_ai_status(**(arguments or {"detail": "brief", "response_profile": "minimal"}))


def _call_local_ai_repo_status(repository_root: str) -> dict[str, Any]:
    """Read repository status for the fixed project root; expose no caller path."""
    from .mcp_tools_repo import local_ai_repo

    return local_ai_repo(action="git_status", root=repository_root)


class WindowsOpenCodePipeListener:
    """One-request Windows listener bound to an AppContainer and logon session.

    The managed launcher must own this listener's process lifetime. This class
    does not itself establish filesystem, network-egress, or GPU isolation.
    """

    def __init__(
        self,
        *,
        session_id: str,
        appcontainer_sid: str,
        windows_session_id: int,
        secret: bytes,
        hub_port: int,
        hub_api_token: str | None = None,
        repository_root: str | None = None,
        io_timeout: float = 120.0,
        mcp_status_handler: Callable[[], Any] | None = None,
        mcp_status_arguments_handler: Callable[[dict[str, Any]], Any] | None = None,
        mcp_repo_status_handler: Callable[[str], Any] | None = None,
        mcp_goal_task_handler: Callable[[dict[str, Any], dict[str, Any]], Any] | None = None,
        mcp_repo_search_handler: Callable[..., Any] | None = None,
        mcp_goal_handler: Callable[..., Any] | None = None,
        mcp_goal_root: str | None = None,
    ) -> None:
        self.session_id = session_id
        self.pipe_name = build_pipe_name(session_id)
        self.appcontainer_sid = _appcontainer_sid(appcontainer_sid)
        if (isinstance(windows_session_id, bool) or not isinstance(windows_session_id, int)
                or windows_session_id < 0):
            raise ValueError("invalid Windows session ID")
        if not isinstance(secret, bytes) or len(secret) != SESSION_SECRET_BYTES:
            raise ValueError("session secret must be exactly 32 bytes")
        if isinstance(io_timeout, bool) or not isinstance(io_timeout, (int, float)) or not 0 < io_timeout <= 600:
            raise ValueError("pipe I/O timeout must be greater than 0 and at most 600 seconds")
        # Validate the remaining bounded Hub settings before creating a pipe.
        if isinstance(hub_port, bool) or not isinstance(hub_port, int) or not 1 <= hub_port <= 65535:
            raise ValueError("Hub port must be an integer from 1 to 65535")
        if hub_api_token is not None and (
            not isinstance(hub_api_token, str) or not hub_api_token or len(hub_api_token) > 4096
            or any(ord(char) < 0x21 or ord(char) > 0x7E for char in hub_api_token)
        ):
            raise ValueError("Hub API token is invalid")
        if repository_root is not None and (
            not isinstance(repository_root, str)
            or not repository_root
            or repository_root != repository_root.strip()
            or "\x00" in repository_root
            or len(repository_root) > 4096
            or not _is_local_absolute_windows_path(repository_root)
        ):
            raise ValueError("managed repository root must be a local absolute Windows path")
        if mcp_status_handler is not None and not callable(mcp_status_handler):
            raise ValueError("MCP status handler must be callable")
        if mcp_status_arguments_handler is not None and not callable(mcp_status_arguments_handler):
            raise ValueError("MCP status arguments handler must be callable")
        if mcp_repo_status_handler is not None and not callable(mcp_repo_status_handler):
            raise ValueError("MCP repository status handler must be callable")
        if mcp_goal_task_handler is not None and not callable(mcp_goal_task_handler):
            raise ValueError("MCP goal task handler must be callable")
        if mcp_repo_search_handler is not None and not callable(mcp_repo_search_handler):
            raise ValueError("MCP repository search handler must be callable")
        if mcp_goal_handler is not None and not callable(mcp_goal_handler):
            raise ValueError("MCP goal handler must be callable")
        if mcp_goal_root is not None and (
            not isinstance(mcp_goal_root, str) or not mcp_goal_root
            or mcp_goal_root != mcp_goal_root.strip() or "\x00" in mcp_goal_root
            or len(mcp_goal_root) > 4096 or not _is_local_absolute_windows_path(mcp_goal_root)
        ):
            raise ValueError("MCP goal root must be a local absolute Windows path")
        if mcp_goal_root is not None and mcp_goal_handler is None:
            mcp_goal_handler = make_hub_goal_handler(
                hub_port=hub_port, goal_root=mcp_goal_root, api_token=hub_api_token,
                timeout=min(float(io_timeout), 120.0),
            )
        if mcp_goal_handler is not None and mcp_goal_root is None:
            raise ValueError("MCP goal handler requires an absolute repository root")
        self.windows_session_id = windows_session_id
        self.secret = bytes(secret)
        self.hub_port = hub_port
        self.hub_api_token = hub_api_token
        self.repository_root = repository_root
        self.io_timeout = float(io_timeout)
        self.mcp_status_handler = mcp_status_handler or _call_local_ai_status
        self.mcp_status_arguments_handler = mcp_status_arguments_handler or _call_local_ai_status
        self.mcp_repo_status_handler = mcp_repo_status_handler or _call_local_ai_repo_status
        self.mcp_goal_task_handler = mcp_goal_task_handler
        if repository_root is not None and mcp_goal_task_handler is None:
            self.mcp_goal_task_handler = _make_managed_goal_task_handler(
                hub_port=hub_port, repository_root=repository_root, api_token=hub_api_token, timeout=min(float(io_timeout), 120.0),
            )
        self.mcp_repo_search_handler = mcp_repo_search_handler
        self.mcp_goal_handler = mcp_goal_handler
        self.mcp_goal_root = mcp_goal_root
        self.pipe_ready = threading.Event()
        self._stop_event = threading.Event()
        self._mcp_session_state: dict[str, Any] = {"initialized": False}
        self._active_pipe_lock = threading.Lock()
        self._active_pipe_handle: int | None = None
        self._serve_error: BaseException | None = None

    def stop(self) -> None:
        """Cancel pending pipe I/O; the owning thread remains responsible for close."""
        self._stop_event.set()
        with self._active_pipe_lock:
            pipe_handle = self._active_pipe_handle
        if pipe_handle:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            kernel32.CancelIoEx.restype = wintypes.BOOL
            kernel32.CancelIoEx(wintypes.HANDLE(pipe_handle), None)

    def serve_forever(self) -> None:
        """Recreate the authenticated one-request pipe until stopped or an unknown error."""
        self._serve_error = None
        while not self._stop_event.is_set():
            try:
                self.serve_once()
            except BrokenPipeError:
                # A disconnected client invalidates this pipe instance, not the listener.
                if self._stop_event.is_set():
                    return
            except Exception as exc:
                if self._stop_event.is_set():
                    return
                self._serve_error = exc
                raise

    def serve_once(self) -> None:
        """Accept, authenticate, forward, frame and acknowledge one request."""
        if __import__("sys").platform != "win32":
            raise OSError("OpenCode named-pipe listener requires Windows")
        import win32api
        import win32pipe
        import win32security
        import ctypes
        from ctypes import wintypes

        host_token = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
        )
        try:
            host_logon_sid = _token_logon_sid(int(host_token))
        finally:
            win32api.CloseHandle(host_token)
        handle = _create_windows_opencode_pipe(self.pipe_name, self.appcontainer_sid)
        with self._active_pipe_lock:
            self._active_pipe_handle = int(handle)
        self.pipe_ready.clear()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class _OVERLAPPED(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_size_t),
                ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", wintypes.HANDLE),
            ]

        kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED)]
        kernel32.ConnectNamedPipe.restype = wintypes.BOOL
        kernel32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED)]
        kernel32.ReadFile.restype = wintypes.BOOL
        kernel32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED)]
        kernel32.WriteFile.restype = wintypes.BOOL
        kernel32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED), ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
        kernel32.GetOverlappedResult.restype = wintypes.BOOL
        kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED)]
        kernel32.CancelIoEx.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        pipe_handle = wintypes.HANDLE(int(handle))
        client_deadline: list[float | None] = [None]

        def begin_overlapped():
            event = kernel32.CreateEventW(None, True, False, None)
            if not event:
                raise ctypes.WinError(ctypes.get_last_error())
            operation = _OVERLAPPED()
            operation.hEvent = event
            return operation, event

        def wait_overlapped(operation, event, operation_name: str) -> int:
            deadline = client_deadline[0]
            remaining = self.io_timeout if deadline is None else deadline - time.monotonic()
            timeout_ms = max(0, int(remaining * 1000))
            result = kernel32.WaitForSingleObject(event, timeout_ms)
            if result == 258:  # WAIT_TIMEOUT
                kernel32.CancelIoEx(pipe_handle, ctypes.byref(operation))
                kernel32.WaitForSingleObject(event, 0xFFFFFFFF)
                raise TimeoutError(f"{operation_name} timed out")
            if result != 0:  # WAIT_OBJECT_0
                raise ctypes.WinError(ctypes.get_last_error())
            transferred = wintypes.DWORD(0)
            if not kernel32.GetOverlappedResult(
                pipe_handle, ctypes.byref(operation), ctypes.byref(transferred), False
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            return transferred.value

        try:
            if self._stop_event.is_set():
                return
            operation, event = begin_overlapped()
            try:
                connected = kernel32.ConnectNamedPipe(pipe_handle, ctypes.byref(operation))
                error = 0 if connected else ctypes.get_last_error()
                if not connected and error == 535:  # ERROR_PIPE_CONNECTED
                    pass
                elif not connected and error == 997:  # ERROR_IO_PENDING
                    self.pipe_ready.set()
                    if self._stop_event.is_set():
                        kernel32.CancelIoEx(pipe_handle, None)
                    wait_overlapped(operation, event, "named-pipe connection")
                elif not connected:
                    raise ctypes.WinError(error)
            finally:
                win32api.CloseHandle(event)
            self.pipe_ready.set()
            if self._stop_event.is_set():
                return
            client_deadline[0] = time.monotonic() + self.io_timeout

            def read_some(limit: int) -> bytes:
                buffer = ctypes.create_string_buffer(limit)
                transferred = wintypes.DWORD(0)
                operation, event = begin_overlapped()
                try:
                    complete = kernel32.ReadFile(
                        pipe_handle, buffer, limit, ctypes.byref(transferred), ctypes.byref(operation)
                    )
                    error = 0 if complete else ctypes.get_last_error()
                    if not complete and error == 997:
                        transferred.value = wait_overlapped(operation, event, "named-pipe read")
                    elif not complete:
                        raise ctypes.WinError(error)
                    if transferred.value == 0:
                        raise ConnectionError("named-pipe client disconnected")
                    return buffer.raw[:transferred.value]
                finally:
                    win32api.CloseHandle(event)

            def read_exact(length: int) -> bytes:
                result = bytearray()
                while len(result) < length:
                    result.extend(read_some(min(4096, length - len(result))))
                return bytes(result)

            # Windows cannot impersonate a named-pipe client until it has written
            # data. Read only the fixed-size nonce before impersonation; do not
            # parse or forward anything until identity and nonce both pass.
            observed_secret = read_exact(SESSION_SECRET_BYTES)
            impersonated = False
            token = None
            try:
                win32security.ImpersonateNamedPipeClient(handle)
                impersonated = True
                token = win32security.OpenThreadToken(
                    win32api.GetCurrentThread(), win32security.TOKEN_QUERY, True
                )
                observed_sid = _token_appcontainer_sid(int(token))
                observed_session = win32security.GetTokenInformation(token, win32security.TokenSessionId)
                observed_logon_sid = _token_logon_sid(int(token))
                if not verify_client_identity(
                    observed_sid, self.appcontainer_sid, observed_session,
                    self.windows_session_id, observed_logon_sid, host_logon_sid,
                ):
                    raise PermissionError("named-pipe client identity did not match this session")
            finally:
                try:
                    if token is not None:
                        win32api.CloseHandle(token)
                finally:
                    if impersonated:
                        win32security.RevertToSelf()

            def write_all(payload: bytes) -> None:
                offset = 0
                while offset < len(payload):
                    chunk = payload[offset:]
                    buffer = ctypes.create_string_buffer(chunk, len(chunk))
                    transferred = wintypes.DWORD(0)
                    operation, event = begin_overlapped()
                    try:
                        complete = kernel32.WriteFile(
                            pipe_handle, buffer, len(chunk), ctypes.byref(transferred), ctypes.byref(operation)
                        )
                        error = 0 if complete else ctypes.get_last_error()
                        if not complete and error == 997:
                            transferred.value = wait_overlapped(operation, event, "named-pipe write")
                        elif not complete:
                            raise ctypes.WinError(error)
                        if transferred.value == 0:
                            raise ConnectionError("named-pipe client closed while receiving a response")
                        offset += transferred.value
                    finally:
                        win32api.CloseHandle(event)

            if not verify_session_secret(observed_secret, self.secret):
                raise PermissionError("named-pipe session secret did not match")
            request = _read_pipe_http_request(read_some, read_exact)
            request_line = request.partition(b"\r\n")[0]
            if request_line == b"POST /mcp HTTP/1.1":
                payload = parse_hub_mcp_request(request)
                rpc_response = dispatch_managed_mcp_request(
                    payload, self.mcp_status_arguments_handler, session_state=self._mcp_session_state,
                    repo_status_handler=self.mcp_repo_status_handler,
                    goal_task_handler=self.mcp_goal_task_handler,
                    repository_root=self.repository_root,
                )
                if rpc_response is None:
                    status, content_type, response_body = 204, "application/json", b""
                else:
                    status, content_type = 200, "application/json; charset=utf-8"
                    response_body = json.dumps(
                        rpc_response, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                    ).encode("utf-8")
                    if len(response_body) > MAX_MCP_RESPONSE_BYTES:
                        raise ValueError("MCP response exceeds the permitted length")
            elif request_line == b"POST /api/opencode/mcp HTTP/1.1":
                status, content_type, response_body = handle_hub_mcp_request(
                    request, status_handler=self.mcp_status_handler,
                    repo_search_handler=self.mcp_repo_search_handler,
                    goal_handler=self.mcp_goal_handler, goal_root=self.mcp_goal_root,
                )
            elif request_line == b"GET /api/live/status?light=1 HTTP/1.1":
                parse_hub_status_request(request)
                status, content_type, response_body = forward_hub_status(
                    hub_port=self.hub_port, api_token=self.hub_api_token,
                    timeout=min(self.io_timeout, 5.0),
                )
            else:
                body = parse_hub_chat_request(request)
                status, content_type, response_body = forward_hub_chat(
                    body, hub_port=self.hub_port, api_token=self.hub_api_token,
                    repository_root=self.repository_root, timeout=self.io_timeout
                )
            for frame in frame_http_response(status, content_type, response_body):
                write_all(frame)
            if read_exact(1) != b"\x06":
                raise PermissionError("named-pipe response acknowledgement is invalid")
        finally:
            with self._active_pipe_lock:
                self._active_pipe_handle = None
            try:
                win32pipe.DisconnectNamedPipe(handle)
            except Exception:
                pass
            win32api.CloseHandle(handle)


def _read_pipe_http_request(read_some, read_exact) -> bytes:
    """Read one HTTP request from a byte pipe without consuming extra bytes."""
    raw = bytearray()
    header_end = -1
    while header_end < 0:
        if len(raw) >= MAX_HTTP_HEADER_BYTES + 4:
            raise ValueError("HTTP request header exceeds the permitted length")
        raw.extend(read_some(min(4096, MAX_HTTP_HEADER_BYTES + 4 - len(raw))))
        marker = raw.find(b"\r\n\r\n")
        if marker >= 0:
            header_end = marker + 4
    head = bytes(raw[:header_end - 4])
    if len(head) > MAX_HTTP_HEADER_BYTES:
        raise ValueError("HTTP request header exceeds the permitted length")
    request_line = head.split(b"\r\n", 1)[0]
    is_status_get = request_line == b"GET /api/live/status?light=1 HTTP/1.1"
    content_lengths = []
    for line in head.split(b"\r\n")[1:]:
        if b":" not in line:
            continue
        key, value = line.split(b":", 1)
        if key.strip().lower() == b"content-length":
            content_lengths.append(value.strip())
    if is_status_get and not content_lengths:
        if len(raw) != header_end:
            raise ValueError("unexpected bytes after a bodyless status request")
        return bytes(raw)
    if is_status_get and len(content_lengths) == 1 and content_lengths[0].isdigit() and int(content_lengths[0]) == 0:
        if len(raw) != header_end:
            raise ValueError("unexpected bytes after a bodyless status request")
        return bytes(raw)
    if len(content_lengths) != 1 or not content_lengths[0].isdigit():
        raise ValueError("HTTP content length is invalid")
    expected = int(content_lengths[0])
    body_limit = MAX_MCP_REQUEST_BYTES if request_line == b"POST /mcp HTTP/1.1" else MAX_HTTP_BODY_BYTES
    if not 1 <= expected <= body_limit:
        raise ValueError("HTTP body length exceeds the permitted length")
    total = header_end + expected
    if len(raw) > total:
        raise ValueError("unexpected bytes after the HTTP request body")
    if len(raw) < total:
        raw.extend(read_exact(total - len(raw)))
    return bytes(raw)
