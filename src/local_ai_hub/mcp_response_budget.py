from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
import math
import re
import threading
from typing import Any
import weakref

from .mcp_context_guard import get_mcp_server_module
from .projection import EVIDENCE_PROVENANCE_FIELDS, has_evidence_provenance, mark_evidence_projection_partial
from .token_accounting import _projection_raw_tokens
from .batch_contract import BATCH_RECOVERY_FIELDS as _BATCH_RECOVERY_FIELDS
from .search_page_metadata import exact_search_metadata


# Evidence pages are a source receipt, not a generic artifact summary. The
# range belongs to the stored evidence, while offset/next_offset page its text.
EVIDENCE_PAGE_FIELDS = (
    "success", "evidence_id", "root", "path", "file_sha256", "start_line", "end_line",
    "stale", "source_verified", "text", "slices", "offset", "next_offset", "total_chars",
    "partial", "truncated", "complete", "has_more", "budget_limited", "requested_max_chars", "effective_max_chars",
)


def is_evidence_page(value: Any, tool: str, action: Any) -> bool:
    return (
        tool == "local_ai_artifact" and action in (None, "", "get", "slice")
        and isinstance(value, dict) and value.get("success") is True
        and isinstance(value.get("evidence_id"), str) and "artifact_id" not in value
    )


# Binary MCP calls request stored metadata only. Never return inline bytes or
# imply this receipt reverified the underlying payload digest.
BINARY_ARTIFACT_METADATA_FIELDS = ("success", "artifact_id", "kind", "mime_type", "encoding",
                                   "size_bytes", "sha256", "identity", "binary_payload", "request_id")
_BINARY_ARTIFACT_POINTER = "available through /api/artifact/get with binary=true"


def is_binary_artifact_metadata(value: Any, tool: str, arguments: dict[str, Any]) -> bool:
    return (tool == "local_ai_artifact" and arguments.get("action") in (None, "", "get", "slice")
            and arguments.get("binary") is True and isinstance(value, dict) and value.get("success") is True)


def binary_artifact_metadata_receipt(value: dict[str, Any], artifact_id: Any) -> dict[str, Any] | None:
    kind, mime = value.get("kind"), value.get("mime_type")
    size, digest, identity = value.get("size_bytes"), value.get("sha256"), value.get("identity")
    if (value.get("success") is not True or not isinstance(artifact_id, str) or not artifact_id
            or value.get("artifact_id") != artifact_id or not isinstance(kind, str)
            or not isinstance(mime, str) or not (mime.startswith("image/") or mime == "application/octet-stream")
            or value.get("encoding") != "base64" or type(size) is not int or size < 0
            or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            or not isinstance(identity, dict) or type(identity.get("size_bytes")) is not int
            or any(key in value for key in ("data_base64", "blob", "binary_data", "text", "slices"))
            or value.get("binary_payload", _BINARY_ARTIFACT_POINTER) != _BINARY_ARTIFACT_POINTER):
        return None
    # The current store publishes these exact six identity fields. Unknown
    # extensions are not a license to send more artifact data to the agent.
    expected = {"artifact_id": artifact_id, "kind": kind, "mime_type": mime,
                "encoding": "base64", "size_bytes": size, "checksum": digest}
    if any(identity.get(key) != item for key, item in expected.items()):
        return None
    receipt = {"success": True, **{key: item for key, item in expected.items() if key != "checksum"},
               "sha256": digest, "identity": expected, "binary_payload": _BINARY_ARTIFACT_POINTER}
    request_id = value.get("request_id")
    if isinstance(request_id, str) and request_id and len(request_id) <= 160 and not any(
            ord(char) < 32 or ord(char) == 127 for char in request_id):
        receipt["request_id"] = request_id
    return receipt


def invalid_binary_artifact_metadata() -> dict[str, Any]:
    return {"success": False, "status_code": 502, "terminal": True, "retryable": False,
            "error": "Artifact server returned invalid binary metadata. Update or repair Hub runtime."}


# File inventory rows are complete relative paths from a single backend page.
# Generic text/list clipping must never advance its offset over omitted rows.
FILE_PAGE_FIELDS = ("success", "root", "pattern", "files", "count", "total_matches",
                    "limit", "offset", "has_more")


def is_file_page(value: Any, tool: str, action: Any) -> bool:
    return (tool == "local_ai_repo" and action == "find_files"
            and isinstance(value, dict) and value.get("success") is True)


def valid_file_page(value: dict[str, Any]) -> bool:
    from .search_pagination import MAX_PAGE_SIZE, MAX_PAGE_WINDOW

    if any(key not in value for key in FILE_PAGE_FIELDS):
        return False
    files = value["files"]
    if (value["success"] is not True or not isinstance(files, list)
            or any(not isinstance(path, str) or not path or "\x00" in path for path in files)
            or any(not isinstance(value[key], str) or not value[key] for key in ("root", "pattern"))
            or any(type(value[key]) is not int for key in ("count", "total_matches", "limit", "offset"))
            or not 1 <= value["limit"] <= MAX_PAGE_SIZE or not 0 <= value["offset"] < MAX_PAGE_WINDOW
            or value["total_matches"] < 0 or type(value["has_more"]) is not bool):
        return False
    expected = min(value["limit"], max(0, value["total_matches"] - value["offset"]))
    return (len(files) == value["count"] == expected
            and value["has_more"] is (value["offset"] + expected < value["total_matches"]))


def file_page_prefix(value: dict[str, Any], count: int) -> dict[str, Any]:
    from .search_pagination import MAX_PAGE_WINDOW

    page = {key: value[key] for key in FILE_PAGE_FIELDS}
    end = page["offset"] + count
    more = end < page["total_matches"]
    page.update(files=value["files"][:count], count=count, has_more=more,
                truncated=count < len(value["files"]),
                next_offset=end if more and count and end < MAX_PAGE_WINDOW else None)
    if more and page["next_offset"] is None:
        page["continuation_reason"] = "page_window_limit"
    request_id = value.get("request_id")
    if isinstance(request_id, str) and request_id and len(request_id) <= 160 and not any(
            ord(char) < 32 or ord(char) == 127 for char in request_id):
        page["request_id"] = request_id
    return page


def invalid_file_page() -> dict[str, Any]:
    return {"success": False, "status_code": 502, "terminal": True, "retryable": False,
            "error": "File inventory server returned an invalid page receipt. Update or repair Hub runtime."}


# Workspace inventory is a list of identities, not arbitrary retrieval text.
WORKSPACE_PAGE_FIELDS = ("success", "workspaces", "total", "limit", "offset", "count",
                         "has_more", "next_offset", "truncated", "continuation_reason")
_WORKSPACE_COUNTS = ("chunks", "files", "chunked_files", "index_generation", "read_uncertain_files", "route_epoch")
_WORKSPACE_FLAGS = ("coverage_observed", "coverage_unknown", "fully_indexed")
_WORKSPACE_ROUTE_FIELDS = ("active_profile", "route_status", "route_observation_scope")


def is_workspace_page(value: Any, tool: str, action: Any) -> bool:
    return (tool == "local_ai_rag" and action == "list" and isinstance(value, dict)
            and value.get("success") is True)


def _workspace_row(value: Any) -> dict[str, Any] | None:
    """Only the published workspace identity, coverage and registration observation."""
    if not isinstance(value, dict):
        return None
    workspace = value.get("workspace_id")
    registration = value.get("registration_status")
    if (not isinstance(workspace, str) or not workspace or "\x00" in workspace
            or registration not in ("registered", "unregistered", "unknown")
            or any(field not in value for field in ("chunks", "files"))):
        return None
    row = {"workspace_id": workspace, "registration_status": registration}
    for key in _WORKSPACE_COUNTS:
        if key in value:
            item = value[key]
            if item is not None and (type(item) is not int or item < 0):
                return None
            row[key] = item
    for key in _WORKSPACE_FLAGS:
        if key in value:
            if type(value[key]) is not bool:
                return None
            row[key] = value[key]
    for key in _WORKSPACE_ROUTE_FIELDS:
        if key in value:
            if not isinstance(value[key], str):
                return None
            row[key] = value[key]
    if registration == "registered":
        preprocessing = value.get("preprocessing")
        updated_at = preprocessing.get("updated_at") if isinstance(preprocessing, dict) else None
        if (not isinstance(value.get("root"), str) or not value["root"] or "\x00" in value["root"]
                or not isinstance(value.get("project"), str) or "root_available" not in value
                or (value["root_available"] is not None and type(value["root_available"]) is not bool)
                or not isinstance(preprocessing, dict)
                or not all(isinstance(preprocessing.get(key), str) for key in ("status", "phase"))
                or type(updated_at) not in (int, float)
                or (type(updated_at) is float and not math.isfinite(updated_at))):
            return None
        row.update(root=value["root"], project=value["project"], root_available=value["root_available"],
                   preprocessing={key: preprocessing[key] for key in ("status", "phase", "updated_at")})
    elif any(key in value for key in ("root", "project", "root_available", "preprocessing")):
        # An unregistered or ambiguous workspace is not an authoritative root.
        return None
    return row


def workspace_page_receipt(value: dict[str, Any], *, limit: int, offset: int) -> dict[str, Any] | None:
    from .rag_constants import RAG_WORKSPACE_MAX_LIMIT, RAG_WORKSPACE_MAX_OFFSET

    if (value.get("success") is not True or not isinstance(value.get("workspaces"), list)
            or any(type(value.get(k)) is not int for k in ("total", "limit", "offset"))
            or value["limit"] != limit or value["offset"] != offset
            or not 1 <= limit <= RAG_WORKSPACE_MAX_LIMIT or not 0 <= offset <= RAG_WORKSPACE_MAX_OFFSET
            or value["total"] < 0
            or len(value["workspaces"]) != min(limit, max(0, value["total"] - offset))):
        return None
    rows = [_workspace_row(row) for row in value["workspaces"]]
    if any(row is None for row in rows) or len({row["workspace_id"] for row in rows}) != len(rows):
        return None
    page = {"success": True, "workspaces": rows, "total": value["total"], "limit": limit, "offset": offset}
    request_id = value.get("request_id")
    if isinstance(request_id, str) and request_id and len(request_id) <= 160 and not any(
            ord(char) < 32 or ord(char) == 127 for char in request_id):
        page["request_id"] = request_id
    return page


def workspace_page_prefix(value: dict[str, Any], count: int) -> dict[str, Any]:
    from .rag_constants import RAG_WORKSPACE_MAX_OFFSET

    page = {key: value[key] for key in ("success", "total", "limit", "offset")}
    end = page["offset"] + count
    more = end < page["total"]
    page.update(workspaces=value["workspaces"][:count], count=count, has_more=more,
                truncated=count < len(value["workspaces"]),
                next_offset=end if more and count and end <= RAG_WORKSPACE_MAX_OFFSET else None)
    if more and page["next_offset"] is None:
        page["continuation_reason"] = "page_window_limit"
    if "request_id" in value:
        page["request_id"] = value["request_id"]
    return page


def invalid_workspace_page() -> dict[str, Any]:
    return {"success": False, "status_code": 502, "terminal": True, "retryable": False,
            "error": "RAG workspace inventory returned an invalid page receipt. Update or repair Hub runtime."}


def _subminimum_budget_rejection(options: dict[str, Any]) -> dict[str, Any] | None:
    raw_requested = options.get("max_response_tokens")
    if isinstance(raw_requested, bool):
        return None
    try:
        requested = int(raw_requested or 0)
    except (TypeError, ValueError, OverflowError):
        return None
    if requested <= 0 or requested >= 128:
        return None
    return {
        "success": False,
        "status_code": 400,
        "terminal": True,
        "retryable": False,
        "error": "max_response_tokens must be at least 128",
        "response_budget": {"requested_tokens": requested, "minimum_tokens": 128, "rejected": True},
    }


def _explicit_budget_rejection(arguments: dict[str, Any], tool_name: str = "") -> dict[str, Any] | None:
    if "max_response_tokens" not in arguments:
        return None
    requested = arguments["max_response_tokens"]
    if requested is None:
        return None
    if type(requested) is not int or requested < 128:
        return {
            "success": False,
            "status_code": 400,
            "terminal": True,
            "retryable": False,
            "operation_not_started": True,
            "mutation_applied": False,
            "error": "max_response_tokens must be an integer of at least 128",
        }
    contract = get_mcp_server_module().operation_contract(tool_name) if tool_name else None
    actions = contract.get("actions", {}) if isinstance(contract, dict) else {}
    effect = actions.get(arguments.get("action"), {}).get("side_effects", "read_only")
    # A caller-supplied work ID must fit its acknowledgement before dispatch.
    if tool_name == "local_ai_work" and arguments.get("action") == "submit" and requested < 512:
        work_id = arguments.get("work_id") or ("wo_" + "0" * 20)
        if isinstance(work_id, str) and len(work_id) <= 128 and work_id.isprintable():
            services_module = get_mcp_server_module()
            acknowledgement = {"success": False, "work_id": work_id, "status": "outcome_unknown",
                               "projection_incomplete": True}
            wire = services_module._mcp_wire_view(acknowledgement, structured=True)
            wire["content"] = [{"type": "text", "text": "Work result; see structuredContent."}]
            if services_module.json_tokens(wire) > requested:
                return {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                        "operation_not_started": True, "mutation_applied": False,
                        "error": "Response budget cannot hold the work acknowledgement"}
    # Job submission and cancellation have compact identity/outcome projections.
    if (tool_name == "local_ai_coord" and arguments.get("action") == "plan_task_edit") or (
        tool_name in {"local_ai_task", "local_ai_work"} and arguments.get("action") == "cancel"
    ) or (
        tool_name in {"local_ai_task", "local_ai_work"} and arguments.get("action") == "submit"
    ):
        return None
    if effect not in {"read_only", "local_model_execution"} and requested < 512:
        return {
            "success": False,
            "status_code": 413,
            "terminal": True,
            "retryable": False,
            "operation_not_started": True,
            "mutation_applied": False,
            "error": "Mutation requires max_response_tokens of at least 512",
            "next_action": "request_larger_response_budget",
        }
    return None

def _response_budget(task_kind: str, options: dict[str, Any]) -> tuple[int, str, str, bool]:
    services_module = get_mcp_server_module()
    requested_profile = str(options.get("response_profile") or "").strip().lower()
    profile = requested_profile or "compact"
    if profile not in {"minimal", "compact", "standard", "debug", "delta", "dense"}:
        profile = "compact"
    if not requested_profile:
        profile = services_module.CONTEXT_LEDGER.adaptive_profile(profile)
    explicit_budget = type(options.get("max_response_tokens")) is int and options["max_response_tokens"] >= 128
    try:
        requested = int(options.get("max_response_tokens") or 0)
    except (TypeError, ValueError, OverflowError):
        requested = 0
    tool_name = str(options.get("tool") or "")
    configured = services_module.RESPONSE_TOOL_TOKENS.get(tool_name) or services_module.RESPONSE_TOOL_TOKENS.get(task_kind) or services_module.RESPONSE_DEFAULT_TOKENS
    if not requested:
        try:
            requested = int(configured)
        except (TypeError, ValueError, OverflowError):
            requested = services_module.RESPONSE_DEFAULT_TOKENS
    try:
        max_allowed = max(services_module.RESPONSE_DEFAULT_TOKENS, int(services_module.RESPONSE_BUDGET_CFG.get("max_tokens", services_module.RESPONSE_DEFAULT_TOKENS * 2)))
    except (TypeError, ValueError, OverflowError):
        max_allowed = services_module.RESPONSE_DEFAULT_TOKENS * 2
    requested = min(requested, max_allowed)
    if profile == "minimal" and not explicit_budget:
        requested = min(requested, max(256, services_module.RESPONSE_DEFAULT_TOKENS // 2))
    elif profile == "standard" and not explicit_budget:
        requested = max(requested, services_module.RESPONSE_DEFAULT_TOKENS)
    elif profile == "debug" and not explicit_budget:
        requested = max(requested, int(services_module.RESPONSE_DEFAULT_TOKENS * 2))
    # Disabling automatic compaction does not discard an explicit caller limit.
    return max(128, requested), profile, str(options.get("reuse_key") or "")[:160], (services_module.RESPONSE_BUDGET_ENABLED or explicit_budget)


# Reuse is optional. Exact selection metadata is kept in memory only, with
# a small cap; oversized or non-JSON-shaped requests simply receive full results.
_REUSE_LOCK = threading.Lock()
# An SDK call's context baseline is only eligible after the final wire budget
# and public projection succeed. This is not a network/client-read ACK.
_PENDING_WIRE_CONTEXT_REUSE: ContextVar[list[dict[str, Any] | None] | None] = ContextVar(
    "pending_wire_context_reuse", default=None,
)
_REUSE_SELECTION_ITEMS = 512
_REUSE_SELECTION_CHARS = 8192
_REUSE_SELECTION_DEPTH = 8
_REUSE_RESPONSE_CONTROLS = frozenset({"reuse_key", "response_profile", "max_response_tokens"})


def _reuse_scope_key(services_module: Any, key: str, task_kind: str) -> tuple[Any, ...] | None:
    if not key:
        return None
    options = services_module._CURRENT_RESPONSE_OPTIONS.get()
    raw_key = options.get("reuse_key", key)
    # The public response budget truncates its echoed key; never join two
    # distinct caller keys based on that truncated prefix.
    if type(raw_key) is not str or raw_key != key or len(raw_key) > 160:
        return None
    try:
        from mcp.server.lowlevel.server import request_ctx
        from mcp.server.session import ServerSession
        session = request_ctx.get().session
    except (ImportError, LookupError, AttributeError):
        session = None
    if session is None:
        if services_module._SHARED_HTTP_TRANSPORT:
            # Never substitute a process-wide namespace for a shared client.
            return None
        owner = None  # Standalone direct-Python callers are process-local.
    else:
        if (not isinstance(session, ServerSession) or type(session).__hash__ is not object.__hash__
                or type(session).__eq__ is not object.__eq__):
            return None
        try:
            owner = weakref.ref(session)
            hash(owner)  # Keep a stable hash even after the session is collected.
        except TypeError:
            return None
    # Include the exact dispatched tool arguments, not a guessed subset of
    # roots. Only the three response-shaping controls are excluded. This also
    # scopes path, workspace, task, query, page/offset, revision and any new
    # action arguments automatically; no source read or extra payload hash.
    arguments = options.get("arguments", {})
    if not isinstance(arguments, dict):
        return None
    if len(arguments) > _REUSE_SELECTION_ITEMS or any(type(name) is not str for name in arguments):
        return None
    remaining_items = _REUSE_SELECTION_ITEMS
    remaining_chars = _REUSE_SELECTION_CHARS
    def freeze(value: Any, depth: int = 0) -> Any:
        nonlocal remaining_items, remaining_chars
        remaining_items -= 1
        if remaining_items < 0 or depth > _REUSE_SELECTION_DEPTH:
            raise ValueError("reuse selection limit")
        kind = type(value)
        if kind is str:
            remaining_chars -= len(value)
            if remaining_chars < 0:
                raise ValueError("reuse selection text limit")
            return ("str", value)
        if kind is bool or value is None:
            return ("bool", value) if kind is bool else ("null",)
        if kind is int and value.bit_length() <= 128:
            return ("int", value)
        if kind is float and math.isfinite(value):
            return ("float", value.hex())
        if kind is list or kind is tuple:
            if len(value) > remaining_items:
                raise ValueError("reuse selection sequence limit")
            return ("sequence", tuple(freeze(item, depth + 1) for item in value))
        if kind is dict:
            if len(value) > remaining_items or any(type(name) is not str for name in value):
                raise ValueError("reuse selection mapping limit")
            return ("mapping", tuple((freeze(name, depth + 1), freeze(value[name], depth + 1))
                                     for name in sorted(value)))
        raise ValueError("unsupported reuse selection")
    try:
        selection = freeze({name: value for name, value in arguments.items() if name not in _REUSE_RESPONSE_CONTROLS})
        context = freeze((options.get("tool", ""), options.get("action", ""), task_kind,
                          services_module._CURRENT_OPENCODE_SESSION_ID.get(),
                          services_module._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.get()))
    except (TypeError, ValueError, RecursionError):
        return None
    # SDK object identity is an authority boundary. OpenCode's declared IDs
    # only narrow the namespace inside that session; they are not authorizers.
    return (owner, context, selection, raw_key)


def _store_reuse_snapshot(services_module: Any, scoped_key: tuple[Any, ...], digest: str, snapshot: Any) -> None:
    """Store and bound a pair under the caller's reuse lock."""
    services_module._REUSE_DIGESTS[scoped_key] = digest
    services_module._REUSE_VALUES[scoped_key] = snapshot
    services_module._REUSE_DIGESTS.move_to_end(scoped_key)
    services_module._REUSE_VALUES.move_to_end(scoped_key)
    while len(services_module._REUSE_DIGESTS) > services_module.RESPONSE_REUSE_LIMIT:
        services_module._REUSE_DIGESTS.popitem(last=False)
    while len(services_module._REUSE_VALUES) > services_module.RESPONSE_REUSE_LIMIT:
        services_module._REUSE_VALUES.popitem(last=False)


def _reuse_state(key: str, value: Any, *, task_kind: str = "") -> tuple[bool, Any]:
    if not key:
        return False, None
    services_module = get_mcp_server_module()
    pending = _PENDING_WIRE_CONTEXT_REUSE.get() if task_kind == "context" else None
    scoped_key = _reuse_scope_key(services_module, key, task_kind)
    if scoped_key is None:
        if pending is not None:
            pending.append(None)
        return False, None
    # Transport correlation changes for each request, even when its answer does
    # not. Retain the current identity in the response and stored snapshot.
    identity = {field: item for field, item in value.items() if field != "request_id"} if isinstance(value, dict) else value
    normalized = services_module._normalize_deterministic(identity)
    digest = services_module.hashlib.sha256(repr(normalized).encode("utf-8", errors="replace")).hexdigest()
    # Reuse the already detached normalized snapshot, preserving top-level
    # field order and the request identity. Later projection of the current
    # result must not mutate the cached digest's corresponding baseline.
    snapshot = ({field: (services_module._normalize_deterministic(item) if field == "request_id" else normalized[field])
                 for field, item in value.items()} if isinstance(value, dict) else normalized)
    # Calls run on independent worker threads. Keep each digest and baseline
    # paired through lookup, replacement, LRU trimming, and invalidation.
    with _REUSE_LOCK:
        previous = services_module._REUSE_DIGESTS.get(scoped_key)
        previous_value = services_module._REUSE_VALUES.get(scoped_key) if previous is not None else None
        if pending is None:
            _store_reuse_snapshot(services_module, scoped_key, digest, snapshot)
        else:
            # Never let a concurrent or later request reuse a context before
            # the final MCP response even knows whether it can deliver it.
            pending.append({"key": scoped_key, "digest": digest, "snapshot": snapshot,
                            "previous_digest": previous, "previous_snapshot": previous_value,
                            "delta": None, "unchanged": False})
        return previous == digest and previous_value is not None, previous_value


def _remember_wire_context_delta(expected: dict[str, Any], *, unchanged: bool) -> None:
    """Retain the already detached, exact expected delta for final comparison."""
    pending = _PENDING_WIRE_CONTEXT_REUSE.get()
    if pending and pending[-1] is not None:
        pending[-1]["delta"] = expected
        pending[-1]["unchanged"] = unchanged


def _finish_wire_context_reuse(pending: list[dict[str, Any] | None], value: Any, *,
                               services_module: Any, same_value: Callable[[Any, Any], bool]) -> None:
    """Publish only a complete visible context or exact delta from this call."""
    records = [receipt for receipt in pending if receipt is not None]
    if not records:
        return
    # A compound result has no single proof that every nested context was sent.
    valid = len(records) == 1 and isinstance(value, dict) and value.get("success") is True
    if valid:
        budget = value.get("response_budget")
        valid = not (value.get("complete") is False or value.get("coverage_complete") is False
                     or any(value.get(field) is True for field in ("partial", "truncated", "budget_limited", "response_truncated", "projection_incomplete", "context_truncated", "has_more"))
                     or (isinstance(budget, dict) and budget.get("truncated") is True))
    for receipt in records:
        full = receipt["snapshot"]
        expected_delta = receipt["delta"]
        if expected_delta is not None:
            delivered = (valid and receipt["previous_snapshot"] is not None and "delta" in value
                         and same_value(value["delta"], expected_delta)
                         and (not receipt["unchanged"] or value.get("unchanged") is True))
        else:
            # Only protocol diagnostics can be legitimately omitted from
            # the final public envelope. Every semantic field must survive.
            delivered = (valid and isinstance(full, dict)
                         and any(name in full for name in ("context", "context_pack", "adaptive_context_pack", "task_context", "task_context_artifact_id", "artifact_id")) and all(
                name in value and same_value(value[name], field)
                for name, field in full.items()
                if name not in {"response_budget", "token_efficiency", "_token_accounting", "request_id"}
            ))
        # Compare potentially large result values outside the cache lock.
        # Only the small identity check and the paired LRU mutation are atomic.
        with _REUSE_LOCK:
            key = receipt["key"]
            previous = services_module._REUSE_DIGESTS.get(key)
            previous_snapshot = services_module._REUSE_VALUES.get(key) if previous is not None else None
            if previous != receipt["previous_digest"] or previous_snapshot is not receipt["previous_snapshot"]:
                continue  # Concurrent newer ownership: never erase or replace it.
            if delivered:
                _store_reuse_snapshot(services_module, key, receipt["digest"], full)
            else:
                # Failure/truncation does not establish a new baseline. A
                # subsequent larger retry must send full context, not delta.
                services_module._REUSE_DIGESTS.pop(key, None)
                services_module._REUSE_VALUES.pop(key, None)


def _context_delta_budget_error(value: Any, requested: int, reuse_key: str) -> dict[str, Any]:
    # A rejected delta was never delivered. Forget only its scoped snapshot so
    # a later call cannot claim it already has the new context.
    services_module = get_mcp_server_module()
    if _PENDING_WIRE_CONTEXT_REUSE.get() is None:
        scoped_key = _reuse_scope_key(services_module, reuse_key, "context")
        if scoped_key is not None:
            with _REUSE_LOCK:
                services_module._REUSE_DIGESTS.pop(scoped_key, None)
                services_module._REUSE_VALUES.pop(scoped_key, None)
    # A wire call invalidates only its exact prior receipt at finalization.
    result = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
              "error": services_module._CONTEXT_DELTA_BUDGET_ERROR}
    if isinstance(value, dict):
        for key in ("root", "request_id"):
            if isinstance(value.get(key), str) and value[key]:
                result[key] = value[key]
    result["response_budget"] = {"requested_tokens": requested, "original_tokens": services_module.json_tokens(value),
                                 "returned_tokens": 0, "truncated": True, "reused": False,
                                 "unit": "estimated_tokens"}
    return services_module.budget_response(result, max_tokens=requested, profile="compact", reuse_key=reuse_key,
                           protected_keys=tuple(result), token_metadata=services_module.efficiency_metadata())

def _symbol_page_freshness(raw: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    """Project explicit per-path observations onto the visible, deduplicated prefix."""
    source = raw.get("freshness")
    projected: dict[str, Any] = {
        "status": "not_checked", "scope": "returned_symbol_candidates",
        "checked_paths": 0, "stale_paths": [], "unknown_paths": paths[:64], "complete": False,
    }
    if not isinstance(source, dict) or source.get("scope") != "returned_symbol_candidates":
        return projected

    def observed(field: str) -> set[str]:
        values = source.get(field)
        return {p for p in values if isinstance(p, str)} if isinstance(values, list) else set()

    if "verified_paths" in source:
        projected["verified_paths"] = []
    stale = observed("stale_paths")
    current = observed("verified_paths") - stale - observed("unknown_paths")
    verification = source.get("verification")
    checked = source.get("checked_paths")
    source_status = source.get("status")
    if (source_status not in ("stale_candidates", "verified_current_candidates",
                              "stat_current_candidates", "verification_incomplete")
            or verification not in ("content_hash", "mtime_ns_and_size")
            or (source_status == "stat_current_candidates" and verification != "mtime_ns_and_size")
            or (source_status == "verified_current_candidates" and verification != "content_hash")
            or type(checked) is not int or checked < len(stale | current)):
        current.clear()
    stale_paths = [p for p in paths if p in stale]
    verified_paths = [p for p in paths if p in current]
    unknown_paths = [p for p in paths if p not in current and p not in stale]
    if not stale_paths and not verified_paths:
        return projected
    if stale_paths:
        status = "stale_candidates"
    elif (unknown_paths or raw.get("stale") is True
          or source_status in ("stale_candidates", "verification_incomplete")):
        status = "verification_incomplete"
    else:
        status = "verified_current_candidates" if verification == "content_hash" else "stat_current_candidates"
    projected.update(
        status=status,
        checked_paths=len(stale_paths) + len(verified_paths),
        stale_paths=stale_paths[:64], unknown_paths=unknown_paths[:64],
    )
    if verified_paths:
        projected["verified_paths"] = verified_paths[:64]
    if verification in ("content_hash", "mtime_ns_and_size"):
        projected["verification"] = verification
    return projected


def _code_index_page_with_prefix(
    base: dict[str, Any], raw: dict[str, Any], symbols: list[Any], count: int,
    *, identity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an honest code-index page containing a whole-symbol prefix."""
    services_module = get_mcp_server_module()
    candidate = services_module.copy.deepcopy(raw if raw.get("success") is True and base.get("success") is False else base)
    for field in ("request_id", "context_id", "evidence_id", "evidence_ids"):
        if field in raw:
            candidate[field] = services_module.copy.deepcopy(raw[field])
    for key in ("root", "query"):
        candidate.pop(key, None)
        value = identity.get(key) if isinstance(identity, dict) else None
        if isinstance(value, str):
            candidate[key] = value
    if raw.get("success") is True:
        for key in ("error", "status_code", "terminal", "retryable", "failure_kind"):
            candidate.pop(key, None)
            if key in raw:
                candidate[key] = services_module.copy.deepcopy(raw[key])
    offset = raw.get("offset", 0)
    total = raw.get("total_matches", 0)
    requested_limit = raw.get("limit", 24)
    has_more = bool(raw.get("has_more")) or count < len(symbols)
    candidate.update({
        "success": True,
        "symbols": symbols[:count],
        "offset": offset,
        "limit": requested_limit,
        "returned_count": count,
        "total_matches": total,
        "has_more": has_more,
    })
    if has_more and isinstance(offset, int) and not isinstance(offset, bool):
        candidate["next_offset"] = offset + count
    else:
        candidate.pop("next_offset", None)
    if has_more or count < len(symbols):
        matched_terms = sorted({
            str(term)
            for symbol in symbols[:count]
            if isinstance(symbol, dict) and isinstance(symbol.get("matched_terms"), list)
            for term in symbol["matched_terms"]
        })
        terms = raw.get("terms") if isinstance(raw.get("terms"), list) else []
        raw_coverage = raw.get("coverage") if isinstance(raw.get("coverage"), dict) else {}
        declared_count = raw_coverage.get("query_term_count")
        query_term_count = len(terms) if terms else declared_count if type(declared_count) is int and declared_count >= 0 else 0
        coverage_available = 0 < query_term_count and len(matched_terms) <= query_term_count
        candidate["coverage"] = {
            "query_term_count": query_term_count,
            "matched_term_count": len(matched_terms),
            "matched_terms": matched_terms,
            "query_term_coverage": round(len(matched_terms) / query_term_count, 3) if coverage_available else 0.0,
            "coverage_available": coverage_available,
            "complete": False,
            "scope": "indexed_symbol_candidates",
        }
        candidate_paths = list(dict.fromkeys(
            str(symbol["path"]) for symbol in symbols[:count]
            if isinstance(symbol, dict) and symbol.get("path")
        ))
        candidate["freshness"] = _symbol_page_freshness(raw, candidate_paths)
        if raw.get("stale") is True or candidate["freshness"]["stale_paths"]:
            candidate["stale"] = True
        else:
            candidate.pop("stale", None)
        candidate.pop("parse_outcomes", None)
        candidate["omitted_fields"] = list(dict.fromkeys([
            *(candidate.get("omitted_fields") if isinstance(candidate.get("omitted_fields"), list) else []),
            "parse_outcomes",
        ]))
        coverage = candidate["coverage"]["query_term_coverage"]
        support = min(1.0, count / 3.0)
        derived_confidence = round(0.65 * coverage + 0.20 * support, 3) if candidate_paths else 0.0
        raw_confidence = raw.get("confidence")
        if (isinstance(raw_confidence, (int, float)) and not isinstance(raw_confidence, bool)
                and 0 <= raw_confidence <= 1):
            candidate["confidence"] = min(float(raw_confidence), derived_confidence, 0.50)
        else:
            candidate.pop("confidence", None)
            candidate.pop("confidence_basis", None)
            candidate["omitted_fields"] = list(dict.fromkeys([
                *candidate["omitted_fields"], "confidence", "confidence_basis",
            ]))
        candidate["truncated"] = has_more
        truncation = raw.get("truncation")
        truncation = dict(truncation) if isinstance(truncation, dict) else {}
        candidate["truncation"] = truncation
        response_budget = candidate.get("response_budget")
        if isinstance(response_budget, dict):
            response_budget.pop("rejected", None)
    return candidate

def _code_index_prefix_fitting(
    base: dict[str, Any], raw: dict[str, Any], symbols: list[Any], requested: int,
    *, wire_budget: bool, identity: dict[str, Any] | None = None,
    finalize_wire: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any] | None:
    """Fit a whole-symbol prefix, reducing optional symbol detail only as needed."""
    services_module = get_mcp_server_module()
    minimal_keys = ("name", "kind", "path", "line", "end_line", "matched_terms")
    minimal_symbols = [
        {key: symbol[key] for key in minimal_keys if key in symbol}
        if isinstance(symbol, dict) else symbol
        for symbol in symbols
    ]
    essential_keys = ("name", "path", "line")
    essential_symbols = [
        {key: symbol[key] for key in essential_keys if key in symbol}
        if isinstance(symbol, dict) else symbol
        for symbol in symbols
    ]
    symbol_shapes = (
        (symbols, False, False, False),
        (minimal_symbols, True, False, False),
        (essential_symbols, True, True, False),
        (essential_symbols, True, True, True),
    )
    raw_tokens = _projection_raw_tokens(raw)
    for source_symbols, reduced, compact_metadata, omit_coverage in symbol_shapes:
        if reduced and source_symbols == symbols and not compact_metadata:
            continue
        min_count = 1 if source_symbols else 0
        for count in range(len(source_symbols), min_count - 1, -1):
            candidate = services_module._code_index_page_with_prefix(
                base, raw, source_symbols, count, identity=identity,
            )
            if reduced:
                omitted = sorted({
                    f"symbols.{key}"
                    for original, projected in zip(symbols[:count], source_symbols[:count])
                    if isinstance(original, dict) and isinstance(projected, dict)
                    for key in original
                    if key not in projected
                })
                if omitted:
                    candidate["omitted_fields"] = list(dict.fromkeys([
                        *(candidate.get("omitted_fields") if isinstance(candidate.get("omitted_fields"), list) else []),
                        *omitted,
                    ]))
            if compact_metadata:
                retained = {
                    "success", "root", "query", "request_id", "context_id",
                    "evidence_id", "evidence_ids", "offset", "limit",
                    "returned_count", "total_matches", "has_more", "next_offset",
                    "symbols", "coverage", "response_budget", "omitted_fields", "truncated",
                    "partial", "stale", "budget_limited", "status_code",
                }
                omitted = [key for key in candidate if key not in retained]
                candidate = {key: value for key, value in candidate.items() if key in retained}
                if omitted:
                    candidate["omitted_fields"] = list(dict.fromkeys([
                        *(candidate.get("omitted_fields") if isinstance(candidate.get("omitted_fields"), list) else []),
                        *omitted,
                    ]))
            if omit_coverage and "coverage" in candidate:
                candidate.pop("coverage")
                candidate["omitted_fields"] = list(dict.fromkeys([
                    *candidate.get("omitted_fields", []), "coverage",
                ]))
            if reduced or compact_metadata or count < len(symbols):
                candidate["partial"] = True
            candidate = services_module._normalize_deterministic(
                services_module.account_projection(raw, candidate, _raw_tokens=raw_tokens),
            )
            if finalize_wire is not None:
                if finalize_wire(candidate):
                    return candidate
                continue
            if services_module.json_tokens(candidate) > requested:
                continue
            if wire_budget:
                wire = {
                    "content": [{"type": "text", "text": services_module.json_dumps(candidate)}],
                    "structuredContent": candidate,
                    "isError": False,
                }
                if services_module.json_tokens(wire) > requested:
                    continue
            return candidate
    return None

def _relation_page_with_prefix(
    base: dict[str, Any], raw: dict[str, Any], page_key: str, items: list[Any], count: int,
) -> dict[str, Any]:
    """Keep relation page metadata aligned with the whole-item prefix that fits."""
    services_module = get_mcp_server_module()
    candidate = services_module.copy.deepcopy(raw if raw.get("success") is True and base.get("success") is False else base)
    candidate[page_key] = items[:count]
    candidate["count"] = count
    candidate["returned_count"] = count
    count_key = {"callers": "caller_count", "callees": "callee_count",
                 "implementations": "implementations_count"}.get(page_key)
    if count_key and (count_key in raw or page_key == "implementations"):
        candidate[count_key] = count
    offset = raw.get("offset", 0)
    if isinstance(offset, int) and not isinstance(offset, bool):
        candidate["offset"] = offset
    if "limit" in raw:
        candidate["limit"] = raw["limit"]
    if "total_matches" in raw:
        candidate["total_matches"] = raw["total_matches"]
    elif "total_matches" in candidate:
        candidate.pop("total_matches", None)
    total = raw.get("total_matches")
    known_more = count < len(items)
    if "has_more" in raw or known_more:
        candidate["has_more"] = bool(raw.get("has_more")) or known_more or (
            isinstance(total, int) and not isinstance(total, bool)
            and isinstance(offset, int) and not isinstance(offset, bool)
            and offset + count < total
        )
    elif "has_more" not in raw:
        candidate.pop("has_more", None)
    has_more = candidate.get("has_more") is True
    if has_more and isinstance(offset, int) and not isinstance(offset, bool):
        candidate["next_offset"] = offset + count
    else:
        candidate.pop("next_offset", None)
    candidate["truncated"] = bool(raw.get("truncated")) or known_more or has_more
    raw_truncation = raw.get("truncation")
    truncation = dict(raw_truncation) if isinstance(raw_truncation, dict) else {}
    truncation[page_key] = candidate["truncated"]
    if "returned_count" in truncation:
        truncation["returned_count"] = count
    if truncation:
        candidate["truncation"] = truncation
    elif "truncation" in candidate:
        candidate.pop("truncation", None)
    raw_coverage = raw.get("coverage")
    coverage = dict(raw_coverage) if isinstance(raw_coverage, dict) else {}
    coverage.update({"returned": count, "offset": offset, "limit": raw.get("limit")})
    if not isinstance(raw_coverage, dict) or raw_coverage.get("complete") is not True or count < len(items):
        coverage["complete"] = False
    candidate["coverage"] = coverage
    return candidate

def _relation_prefix_fitting(
    base: dict[str, Any], raw: dict[str, Any], page_key: str, items: list[Any], requested: int,
) -> dict[str, Any] | None:
    services_module = get_mcp_server_module()
    raw_tokens = _projection_raw_tokens(raw)
    for count in range(len(items), -1, -1):
        candidate = services_module._normalize_deterministic(services_module.account_projection(
            raw, services_module._relation_page_with_prefix(base, raw, page_key, items, count),
            _raw_tokens=raw_tokens,
        ))
        if services_module.json_tokens(candidate) > requested:
            continue
        wire = {
            "content": [{"type": "text", "text": services_module.json_dumps(candidate)}],
            "structuredContent": candidate,
            "isError": False,
        }
        if services_module.json_tokens(wire) <= requested:
            return candidate
    return None

def restore_search_page_metadata(source: dict[str, Any], target: dict[str, Any]) -> None:
    """Preserve typed search coverage/continuation, not diagnostic internals."""
    for field in ("count_unit", "matching_lines", "retained_matches", "truncation_reasons"):
        target.pop(field, None)
    target.update(exact_search_metadata(source))
    for field in ("offset", "limit", "returned_count", "total_matches", "next_offset"):
        if field in source and (source[field] is None or type(source[field]) is int and source[field] >= 0):
            target[field] = source[field]
    for field in ("has_more", "count_exact", "coverage_complete", "exact_count_requested", "truncated"):
        if field in source and (type(source[field]) is bool or field == "has_more" and source[field] is None):
            target[field] = source[field]
    if source.get("search_mode") in ("lexical", "rag", "hybrid"):
        target["search_mode"] = source["search_mode"]


def _search_page_with_prefix(
    base: dict[str, Any], raw: dict[str, Any], results: list[Any], count: int,
) -> dict[str, Any]:
    """Keep search page metadata aligned with the whole-result prefix that fits."""
    services_module = get_mcp_server_module()
    candidate = services_module.copy.deepcopy(raw if raw.get("success") is True and base.get("success") is False else base)
    offset = raw.get("offset", 0)
    total = raw.get("total_matches")
    requested_limit = raw.get("limit", 24)
    source_more = raw.get("has_more")
    pageable_total = (raw.get("retained_matches") if raw.get("count_unit") == "snippet_bucket"
                      and type(raw.get("retained_matches")) is int and raw["retained_matches"] >= 0 else total)
    exact_total = (
        type(total) is int and total >= 0 and type(offset) is int
        and (raw.get("count_exact") is True
             or "count_exact" not in raw and "has_more" not in raw)
    )
    if count < len(results) or source_more is True or (exact_total and type(pageable_total) is int and offset + count < pageable_total):
        has_more = True
    elif type(source_more) is bool:
        has_more = source_more
    elif exact_total:
        has_more = False
    else:
        has_more = None
    restore_search_page_metadata(raw, candidate)
    if isinstance(raw.get("search_revision"), str):
        # Snapshot cursors must survive projection and prefix fitting. Counts
        # beyond the bounded snapshot cannot authorize another page.
        candidate["search_revision"] = raw["search_revision"]
        has_more = True if count < len(results) else raw.get("has_more")
        candidate["continuation_unavailable"] = (
            count == len(results) and raw.get("continuation_unavailable") is True
        )
    candidate.update({
        "success": True,
        "results": results[:count],
        "offset": offset,
        "limit": requested_limit,
        "returned_count": count,
        "total_matches": total,
        "has_more": has_more,
    })
    if has_more is True and count > 0 and type(offset) is int:
        candidate["next_offset"] = offset + count
    else:
        candidate.pop("next_offset", None)
    candidate["truncated"] = bool(raw.get("truncated")) or count < len(results) or has_more is True
    raw_truncation = raw.get("truncation")
    truncation = dict(raw_truncation) if isinstance(raw_truncation, dict) else {}
    truncation.update({"results": candidate["truncated"]})
    candidate["truncation"] = truncation
    raw_coverage = raw.get("coverage")
    coverage = dict(raw_coverage) if isinstance(raw_coverage, dict) else {}
    for key in ("returned", "offset", "limit"):
        coverage.pop(key, None)
    if not isinstance(raw_coverage, dict) or raw_coverage.get("complete") is not True or count < len(results):
        coverage["complete"] = False
    candidate["coverage"] = coverage
    candidate.pop("error", None)
    candidate.pop("status_code", None)
    candidate.pop("terminal", None)
    candidate.pop("retryable", None)
    response_budget = candidate.get("response_budget")
    if isinstance(response_budget, dict):
        response_budget.pop("rejected", None)
    return candidate

def _search_prefix_fitting(
    base: dict[str, Any], raw: dict[str, Any], results: list[Any], requested: int,
    *, wire_budget: bool = False, extra_fields: list[str] | None = None,
    finalize_wire: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any] | None:
    """Fit a whole-result prefix, reducing optional result detail only as needed."""
    services_module = get_mcp_server_module()
    projected_results = []
    for item in results:
        if not isinstance(item, dict):
            projected_results.append(item)
            continue
        projected = services_module.PROJECTOR.project(item, services_module.AGENT_NAME, "search", extra_fields=extra_fields)
        if isinstance(projected, dict):
            provenance = EVIDENCE_PROVENANCE_FIELDS if has_evidence_provenance(item) else ()
            for exact_field in ("evidence_id", "start_line", "end_line", *provenance):
                if exact_field in item:
                    projected[exact_field] = item[exact_field]
            # Projection may strip a trailing newline from an otherwise complete
            # short snippet. Preserve its exact source text within the text cap.
            for key in ("text", "raw"):
                if isinstance(item.get(key), str) and len(item[key]) <= services_module.MAX_TEXT:
                    projected[key] = item[key]
            if any(isinstance(item.get(key), str) and item[key] != projected.get(key) for key in ("text", "raw")):
                mark_evidence_projection_partial(projected, item, "evidence_projection_limit")
        projected_results.append(projected)
    def reduced_evidence(item: Any, *, text_limit: int) -> Any:
        if not isinstance(item, dict):
            return item
        fields = {
            "path", "start_line", "end_line", "score", "evidence_id", "partial", "truncated",
            "content_hash", "snapshot_verified", "revision_verified", "read_at", "slice_recovery",
            "repository_revision", "requested_end_line", "returned_end_line", "omitted_lines", "truncation_reason",
            "projection_truncated", "projection_truncation_reason", "projection_incomplete_ranges",
        }
        # A smaller preview must still distinguish stale fallback text from a verified snapshot.
        if has_evidence_provenance(item):
            fields.update(EVIDENCE_PROVENANCE_FIELDS)
        out = {key: value for key, value in item.items() if key in fields}
        text = item.get("text")
        if isinstance(text, str) and text_limit:
            out["text"] = text if len(text) <= text_limit else text[:text_limit] + "..."
        if has_evidence_provenance(item) and any(
            isinstance(item.get(key), str) and item[key] != out.get(key) for key in ("text", "raw")
        ):
            mark_evidence_projection_partial(out, item, "response_budget")
        # In a reduced page the exact range and digest already identify this
        # projection. Avoid duplicating the same hash and range in the receipt.
        out.pop("projection_recovery", None)
        return out

    minimal_results = [reduced_evidence(item, text_limit=160) for item in projected_results]
    essential_results = [reduced_evidence(item, text_limit=0) for item in projected_results]

    shapes = (
        (projected_results, False, False),
        (minimal_results, True, False),
        (essential_results, True, True),
    )

    raw_tokens = _projection_raw_tokens(raw)
    for source_results, reduced, compact_metadata in shapes:
        if reduced and source_results == results and not compact_metadata:
            continue
        min_count = 1 if source_results else 0
        for count in range(len(source_results), min_count - 1, -1):
            candidate = services_module._search_page_with_prefix(base, raw, source_results, count)
            if compact_metadata:
                omitted = [
                    key for key in (
                        "workspace_cache", "path_hint_usage", "engine", "scanned_files", "terms",
                        "source_validation", "stale_candidate_details",
                    )
                    if key in candidate
                ]
                for key in omitted:
                    candidate.pop(key, None)
                if omitted:
                    candidate["omitted_fields"] = list(dict.fromkeys([
                        *(candidate.get("omitted_fields") if isinstance(candidate.get("omitted_fields"), list) else []),
                        *omitted,
                    ]))
            candidate = services_module._normalize_deterministic(
                services_module.account_projection(raw, candidate, _raw_tokens=raw_tokens),
            )
            if finalize_wire is not None:
                if finalize_wire(candidate):
                    return candidate
                continue
            # Private accounting is removed before the public MCP boundary.
            public_candidate, _ = services_module.pop_accounting(candidate)
            if services_module.json_tokens(public_candidate) > requested:
                continue
            if wire_budget:
                wire = {
                    "content": [{"type": "text", "text": services_module.json_dumps(public_candidate)}],
                    "structuredContent": public_candidate,
                    "isError": False,
                }
                if services_module.json_tokens(wire) > requested:
                    continue
            return candidate
    return None

def _batch_items_retained(original: Any, projected: Any) -> bool:
    if not isinstance(original, list):
        return True
    return (
        isinstance(projected, list) and len(projected) == len(original)
        and all(
            isinstance(before, dict) and isinstance(after, dict)
            and all(after.get(key) == before[key] for key in (
                "id", "success", "text", "result", "output", "error", "terminal", "retryable",
                "artifact_id", "output_artifact_id", "evidence_id", "evidence_ids", "job_id",
                *_BATCH_RECOVERY_FIELDS,
            ) if key in before)
            for before, after in zip(original, projected)
        )
    )

def _context_input_error(message: str) -> dict[str, Any]:
    return {"success": False, "status_code": 400, "terminal": True, "retryable": False, "error": message[:400]}

def _validate_context_pack_inputs(
    *,
    task_id: Any,
    session_id: Any,
    phase: Any,
    focus: Any,
    preload_profile: Any,
    changed_paths: Any,
    base: Any,
    staged: Any,
    guarded: Any,
    since_hash: Any,
    approval: Any,
    override_reason: Any,
    max_tokens: Any,
    token_budget: Any,
    clone_id: Any = "",
    worktree_id: Any = "",
    branch: Any = "",
    repository_id: Any = "",
    repository_revision: Any = "",
    include_diagnostics: Any = False,
) -> dict[str, Any] | None:
    services_module = get_mcp_server_module()
    if not isinstance(guarded, bool):
        return services_module._context_input_error("guarded must be boolean")
    for name, value in (
        ("task_id", task_id), ("session_id", session_id), ("phase", phase), ("preload_profile", preload_profile),
        ("base", base), ("since_hash", since_hash), ("override_reason", override_reason),
        ("clone_id", clone_id), ("worktree_id", worktree_id), ("branch", branch),
        ("repository_id", repository_id), ("repository_revision", repository_revision),
    ):
        if not isinstance(value, str):
            return services_module._context_input_error(f"{name} must be string")
    from .agent_consistency import normalize_context_phase
    try:
        normalize_context_phase(phase)
    except ValueError as exc:
        return services_module._context_input_error(str(exc))
    for name, value, limit in (("focus", focus, 16), ("changed_paths", changed_paths, 64)):
        if value is not None:
            if not isinstance(value, list):
                return services_module._context_input_error(f"{name} must be a list")
            if len(value) > limit:
                return services_module._context_input_error(f"{name} exceeds maximum of {limit} items")
            if any(not isinstance(item, str) for item in value):
                return services_module._context_input_error(f"{name} items must be strings")
    if not isinstance(staged, bool):
        return services_module._context_input_error("staged must be boolean")
    if not isinstance(approval, (bool, str)):
        return services_module._context_input_error("approval must be boolean or string")
    for name, value in (("max_tokens", max_tokens), ("token_budget", token_budget)):
        if not isinstance(value, int) or isinstance(value, bool):
            return services_module._context_input_error(f"{name} must be integer")
        if value < 0:
            return services_module._context_input_error(f"{name} must be non-negative")
        if value and not 128 <= value <= 20_000:
            return services_module._context_input_error(f"{name} must be 0 or between 128 and 20000")
    if max_tokens and token_budget and max_tokens != token_budget:
        return services_module._context_input_error("token_budget and max_tokens must match when both are provided")
    if not isinstance(include_diagnostics, bool):
        return services_module._context_input_error("include_diagnostics must be boolean")
    if guarded and not task_id.strip():
        return services_module._context_input_error("guarded context requires a non-empty task_id")
    guard_fields_supplied = (
        focus is not None or changed_paths is not None or bool(preload_profile)
        or base != "HEAD" or staged or bool(since_hash) or approval != "" or bool(override_reason)
        or bool(clone_id) or bool(worktree_id) or bool(branch)
        or bool(repository_id) or bool(repository_revision) or include_diagnostics
    )
    if guard_fields_supplied and not (guarded or task_id.strip() or phase.strip() or session_id.strip()):
        return services_module._context_input_error(
            "guard-related fields require guarded=true, task_id, phase, or session_id"
        )
    return None

def _bound_context_json_impl(value: Any, depth: int, recurse: Callable[[Any, int], Any]) -> Any:
    if depth > 5:
        return "[…depth…]"
    if isinstance(value, str):
        return value[:6000]
    if isinstance(value, list):
        return [recurse(item, depth + 1) for item in value[:64]]
    if isinstance(value, dict):
        return {str(key)[:160]: recurse(item, depth + 1) for key, item in list(value.items())[:64]}
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:600]


def _bound_context_json_recursor(services_module: Any) -> Callable[..., Any]:
    # Capture the supplied owner once within the current synchronous projection.
    # An explicit alternate hook still owns its recursive calls.
    hook = services_module._bound_context_json
    if hook is not _bound_context_json:
        return hook

    def bound(value: Any, depth: int = 0) -> Any:
        return _bound_context_json_impl(value, depth, bound)

    return bound


def _bound_context_json(value: Any, depth: int = 0) -> Any:
    if depth > 5 or not isinstance(value, (list, dict)):
        # Scalar and terminal depth projection never consult service authority.
        return _bound_context_json_impl(value, depth, _bound_context_json)
    recurse = _bound_context_json_recursor(get_mcp_server_module())
    return _bound_context_json_impl(value, depth, recurse)
