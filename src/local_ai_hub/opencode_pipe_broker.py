"""Small, fail-closed primitives for the managed OpenCode pipe broker."""

from __future__ import annotations

import hmac
import hashlib
import http.client
import json
import ntpath
import re
import time
import threading
from collections.abc import Callable
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
from typing import Any
>>>>>>> origin/feat/native-desktop-hub
=======
from typing import Any
>>>>>>> origin/feat/git-change-intelligence
=======
from typing import Any
>>>>>>> codex/pr9-v4-clean-publish
=======
from typing import Any
>>>>>>> codex/pr9-v4-completion


MAX_PIPE_FRAME_BYTES = 65_536
SESSION_SECRET_BYTES = 32
MAX_HTTP_HEADER_BYTES = 16_384
MAX_HTTP_BODY_BYTES = 4 * 1024 * 1024
MAX_HUB_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_MCP_REQUEST_BYTES = 65_536
MAX_MCP_RESPONSE_BYTES = 65_536
MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_STATUS_TOOL_NAME = "local_ai_status"
<<<<<<< HEAD
<<<<<<< HEAD
MCP_REPO_TOOL_NAME = "local_ai_repo"
MCP_GOAL_TASK_TOOL_NAME = "local_ai_goal_task"
=======
>>>>>>> origin/feat/git-change-intelligence
=======
MCP_REPO_TOOL_NAME = "local_ai_repo"
MCP_GOAL_TASK_TOOL_NAME = "local_ai_goal_task"
>>>>>>> codex/pr9-v4-completion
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
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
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
    "description": "Create, inspect, checkpoint, resume, cancel, or receipt-gated complete a task bound to this OpenCode session and managed project.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["create", "get", "checkpoint", "resume", "cancel", "complete", "verify"]},
            "task_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "goal": {"type": "string", "minLength": 1, "maxLength": 2048},
            "acceptance_criteria": {
                "type": "array", "minItems": 1, "maxItems": 32,
                "items": {"type": "string", "minLength": 1, "maxLength": 512},
            },
            "checkpoint": {"type": "object"},
            "alias": {"type": "string", "minLength": 1, "maxLength": 128},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}


def _valid_goal_task_arguments(arguments: Any) -> bool:
    if not isinstance(arguments, dict):
        return False
    action = arguments.get("action")
    task_id = arguments.get("task_id")
    if (not isinstance(task_id, str) or not task_id or task_id != task_id.strip()
            or "\x00" in task_id or len(task_id) > 128):
        return False
    if action == "create":
        criteria = arguments.get("acceptance_criteria")
        return (
            set(arguments) == {"action", "task_id", "goal", "acceptance_criteria"}
            and isinstance(arguments.get("goal"), str)
            and bool(arguments["goal"].strip())
            and len(arguments["goal"]) <= 2048
            and isinstance(criteria, list)
            and 1 <= len(criteria) <= 32
            and all(isinstance(item, str) and item.strip() and len(item) <= 512 for item in criteria)
        )
    if action == "checkpoint":
        checkpoint = arguments.get("checkpoint")
        required = {"phase", "next_action", "affected_paths", "evidence_ids", "blockers", "state_data"}
        if (set(arguments) != {"action", "task_id", "checkpoint"}
                or not isinstance(checkpoint, dict) or set(checkpoint) != required
                or not isinstance(checkpoint.get("phase"), str) or not checkpoint["phase"].strip()
                or not isinstance(checkpoint.get("next_action"), str) or not checkpoint["next_action"].strip()
                or not isinstance(checkpoint.get("state_data"), dict)):
            return False
        if any(not isinstance(checkpoint.get(field), list) or
               any(not isinstance(item, str) or len(item) > 1024 for item in checkpoint[field])
               for field in ("affected_paths", "evidence_ids", "blockers")):
            return False
        try:
            return len(json.dumps(checkpoint, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")) <= 16_384
        except (TypeError, ValueError):
            return False
    if action == "verify":
        alias = arguments.get("alias")
        return (
            set(arguments) == {"action", "task_id", "alias"}
            and isinstance(alias, str)
            and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", alias) is not None
        )
    return action in {"get", "resume", "cancel", "complete"} and set(arguments) == {"action", "task_id"}


def _task_is_bound_to_opencode_session(
    task: Any, *, task_id: str, session_id: str, repository_root: str,
) -> bool:
    if not isinstance(task, dict) or task.get("task_id") != task_id or task.get("owner") != "opencode-local":
        return False
    context = task.get("context")
    contract = task.get("contract")
    checkpoint = task.get("checkpoint")
    scope = checkpoint.get("state_data", {}).get("_agent_task_scope") if isinstance(checkpoint, dict) else None
    criteria = contract.get("acceptance_criteria") if isinstance(contract, dict) else None
    return (
        task.get("repo_root") == repository_root
        and isinstance(context, dict) and context.get("session_id") == session_id
        and isinstance(contract, dict) and isinstance(contract.get("goal"), str) and bool(contract["goal"])
        and isinstance(criteria, list) and all(isinstance(item, str) for item in criteria)
        and isinstance(scope, dict) and scope.get("version") == 2 and scope.get("repo_root") == repository_root
    )


def _task_operation_key(action: str, task_id: str, session_id: str, root: str, payload: dict[str, Any], task: dict[str, Any] | None = None) -> str:
    canonical = json.dumps(
        {"action": action, "task_id": task_id, "session_id": session_id, "root": root,
         "payload": payload, "task": task},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    )
    return "opencode-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _call_local_ai_goal_task(arguments: dict[str, Any], session_id: str, repository_root: str) -> dict[str, Any]:
    """Run a typed task API operation without starting the Hub service."""
    action = arguments.get("action") if isinstance(arguments, dict) else ""
    if (not _valid_goal_task_arguments(arguments) or not isinstance(session_id, str)
            or not session_id or session_id != session_id.strip() or "\x00" in session_id
            or len(session_id) > 128 or not _is_local_absolute_windows_path(repository_root)):
        return {"success": False, "error": "invalid managed task request", "terminal": True, "retryable": False}
    task_id = arguments["task_id"]
    mutating = action != "get"
    client = None
    try:
        from .client import HubClient

        client = HubClient(auto_start=False)
        client.agent = "opencode-local"
        client.max_request_timeout = min(client.max_request_timeout, 30.0)
        if action == "create":
            contract = {"goal": arguments["goal"], "acceptance_criteria": arguments["acceptance_criteria"]}
            result = client.coord(
                action="task_create", root=repository_root, repo_root=repository_root,
                task_id=task_id, contract=contract,
                context={"session_id": session_id},
                idempotency_key=_task_operation_key(action, task_id, session_id, repository_root, contract),
                response_budget_tokens=3072,
            )
            expected_status = "planned"
        else:
            current_result = client.coord(
                action="task_get", root=repository_root, task_id=task_id, response_budget_tokens=3072,
            )
            current = current_result.get("task") if isinstance(current_result, dict) else None
            if not isinstance(current_result, dict) or current_result.get("success") is not True:
                return current_result if isinstance(current_result, dict) else {"success": False, "error": "Hub task lookup failed"}
            if not _task_is_bound_to_opencode_session(
                current, task_id=task_id, session_id=session_id, repository_root=repository_root,
            ):
                return {"success": False, "error": "task/session binding did not match", "terminal": True, "retryable": False}
            if action == "get":
                return current_result
            key = _task_operation_key(action, task_id, session_id, repository_root, arguments, current)
            if action == "verify":
                # shortcut: attempts deduplicate per checkpoint; record a new checkpoint before rerunning an alias.
                request_id = hashlib.sha256(key.encode("ascii")).hexdigest()[:32]
                return client.post(
                    "/api/agent-state/verification",
                    {"action": "project_command", "root": repository_root, "task_id": task_id,
                     "session_id": session_id, "alias": arguments["alias"]},
                    timeout=30.0, request_id=request_id,
                )
            elif action == "checkpoint":
                result = client.coord(
                    action="task_checkpoint", root=repository_root, task_id=task_id,
                    checkpoint=arguments["checkpoint"], idempotency_key=key, response_budget_tokens=3072,
                    expected_binding={"goal": current["contract"]["goal"], "session_id": session_id},
                    expected_root=repository_root,
                    expected_criteria=current["contract"]["acceptance_criteria"],
                )
                expected_status = None
            elif action == "resume":
                result = client.coord(
                    action="task_resume", root=repository_root, task_id=task_id,
                    idempotency_key=key, response_budget_tokens=3072,
                    expected_binding={"goal": current["contract"]["goal"], "session_id": session_id},
                    expected_root=repository_root,
                    expected_criteria=current["contract"]["acceptance_criteria"],
                )
                expected_status = None
            elif action == "cancel":
                result = client.coord(
                    action="task_transition", root=repository_root, task_id=task_id, status="cancelled",
                    expected_binding={"goal": current["contract"]["goal"], "session_id": session_id},
                    expected_root=repository_root,
                    expected_criteria=current["contract"]["acceptance_criteria"],
                    idempotency_key=key, response_budget_tokens=3072,
                )
                expected_status = "cancelled"
            else:
                result = client.coord(
                    action="task_complete", root=repository_root, task_id=task_id,
                    expected_binding={"goal": current["contract"]["goal"], "session_id": session_id},
                    expected_root=repository_root,
                    expected_criteria=current["contract"]["acceptance_criteria"],
                    idempotency_key=key, response_budget_tokens=3072,
                )
                expected_status = "completed"
        task = result.get("task") if isinstance(result, dict) else None
        if (not isinstance(result, dict) or result.get("success") is not True
                or not _task_is_bound_to_opencode_session(
                    task, task_id=task_id, session_id=session_id, repository_root=repository_root,
                ) or (expected_status is not None and task.get("status") != expected_status)):
            return {"success": False, "outcome_unknown": mutating,
                    "error": "Hub task operation was not confirmed against the bound session"}
        return result
    except Exception:
        return {"success": False, "outcome_unknown": mutating, "error": "Hub task operation was not confirmed"}
    finally:
        if client is not None:
            client.close()
<<<<<<< HEAD
=======
>>>>>>> origin/feat/git-change-intelligence
=======
>>>>>>> codex/pr9-v4-completion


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
_APPCONTAINER_SID = re.compile(r"S-1-15-2-(?:0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*))*\Z")
_ANY_SID = re.compile(r"S-1-(?:0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*))*\Z")
_LOGON_SID = re.compile(r"S-1-5-5-(?:0|[1-9][0-9]*)-(?:0|[1-9][0-9]*)\Z")
_SESSION_ID = re.compile(r"[0-9a-f]{32}\Z")


def build_pipe_name(session_id: str) -> str:
    """Return an unqualified per-session pipe path for the AppContainer bridge."""
    if not isinstance(session_id, str) or _SESSION_ID.fullmatch(session_id) is None:
        raise ValueError("invalid session ID")
    return rf"\\.\pipe\lah-opencode-{session_id}"


def _appcontainer_sid(value: object) -> str:
    if (not isinstance(value, str) or len(value) > 184
            or _APPCONTAINER_SID.fullmatch(value) is None):
        raise ValueError("expected an AppContainer SID")
    return value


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


def parse_hub_chat_request(raw: bytes) -> bytes:
    """Validate one bounded OpenCode request and return only its JSON body.

    The caller must construct a new HTTP request to the fixed Hub origin and
    `/api/chat/completions` path. Incoming Host and hop-by-hop headers are never
    returned or forwarded.
    """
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
    if request_line != "POST /api/chat/completions HTTP/1.1":
        raise ValueError("HTTP route is not allowed")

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
<<<<<<< HEAD
<<<<<<< HEAD
    repo_status_handler: Callable[[str], Any] | None = None,
    goal_task_handler: Callable[[dict[str, Any], str, str], Any] | None = None,
    repository_root: str | None = None,
) -> dict[str, Any] | None:
    """Implement a deliberately narrow MCP surface for one managed session.

    Only initialize, initialized notification, tools/list, local_ai_status,
    fixed-root read-only local_ai_repo git_status, and the typed session-bound
    local_ai_goal_task capability are reachable. All else fails closed.
=======
) -> dict[str, Any] | None:
    """Implement a deliberately narrow MCP surface for one managed session.

    Only initialize, initialized notification, tools/list and local_ai_status are
    reachable. All other tools and protocol methods fail closed.
>>>>>>> origin/feat/git-change-intelligence
=======
    repo_status_handler: Callable[[str], Any] | None = None,
    goal_task_handler: Callable[[dict[str, Any], str, str], Any] | None = None,
    repository_root: str | None = None,
) -> dict[str, Any] | None:
    """Implement a deliberately narrow MCP surface for one managed session.

    Only initialize, initialized notification, tools/list, local_ai_status,
    fixed-root read-only local_ai_repo git_status, and the typed session-bound
    local_ai_goal_task capability are reachable. All else fails closed.
>>>>>>> codex/pr9-v4-completion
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
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
        tools = [MCP_STATUS_TOOL_SCHEMA]
        if repo_status_handler is not None and repository_root is not None:
            tools.append(MCP_REPO_TOOL_SCHEMA)
        if goal_task_handler is not None and repository_root is not None:
            tools.append(MCP_GOAL_TASK_TOOL_SCHEMA)
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": tools}}
<<<<<<< HEAD
=======
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": [MCP_STATUS_TOOL_SCHEMA]}}
>>>>>>> origin/feat/git-change-intelligence
=======
>>>>>>> codex/pr9-v4-completion

    if method == "tools/call":
        if state.get("initialized") is not True:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32002, "message": "Server not initialized"}}
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
        if set(params) - {"name", "arguments", "_meta"} or not {"name", "arguments"}.issubset(params):
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": "Invalid tool parameters"}}
        opencode_session_id = None
        if "_meta" in params:
            metadata = params["_meta"]
            session_id = metadata.get("ai.opencode/sessionID") if isinstance(metadata, dict) else None
            if (not isinstance(metadata, dict) or set(metadata) != {"ai.opencode/sessionID"}
                    or not isinstance(session_id, str) or not session_id
                    or session_id != session_id.strip() or "\x00" in session_id or len(session_id) > 128):
                return {"jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32602, "message": "Invalid OpenCode session metadata"}}
            opencode_session_id = session_id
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
                    or not isinstance(opencode_session_id, str)
                    or not _valid_goal_task_arguments(arguments)):
                return {"jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32602, "message": "Invalid or unavailable session-bound task request"}}
            handler = lambda safe: goal_task_handler(safe, opencode_session_id, repository_root)
            safe_arguments = dict(arguments)
            error_label = MCP_GOAL_TASK_TOOL_NAME
        else:
<<<<<<< HEAD
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "Tool is unavailable"}}
        try:
            result = handler(safe_arguments)
            if not isinstance(result, dict):
                raise TypeError("managed MCP handler returned a non-object")
            encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if len(encoded.encode("utf-8")) > MAX_MCP_RESPONSE_BYTES - 512:
                raise ValueError("managed MCP response exceeds limit")
        except Exception:
            return {"jsonrpc": "2.0", "id": request_id, "result": {
                "content": [{"type": "text", "text": f"{error_label} failed"}], "isError": True,
=======
        if set(params) != {"name", "arguments"} or params.get("name") != MCP_STATUS_TOOL_NAME:
=======
>>>>>>> codex/pr9-v4-completion
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "Tool is unavailable"}}
        try:
            result = handler(safe_arguments)
            if not isinstance(result, dict):
                raise TypeError("managed MCP handler returned a non-object")
            encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if len(encoded.encode("utf-8")) > MAX_MCP_RESPONSE_BYTES - 512:
                raise ValueError("managed MCP response exceeds limit")
        except Exception:
            return {"jsonrpc": "2.0", "id": request_id, "result": {
<<<<<<< HEAD
                "content": [{"type": "text", "text": "local_ai_status failed"}], "isError": True,
>>>>>>> origin/feat/git-change-intelligence
=======
                "content": [{"type": "text", "text": f"{error_label} failed"}], "isError": True,
>>>>>>> codex/pr9-v4-completion
            }}
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "content": [{"type": "text", "text": encoded}],
            "isError": False,
        }}

    return {"jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": "Method is unavailable"}}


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


def _call_local_ai_status(arguments: dict[str, Any]) -> dict[str, Any]:
    """Invoke the Hub's read-only status tool; the broker never dispatches other tools."""
    from .mcp_tools_status import local_ai_status

    return local_ai_status(**arguments)


<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
def _call_local_ai_repo_status(repository_root: str) -> dict[str, Any]:
    """Read repository status for the fixed project root; expose no caller path."""
    from .mcp_tools_repo import local_ai_repo

    return local_ai_repo(action="git_status", root=repository_root)


<<<<<<< HEAD
=======
>>>>>>> origin/feat/git-change-intelligence
=======
>>>>>>> codex/pr9-v4-completion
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
        mcp_status_handler: Callable[[dict[str, Any]], Any] | None = None,
<<<<<<< HEAD
<<<<<<< HEAD
        mcp_repo_status_handler: Callable[[str], Any] | None = None,
        mcp_goal_task_handler: Callable[[dict[str, Any], str, str], Any] | None = None,
=======
>>>>>>> origin/feat/git-change-intelligence
=======
        mcp_repo_status_handler: Callable[[str], Any] | None = None,
        mcp_goal_task_handler: Callable[[dict[str, Any], str, str], Any] | None = None,
>>>>>>> codex/pr9-v4-completion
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
        self.windows_session_id = windows_session_id
        self.secret = bytes(secret)
        self.hub_port = hub_port
        self.hub_api_token = hub_api_token
        self.repository_root = repository_root
        self.io_timeout = float(io_timeout)
        self.mcp_status_handler = mcp_status_handler or _call_local_ai_status
<<<<<<< HEAD
<<<<<<< HEAD
        self.mcp_repo_status_handler = mcp_repo_status_handler or _call_local_ai_repo_status
        self.mcp_goal_task_handler = mcp_goal_task_handler or _call_local_ai_goal_task
=======
>>>>>>> origin/feat/git-change-intelligence
=======
        self.mcp_repo_status_handler = mcp_repo_status_handler or _call_local_ai_repo_status
        self.mcp_goal_task_handler = mcp_goal_task_handler or _call_local_ai_goal_task
>>>>>>> codex/pr9-v4-completion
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
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
                    payload, self.mcp_status_handler, session_state=self._mcp_session_state,
                    repo_status_handler=self.mcp_repo_status_handler,
                    goal_task_handler=self.mcp_goal_task_handler,
                    repository_root=self.repository_root,
<<<<<<< HEAD
=======
                    payload, self.mcp_status_handler, session_state=self._mcp_session_state
>>>>>>> origin/feat/git-change-intelligence
=======
>>>>>>> codex/pr9-v4-completion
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
    content_lengths = []
    for line in head.split(b"\r\n")[1:]:
        if b":" not in line:
            continue
        key, value = line.split(b":", 1)
        if key.strip().lower() == b"content-length":
            content_lengths.append(value.strip())
    if len(content_lengths) != 1 or not content_lengths[0].isdigit():
        raise ValueError("HTTP content length is invalid")
    expected = int(content_lengths[0])
    request_line = head.split(b"\r\n", 1)[0]
    body_limit = MAX_MCP_REQUEST_BYTES if request_line == b"POST /mcp HTTP/1.1" else MAX_HTTP_BODY_BYTES
    if not 1 <= expected <= body_limit:
        raise ValueError("HTTP body length exceeds the permitted length")
    total = header_end + expected
    if len(raw) > total:
        raise ValueError("unexpected bytes after the HTTP request body")
    if len(raw) < total:
        raw.extend(read_exact(total - len(raw)))
    return bytes(raw)
