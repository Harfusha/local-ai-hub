from __future__ import annotations

import re
import sys
import time
from typing import Any
import uuid

from .mcp_response_budget import _PENDING_WIRE_CONTEXT_REUSE, _finish_wire_context_reuse
from .mcp_instrumentation import _CURRENT_WIRE_ADOPTION, _PendingWireAdoption, _record_wire_adoption_item
from .operation_contracts import operation_parameters_schema, operation_output_contract_failure


_OPENCODE_MCP_PROCESS_INSTANCE_ID = uuid.uuid4().hex


def _same_wire_value(original: Any, candidate: Any) -> bool:
    """Cache ordering may change; emitted value types and precision may not."""
    if type(original) is not type(candidate):
        return False
    if isinstance(original, dict):
        if {(type(key), key) for key in original} != {(type(key), key) for key in candidate}:
            return False
        return all(_same_wire_value(value, candidate[key]) for key, value in original.items())
    if isinstance(original, (list, tuple)):
        return len(original) == len(candidate) and all(
            _same_wire_value(left, right) for left, right in zip(original, candidate)
        )
    if isinstance(original, float):
        return original.hex() == candidate.hex()
    return original == candidate



def _incomplete_plan_spec_revisions(plan: Any) -> list[str]:
    """Identify unverified revision fields without inventing specification hashes."""
    if not isinstance(plan, dict):
        return []
    incomplete = []

    def inspect_refs(refs: Any, prefix: str) -> None:
        if not isinstance(refs, list):
            return
        for index, ref in enumerate(refs):
            path = f"{prefix}[{index}].revision"
            revision = ref.get("revision") if isinstance(ref, dict) else None
            if not isinstance(revision, dict):
                incomplete.append(path)
                continue
            kind = revision.get("kind")
            if kind == "working":
                field, pattern = "content_sha256", r"[0-9a-f]{64}"
            elif kind == "git_commit":
                field, pattern = "commit", r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
            else:
                incomplete.append(path + ".kind")
                continue
            identity = revision.get(field)
            if not isinstance(identity, str) or re.fullmatch(pattern, identity) is None:
                incomplete.append(path + "." + field)

    inspect_refs(plan.get("spec_refs"), "plan.spec_refs")
    tasks = plan.get("tasks")
    if isinstance(tasks, dict):
        for task_id, task in tasks.items():
            if isinstance(task, dict):
                inspect_refs(task.get("spec_refs"), f"tasks.{task_id}.spec_refs")
    return incomplete


def _get_services_module() -> Any:
    for mod_name, mod in list(sys.modules.items()):
        if mod_name.startswith("local_ai_hub._mcp_server_") and mod is not None:
            return mod
    from . import mcp_server
    return mcp_server


def opencode_session_id_from_meta(meta: Any) -> str:
    """Read OpenCode's opaque session correlation ID; it is not authorization."""
    if not isinstance(meta, dict):
        return ""
    session_id = meta.get("ai.opencode/sessionID")
    if not isinstance(session_id, str) or not session_id or len(session_id) > 256 or "\x00" in session_id:
        return ""
    return session_id


def opencode_client_instance_id_from_meta(meta: Any) -> str:
    if not isinstance(meta, dict):
        return ""
    instance_id = meta.get("ai.opencode/clientInstanceID")
    if not isinstance(instance_id, str) or not re.fullmatch(r"[a-f0-9]{32}", instance_id):
        return ""
    return instance_id


def _current_opencode_session_id() -> str:
    try:
        from mcp.server.lowlevel.server import request_ctx

        context = request_ctx.get()
    except (ImportError, LookupError):
        return ""
    return opencode_session_id_from_meta(getattr(context, "meta", None))


def _current_opencode_client_instance_id() -> str:
    try:
        from mcp.server.lowlevel.server import request_ctx

        context = request_ctx.get()
    except (ImportError, LookupError):
        return ""
    meta = getattr(context, "meta", None)
    instance_id = opencode_client_instance_id_from_meta(meta)
    if instance_id:
        return instance_id
    if (isinstance(meta, dict) and "ai.opencode/clientInstanceID" not in meta
            and opencode_session_id_from_meta(meta)):
        # Native OpenCode MCP sends sessionID; this process-scoped ID supplies the missing fence owner.
        return _OPENCODE_MCP_PROCESS_INSTANCE_ID
    return ""


def _mcp_wire_view(value: Any, *, structured: bool) -> dict[str, Any]:
    services_module = _get_services_module()
    wire: dict[str, Any] = {"content": [{"type": "text", "text": services_module.json_dumps(value)}]}
    if structured:
        wire["structuredContent"] = value
        wire["isError"] = False
    return wire

def _mcp_task_memory_wire(
    value: dict[str, Any], requested: int, *, include_diagnostics: bool = False,
    include_response_budget: bool = False,
) -> Any:
    """Fit complete adoption advice or explicitly reject its delivery."""
    services_module = _get_services_module()
    # A rejected preflight has no task memory to project. Preserve its recovery
    # instruction and explicit no-write outcome before trying task summaries.
    if value.get("success") is False and value.get("operation_not_started") is True:
        bounded = services_module._mcp_bounded_error(
            value, requested, include_budget=include_response_budget,
        )
        if bounded is not None:
            return bounded
    sanitized_value = services_module._task_private_state_projection(value)
    services_module._restore_checkpoint_projection_fields(value, sanitized_value)
    memory_projection = services_module._task_memory_projection(sanitized_value)
    canonical = services_module._normalize_task_memory_response(
        memory_projection if memory_projection is not None else sanitized_value
    )
    original = services_module._task_memory_original_tokens(canonical)

    def emit(payload: dict[str, Any], *, compact_error_text: bool = False,
             minimal_error_text: bool = False) -> Any:
        payload = services_module.copy.deepcopy(payload)
        payload.setdefault("response_budget", {
            "requested_tokens": requested, "returned_tokens": 0, "unit": "estimated_tokens",
        })

        def wire_payload() -> dict[str, Any]:
            return (payload if include_response_budget else
                    {key: item for key, item in payload.items() if key != "response_budget"})

        def text_payload() -> dict[str, Any]:
            if minimal_error_text:
                return {"success": False, "error": payload["error"]}
            visible = wire_payload()
            return ({key: item for key, item in visible.items() if key != "response_budget"}
                    if compact_error_text else visible)

        for _ in range(16):
            text = services_module.json_dumps(text_payload())
            returned = services_module._task_memory_mcp_wire_tokens(
                wire_payload(), text_payload=text_payload(),
            )
            payload["response_budget"]["returned_tokens"] = returned
            text = services_module.json_dumps(text_payload())
            measured = services_module._task_memory_mcp_wire_tokens(
                wire_payload(), text_payload=text_payload(),
            )
            if measured == returned and measured <= requested:
                return [services_module.mcp_types.TextContent(type="text", text=text)], wire_payload()
        return None

    essential = services_module._task_memory_essential_response(canonical)
    for key in ("reused", "unchanged"):
        if key in value:
            essential[key] = value[key]
    # Preserve optional envelope metadata, but never bypass the task projection.
    # The complete memory bundle remains equivalent in every successful candidate.
    safe_value = services_module.copy.deepcopy(sanitized_value)
    if isinstance(canonical.get("task"), dict):
        safe_value["task"] = services_module.copy.deepcopy(canonical["task"])
    if isinstance(canonical.get("tasks"), list):
        safe_value["tasks"] = services_module.copy.deepcopy(canonical["tasks"])
    services_module._restore_checkpoint_projection_fields(value, safe_value)
    services_module._restore_checkpoint_projection_fields(value, essential)
    for source in (safe_value, essential):
        candidate = services_module.copy.deepcopy(source)
        candidate["response_budget"] = {
            "requested_tokens": requested, "returned_tokens": 0, "unit": "estimated_tokens",
        }
        if include_diagnostics:
            candidate["response_budget"]["original_tokens"] = original
        fitted = emit(candidate)
        if fitted is not None:
            return fitted
    partial = services_module.copy.deepcopy(safe_value)
    tasks = [partial.get("task")] if isinstance(partial.get("task"), dict) else partial.get("tasks", [])
    for task in tasks if isinstance(tasks, list) else []:
        checkpoint = task.get("checkpoint") if isinstance(task, dict) else None
        state_data = checkpoint.get("state_data") if isinstance(checkpoint, dict) else None
        if not isinstance(state_data, dict):
            continue
        existing_omitted = checkpoint.get("state_data_omitted", [])
        omitted = set(existing_omitted) if isinstance(existing_omitted, list) else set()
        kept_state = {}
        for key, item in state_data.items():
            if key == "memory_audit" or services_module.json_tokens(item) <= max(1, requested // 5):
                kept_state[key] = item
            else:
                omitted.add(key)
        checkpoint["state_data"] = kept_state
        checkpoint["state_data_omitted"] = sorted(omitted)
    partial["partial"] = True
    partial["truncated"] = True
    partial["complete"] = False
    partial["omitted_fields"] = ["checkpoint.state_data"]
    partial["response_budget"] = {
        "requested_tokens": requested, **({"original_tokens": original} if include_diagnostics else {}),
        "returned_tokens": 0, "unit": "estimated_tokens",
    }
    fitted = emit(partial)
    if fitted is not None:
        return fitted
    from .task_memory_wire import task_minimal_response

    minimal = task_minimal_response(value)
    if isinstance(value.get("tasks"), list):
        tasks = value["tasks"]
        offset = value.get("offset", 0)
        if type(offset) is not int or offset < 0:
            offset = 0
        summaries = [
            {key: task[key] for key in ("task_id", "status") if key in task}
            for task in tasks if isinstance(task, dict)
        ]
        for count in range(len(summaries), 0, -1):
            candidate = services_module.copy.deepcopy(minimal)
            candidate["tasks"] = summaries[:count]
            candidate["returned_count"] = count
            candidate["has_more"] = bool(value.get("has_more")) or count < len(summaries)
            candidate["next_offset"] = offset + count
            candidate.update(partial=True, truncated=True, complete=False,
                             omitted_fields=["tasks.checkpoint"])
            candidate["response_budget"] = {
                "requested_tokens": requested, **({"original_tokens": original} if include_diagnostics else {}),
                "returned_tokens": 0, "unit": "estimated_tokens",
            }
            fitted = emit(candidate)
            if fitted is not None:
                return fitted
    if isinstance(value.get("tasks"), list):
        offset = value.get("offset", 0)
        minimal.update(tasks=[], offset=offset if type(offset) is int else 0,
                       returned_count=0, has_more=True,
                       next_offset=offset if type(offset) is int else 0)
    minimal["response_budget"] = {
        "requested_tokens": requested, **({"original_tokens": original} if include_diagnostics else {}),
        "returned_tokens": 0, "unit": "estimated_tokens",
    }
    fitted = emit(minimal)
    if fitted is not None:
        return fitted
    rejection = {
        "success": False, "error": "budget_too_small", "terminal": True, "retryable": False,
    }
    if requested >= 512:
        rejection["next_action"] = "request_larger_response_budget"
    for key in (
        "outcome_unknown", "request_not_sent",
        "mutation_applied", "operation_not_started",
    ):
        if key in value:
            rejection[key] = value[key]
    if (include_diagnostics or value.get("success") is False) and isinstance(value.get("request_id"), str):
        rejection["request_id"] = value["request_id"][:160]
    if "task_id" in value:
        rejection["task_id"] = value["task_id"]
    elif "context_id" in value:
        rejection["context_id"] = value["context_id"]
    else:
        rejection["result_id"] = services_module.result_id(value)
    if value.get("success") is False:
        if "status_code" in value:
            rejection["status_code"] = value["status_code"]
        if "error" in value:
            rejection["source_error"] = str(value["error"])
    # Unbounded external identifiers may themselves exceed the wire quota.
    # In that case carry the existing content-addressed result identity,
    # never a shortened task ID or a successful memory-free pointer.
    compact_identity = {key: item for key, item in rejection.items() if key not in {"task_id", "context_id"}}
    compact_identity["result_id"] = services_module.result_id(value)
    identities = [rejection, compact_identity]
    for identity in identities:
        for source_error_chars in (500, 128, 64, 32, 8):
            bounded_identity = dict(identity)
            if "source_error" in bounded_identity:
                bounded_identity["source_error"] = bounded_identity["source_error"][:source_error_chars]
            metadata_candidates = (
                (
                    {"requested_tokens": requested, "returned_tokens": 0, "rejected": True, "unit": "estimated_tokens"},
                    {"requested_tokens": requested, "returned_tokens": 0},
                    {"returned_tokens": 0},
                )
                if include_diagnostics else ({},)
            )
            for metadata in metadata_candidates:
                candidate = dict(bounded_identity)
                if metadata:
                    candidate["response_budget"] = metadata
                fitted = emit(candidate, compact_error_text=True)
                if fitted is not None:
                    return fitted
                # Structured error retains status, original failure and full
                # identity. A compact text error avoids duplicating these
                # fields when only 128 protocol tokens are available.
                fitted = emit(candidate, minimal_error_text=True)
                if fitted is not None:
                    return fitted
    # Keep the failure and write-preflight outcome deliverable at the minimum quota.
    minimal_rejection = {
        "success": False,
        "error": "budget_too_small",
        "terminal": True,
        "retryable": False,
    }
    for key in ("mutation_applied", "operation_not_started", "outcome_unknown", "request_not_sent"):
        if key in value:
            minimal_rejection[key] = value[key]
    identities = (
        {key: value[key] for key in ("task_id", "context_id") if key in value},
        {"result_id": services_module.result_id(value)},
    )
    for identity in identities:
        for key in ("request_id", "status_code"):
            if key in value:
                identity[key] = value[key]
        fitted = emit({**minimal_rejection, **identity}, minimal_error_text=True)
        if fitted is not None:
            return fitted
    raise ValueError("Task-memory budget cannot represent the rejection envelope")

def _mcp_bounded_error(value: dict[str, Any], requested: int, *, include_budget: bool = False) -> Any:
    services_module = _get_services_module()
    command_failure = value.get("success") is False and (
        "execution_id" in value or value.get("exit_code") not in (None, 0)
    )
    if not command_failure:
        if value.get("next_action") == "request_larger_response_budget":
            rejection = dict(value)
            if include_budget:
                rejection["response_budget"] = {
                    "requested_tokens": requested, "returned_tokens": 0, "rejected": True,
                }
            else:
                rejection.pop("response_budget", None)
            content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps({
                "success": False, "error": "budget_too_small",
            }))]
            wire = {
                "content": [item.model_dump(mode="json", exclude_none=True) for item in content],
                "structuredContent": rejection, "isError": False,
            }
            if include_budget:
                for _ in range(16):
                    returned = services_module.json_tokens(wire)
                    rejection["response_budget"]["returned_tokens"] = returned
                    if services_module.json_tokens(wire) == returned:
                        break
            if services_module.json_tokens(wire) <= requested:
                return content, rejection
        # Preserve the existing context/evidence projection for other tools;
        # the compact command envelope below must not consume their fields.
        error = str(value.get("error") or "tool failed")
        budget = value.get("response_budget") if isinstance(value, dict) else None
        original_tokens = (
            budget.get("original_tokens")
            if include_budget and isinstance(budget, dict) and type(budget.get("original_tokens")) is int
            else services_module.json_tokens(services_module._mcp_wire_view(value, structured=True))
            if include_budget else None
        )
        text_modes: tuple[str, ...] = ("full", "compact", "minimal")
        if isinstance(value.get("task_context_artifact_id"), str):
            text_modes += ("companion",)
        for include_optional in (True, False):
            for dropped in ((), ("status_code",), ("status_code", "terminal", "retryable")):
                for error_chars in (512, 256, 128, 64, 48, 40, 32, 24, 16, 8, 4, 1):
                    if include_optional and error_chars < min(64, len(error)):
                        continue
                    candidate = {
                        "success": False,
                        "error": error[:error_chars],
                        **{
                            key: value[key]
                            for key in ("status", "status_code", "error_code", "terminal", "retryable", "request_id", "execution_id",
                                        "hub_online", "degraded",
                                        "mutation_applied", "operation_not_started", "outcome_unknown",
                                        "request_not_sent", "in_progress", "output_artifact_id",
                                        "review_scope_complete", "untracked_inventory_complete", "untracked_files_excluded",
                                        "total_matches", "has_more", "offset", "limit",
                                        "task_context_artifact_id", "next_action",
                                        "plan_id", "file_revision", "rel_path", "task_id", "plan_task_id")
                            if key in value and key not in dropped
                        },
                    }
                    if not include_optional:
                        # Keep a recoverable citation even after bulk optional
                        # evidence has been removed to meet the wire quota.
                        if isinstance(value.get("evidence_id"), str):
                            candidate["evidence_id"] = value["evidence_id"]
                        if isinstance(value.get("evidence_ids"), list) and value["evidence_ids"]:
                            candidate["evidence_ids"] = value["evidence_ids"][:1]
                    if include_optional:
                        for key in (*services_module._CONTEXT_PROTECTED_KEYS, "evidence", "evidence_id", "evidence_ids", "artifact_id", "artifact_ids"):
                            if key != "error" and key in value and key not in dropped:
                                candidate[key] = value[key]
                    for text_mode in text_modes:
                        for metadata in (
                            (
                                {"requested_tokens": requested, **({"original_tokens": original_tokens} if original_tokens is not None else {}), "returned_tokens": 0, "unit": "estimated_tokens"},
                                {"requested_tokens": requested, "returned_tokens": 0},
                            )
                            if include_budget else ({},)
                        ):
                            trial = dict(candidate)
                            if metadata:
                                trial["response_budget"] = dict(metadata)

                            def wire_payload() -> dict[str, Any]:
                                wire = services_module._mcp_wire_view(trial, structured=True)
                                if text_mode == "companion":
                                    wire["content"][0]["text"] = "See structured context error."
                                elif text_mode == "minimal":
                                    wire["content"][0]["text"] = services_module.json_dumps({
                                        "success": False, "error": trial["error"],
                                        **{
                                            key: trial[key]
                                            for key in (
                                                "error_code", "hub_online", "degraded",
                                                "evidence", "evidence_id", "evidence_ids",
                                                "mutation_applied", "operation_not_started", "outcome_unknown",
                                                "request_not_sent", "in_progress", "output_artifact_id",
                                                "total_matches", "has_more", "offset", "limit",
                                                "plan_id", "file_revision", "rel_path", "task_id", "plan_task_id",
                                            )
                                            if key in trial
                                        },
                                        **({"response_budget": trial["response_budget"]} if "response_budget" in trial else {}),
                                    })
                                elif text_mode == "compact":
                                    wire["content"][0]["text"] = services_module.json_dumps({
                                        "success": False, "error": trial["error"],
                                        **{
                                            key: trial[key]
                                            for key in (
                                                "status", "status_code", "error_code", "terminal", "retryable",
                                                "hub_online", "degraded",
                                                "mutation_applied", "operation_not_started", "outcome_unknown",
                                                "request_not_sent", "in_progress", "output_artifact_id",
                                                "request_id", "execution_id",
                                                "evidence", "evidence_id", "evidence_ids", "artifact_id", "artifact_ids",
                                                "total_matches", "has_more", "offset", "limit",
                                                "plan_id", "file_revision", "rel_path", "task_id", "plan_task_id",
                                            )
                                            if key in trial
                                        },
                                        **({"response_budget": trial["response_budget"]} if "response_budget" in trial else {}),
                                    })
                                return wire

                            if "response_budget" in trial:
                                for _ in range(16):
                                    returned = services_module.json_tokens(wire_payload())
                                    trial["response_budget"]["returned_tokens"] = returned
                                    if services_module.json_tokens(wire_payload()) == returned:
                                        break
                            wire = wire_payload()
                            if services_module.json_tokens(wire) <= requested:
                                return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], trial
        return None
    error = str(value.get("error") or "")
    metadata_variants = (
        {"requested_tokens": requested, "returned_tokens": 0, "unit": "estimated_tokens"},
        {"requested_tokens": requested, "returned_tokens": 0},
    )
    protocol_keys = (
        "status", "status_code", "terminal", "retryable", "request_id", "execution_id",
        "exit_code", "outcome_unknown", "request_not_sent", "in_progress", "timed_out",
        "mutation_applied", "operation_not_started",
        "total_matches", "has_more", "offset", "limit",
    )
    for include_optional in (True, False):
        for error_chars in (None, 512, 256, 128, 64, 32, 16, 8, 1):
            for summary_chars in (None, 512, 256, 128, 64, 32, 16, 8, 1):
                candidate: dict[str, Any] = {"success": False}
                if "error" in value:
                    candidate["error"] = error if error_chars is None else error[:error_chars]
                for key in protocol_keys:
                    if key not in value:
                        continue
                    item = value[key]
                    candidate[key] = str(item)[:160] if key in {"request_id", "execution_id"} else item
                if "summary" in value:
                    summary = str(value["summary"])
                    candidate["summary"] = summary if summary_chars is None else summary[:summary_chars]
                if include_optional:
                    for key in (*services_module._CONTEXT_PROTECTED_KEYS, "evidence_id", "evidence_ids", "artifact_id", "artifact_ids"):
                        if key in candidate or key not in value:
                            continue
                        item = value[key]
                        if isinstance(item, (list, tuple)):
                            candidate[key] = [str(part)[:160] for part in item[:8]]
                        elif isinstance(item, (str, int, float, bool)) or item is None:
                            candidate[key] = item[:160] if isinstance(item, str) else item
                for metadata in metadata_variants:
                    trial = dict(candidate)
                    trial["response_budget"] = dict(metadata)
                    for _ in range(16):
                        returned = services_module.json_tokens(services_module._mcp_wire_view(trial, structured=True))
                        trial["response_budget"]["returned_tokens"] = returned
                        if services_module.json_tokens(services_module._mcp_wire_view(trial, structured=True)) == returned:
                            break
                    if services_module.json_tokens(services_module._mcp_wire_view(trial, structured=True)) <= requested:
                        content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(trial))]
                        return content, trial
    return None

def _binary_artifact_metadata_wire(value: dict[str, Any], artifact_id: Any, requested: int, *,
                                   enabled: bool, include_budget: bool) -> Any:
    """The complete public metadata receipt fits, or both channels fail honestly."""
    services_module = _get_services_module()
    from .mcp_response_budget import binary_artifact_metadata_receipt, invalid_binary_artifact_metadata

    receipt = binary_artifact_metadata_receipt(value, artifact_id)
    if receipt is not None:
        if enabled and include_budget:
            receipt["response_budget"] = {"requested_tokens": requested, "returned_tokens": 0,
                                          "truncated": False, "unit": "estimated_tokens"}
            for _ in range(16):
                measured = services_module.json_tokens(services_module._mcp_wire_view(receipt, structured=True))
                if receipt["response_budget"]["returned_tokens"] == measured:
                    break
                receipt["response_budget"]["returned_tokens"] = measured
        wire = services_module._mcp_wire_view(receipt, structured=True)
        if not enabled or services_module.json_tokens(wire) <= requested:
            return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], receipt
        failure = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                   "error": "Binary metadata exceeds response budget; increase max_response_tokens"}
    else:
        failure = invalid_binary_artifact_metadata()
    short = {"success": False, "status_code": failure["status_code"], "terminal": True, "retryable": False,
             "error": "Binary metadata exceeds budget" if failure["status_code"] == 413 else "Invalid binary metadata"}
    for candidate in (failure, short):
        wire = services_module._mcp_wire_view(candidate, structured=True)
        if not enabled or services_module.json_tokens(wire) <= requested:
            return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate
    return [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(short))], short


def _evidence_page_wire(value: dict[str, Any], requested: int, *, enabled: bool,
                        include_budget: bool) -> Any:
    """Emit the same exact stored evidence receipt in both MCP channels.

    Single pages can continue at a real character offset; multi-slice requests
    have no per-slice continuation contract and must fit intact or be rejected.
    """
    services_module = _get_services_module()
    from .mcp_response_budget import EVIDENCE_PAGE_FIELDS

    page = {key: value[key] for key in EVIDENCE_PAGE_FIELDS if key in value}
    if isinstance(value.get("request_id"), str):
        page["request_id"] = value["request_id"]

    def emit(candidate: dict[str, Any], *, rejection: bool = False) -> Any:
        if include_budget and enabled:
            candidate["response_budget"] = {
                "requested_tokens": requested, "returned_tokens": 0,
                **({"rejected": True} if rejection else
                   {"truncated": candidate.get("truncated") is True}),
                "unit": "estimated_tokens",
            }
            for _ in range(16):
                measured = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
                if candidate["response_budget"]["returned_tokens"] == measured:
                    break
                candidate["response_budget"]["returned_tokens"] = measured
        wire = services_module._mcp_wire_view(candidate, structured=True)
        if enabled and services_module.json_tokens(wire) > requested:
            return None
        return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate

    complete = emit(page.copy())
    if complete is not None:
        return complete
    source_text, offset = page.get("text"), page.get("offset")
    if isinstance(source_text, str) and type(offset) is int and offset >= 0:
        low, high, best = 1, len(source_text) - 1, None
        while low <= high:
            chars = (low + high) // 2
            candidate = {**page, "text": source_text[:chars], "next_offset": offset + chars,
                         "truncated": True, "partial": True, "complete": False,
                         "has_more": True, "budget_limited": True}
            fitted = emit(candidate)
            if fitted is None:
                high = chars - 1
            else:
                best = fitted
                low = chars + 1
        if best is not None:
            return best
    rejection = {
        "success": False, "status_code": 413, "terminal": True, "retryable": False,
        "error": "Evidence page exceeds response budget; reduce max_chars or increase max_response_tokens",
        "evidence_id": page["evidence_id"],
    }
    fitted = emit(rejection.copy(), rejection=True)
    if fitted is not None:
        return fitted
    # A supported minimum quota must still communicate the typed failure.
    # Diagnostics and receipt identity may not fit in the rejection; never
    # replace it with a successful but incomplete evidence claim.
    rejection["error"] = "Evidence page exceeds response budget"
    rejection.pop("evidence_id")
    return [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(rejection))], rejection


def _structural_page_wire(value: dict[str, Any], requested: int, *, enabled: bool,
                          include_budget: bool) -> Any:
    """Emit the complete scanner receipt or a typed same-page budget failure."""
    services_module = _get_services_module()
    from .structural_page_contract import STRUCTURAL_PAGE_FIELDS, invalid_structural_page, valid_structural_page

    def emit(candidate: dict[str, Any], *, rejection: bool = False) -> Any:
        if include_budget and enabled:
            candidate["response_budget"] = {
                "requested_tokens": requested, "returned_tokens": 0,
                **({"rejected": True} if rejection else
                   {"truncated": candidate.get("truncated") is True}),
                "unit": "estimated_tokens",
            }
            for _ in range(16):
                measured = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
                if candidate["response_budget"]["returned_tokens"] == measured:
                    break
                candidate["response_budget"]["returned_tokens"] = measured
        wire = services_module._mcp_wire_view(candidate, structured=True)
        if enabled and services_module.json_tokens(wire) > requested:
            return None
        return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate

    if valid_structural_page(value):
        page = {key: value[key] for key in STRUCTURAL_PAGE_FIELDS}
        if isinstance(value.get("request_id"), str):
            page["request_id"] = value["request_id"]
        fitted = emit(page)
        if fitted is not None:
            return fitted
        rejection = {
            "success": False, "status_code": 413, "terminal": True, "retryable": False,
            "error": "Structural page exceeds response budget; retry the same page with smaller max_results or larger max_response_tokens",
        }
    else:
        rejection = invalid_structural_page()
    fitted = emit(rejection.copy(), rejection=True)
    if fitted is not None:
        return fitted
    # Even at the protocol's minimum supported quota, preserve the failure
    # status; neither a partial set of matches nor an invented cursor is safe.
    if rejection["status_code"] == 413:
        rejection["error"] = "Structural page exceeds budget; retry same page with smaller max_results"
    return [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(rejection))], rejection


def _complete_inventory_page_wire(value: dict[str, Any], requested: int, *, enabled: bool,
                                  include_budget: bool, workspace: bool = False, git_status: bool = False) -> Any:
    """Fit whole identity rows without a fabricated exhausted cursor."""
    services_module = _get_services_module()
    from .mcp_response_budget import (
        file_page_prefix, invalid_file_page, valid_file_page,
        workspace_page_prefix, invalid_workspace_page, workspace_page_receipt,
    )
    if git_status:
        from .git_status_page import invalid_page, page_prefix, valid_page
        receipt = value if valid_page(value) else None
        prefix, invalid, rows = page_prefix, invalid_page, "entries"
        label, short_label = "Git status inventory", "Git"
    elif workspace:
        receipt = workspace_page_receipt(value, limit=value.get("limit"), offset=value.get("offset"))
        prefix, invalid, rows = workspace_page_prefix, invalid_workspace_page, "workspaces"
        label, short_label = "RAG workspace inventory", "Workspace"
    else:
        receipt = value if valid_file_page(value) else None
        prefix, invalid, rows = file_page_prefix, invalid_file_page, "files"
        label, short_label = "file inventory", "File"

    def emit(page: dict[str, Any]) -> Any:
        if enabled and include_budget:
            page["response_budget"] = {"requested_tokens": requested, "returned_tokens": 0,
                                       "truncated": page["truncated"], "unit": "estimated_tokens"}
            for _ in range(16):
                measured = services_module.json_tokens(services_module._mcp_wire_view(page, structured=True))
                if page["response_budget"]["returned_tokens"] == measured:
                    break
                page["response_budget"]["returned_tokens"] = measured
        wire = services_module._mcp_wire_view(page, structured=True)
        if enabled and services_module.json_tokens(wire) > requested:
            return None
        return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], page

    if receipt is not None:
        count = len(receipt[rows])
        full = emit(prefix(receipt, count))
        if full is not None:
            return full
        # Search only whole-identity prefixes. Each emitted candidate has its
        # actual count/cursor and is tested against the complete dual wire.
        low, high, best = 1, count - 1, None
        while low <= high:
            middle = (low + high) // 2
            fitted = emit(prefix(receipt, middle))
            if fitted is None:
                high = middle - 1
            else:
                best = fitted
                low = middle + 1
        if best is not None:
            return best
        failure = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                   "error": f"A complete {label} result exceeds the response budget",
                   "next_action": "request_larger_response_budget"}
    else:
        failure = invalid()
    # Both channels must retain the typed rejection, including at the
    # minimum supported budget. Optional detail may be omitted, not status.
    short = {"success": False, "status_code": failure["status_code"], "terminal": True,
             "retryable": False, "error": (f"{short_label} page exceeds budget" if failure["status_code"] == 413
                                           else f"Invalid {label} page")}
    for candidate in (failure, short):
        wire = services_module._mcp_wire_view(candidate, structured=True)
        if not enabled or services_module.json_tokens(wire) <= requested:
            return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate
    return [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(short))], short


def _api_spec_page_wire(value: dict[str, Any], requested: int, *, enabled: bool,
                        include_budget: bool) -> Any:
    """Fit whole endpoint rows from the exact retained snapshot and cursor."""
    services_module = _get_services_module()
    from .api_spec_page import api_spec_page_prefix, invalid_api_spec_page, valid_api_spec_page

    def emit(page: dict[str, Any], *, structured_only: bool = False) -> Any:
        def view() -> dict[str, Any]:
            wire = services_module._mcp_wire_view(page, structured=True)
            if structured_only:
                # Preserve the established API-spec companion when even one
                # exact mirrored row cannot fit. structuredContent is complete.
                wire["content"] = [{"type": "text", "text": "API endpoints; see structuredContent."}]
            return wire
        if enabled and include_budget:
            page["response_budget"] = {"requested_tokens": requested, "returned_tokens": 0,
                                       "truncated": page["truncated"], "unit": "estimated_tokens"}
            for _ in range(16):
                measured = services_module.json_tokens(view())
                if page["response_budget"]["returned_tokens"] == measured:
                    break
                page["response_budget"]["returned_tokens"] = measured
        wire = view()
        if enabled and services_module.json_tokens(wire) > requested:
            return None
        return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], page

    if valid_api_spec_page(value):
        count = len(value["endpoints"])
        full = emit(api_spec_page_prefix(value, count, omit_paths=False))
        if full is not None:
            return full
        if not value["paths_omitted"]:
            compact = emit(api_spec_page_prefix(value, count, omit_paths=True))
            if compact is not None:
                return compact
        # All shorter candidates omit the duplicate paths map and have a
        # monotone whole-row prefix. Only an actually retained snapshot can
        # safely resume the omitted rows.
        if value["snapshot_retained"]:
            low, high, best = 1, count - 1, None
            while low <= high:
                middle = (low + high) // 2
                fitted = emit(api_spec_page_prefix(value, middle, omit_paths=True))
                if fitted is None:
                    high = middle - 1
                else:
                    best = fitted
                    low = middle + 1
            if best is not None:
                return best
        # No mirrored row fits. The existing API-spec compact companion can
        # still deliver a complete structured page without lying in text.
        full = emit(api_spec_page_prefix(value, count, omit_paths=True), structured_only=True)
        if full is not None:
            return full
        if value["snapshot_retained"]:
            low, high, best = 1, count - 1, None
            while low <= high:
                middle = (low + high) // 2
                fitted = emit(api_spec_page_prefix(value, middle, omit_paths=True), structured_only=True)
                if fitted is None:
                    high = middle - 1
                else:
                    best = fitted
                    low = middle + 1
            if best is not None:
                return best
        failure = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                   "error": "API specification page exceeds response budget; retry the same page with smaller limit or larger budget"}
    else:
        failure = invalid_api_spec_page()
    bounded = services_module._mcp_bounded_error(failure, requested, include_budget=include_budget and enabled)
    if bounded is not None:
        return bounded
    failure["error"] = "API specification page cannot be delivered"
    return [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(failure))], failure


def _build_mcp_budget_payload(name: str, arguments: dict[str, Any], value: Any) -> Any:
    services_module = _get_services_module()
    if services_module._explicit_budget_rejection(arguments) is not None:
        requested = arguments.get("max_response_tokens")
        if type(requested) is int and requested < 128:
            # An invalid quota never authorizes dispatch. Return its small
            # rejection directly instead of falling back to a configured quota
            # and attaching a potentially large argument-help document.
            rejection = {
                "success": False, "status_code": 400, "terminal": True, "retryable": False,
                "operation_not_started": True, "mutation_applied": False,
                "error": (
                    "budget_too_small" if name == "local_ai_coord" and str(arguments.get("action", "")).startswith("task_")
                    else value.get("error", "max_response_tokens must be an integer of at least 128")
                    if isinstance(value, dict) else "max_response_tokens must be an integer of at least 128"
                ),
            }
            # Below the supported minimum even an error envelope may not fit.
            # Keep its no-write outcome complete; no such quota is accepted.
            for limit in (requested, 128):
                bounded = services_module._mcp_bounded_error(rejection, limit)
                if bounded is not None and all(
                    bounded[1].get(key) == rejection[key]
                    for key in ("status_code", "terminal", "retryable", "operation_not_started", "mutation_applied", "error")
                ):
                    return bounded
        arguments = {**arguments, "max_response_tokens": None}
    request_token_estimate: int | None = None

    def estimate_request_once() -> int:
        # Prefix fitting is synchronous and changes response candidates, not
        # the bound request. Estimate that one request only when accounting
        # actually needs it, independently for each fitter invocation.
        nonlocal request_token_estimate
        if request_token_estimate is None:
            request_token_estimate = services_module.tool_request_tokens(name, arguments)
        return request_token_estimate

    original_value = value
    if name == "local_ai_coord" and str(arguments.get("action") or "").startswith("task_"):
        value = services_module._task_private_state_projection(value)
    projection_source = value
    task_memory_call = (
        name == "local_ai_coord"
        and str(arguments.get("action") or "").startswith("task_")
        and str(arguments.get("response_profile") or "").strip().lower() != "minimal"
    )
    if not task_memory_call:
        value = services_module._agent_output(value, name, arguments)
        services_module._restore_checkpoint_projection_fields(projection_source, value)
    if isinstance(original_value, dict) and isinstance(value, dict):
        if (name == "local_ai_repo" and arguments.get("action") == "search"
                and isinstance(original_value.get("search_revision"), str)):
            for field in ("search_revision", "next_offset", "continuation_unavailable"):
                if field in original_value:
                    value[field] = original_value[field]
        if ((name == "local_ai_task" or (name == "local_ai_rag" and arguments.get("action") == "index"))
                and isinstance(original_value.get("job_id"), str)
                and original_value["job_id"]):
            for field in ("job_id", "state", "trace_id", "outcome_unknown", "operation_not_started",
                          "in_progress", "retryable", "terminal", "error_code", "durability", "coalesced"):
                if field in original_value and isinstance(original_value[field], (str, bool)):
                    value[field] = original_value[field]
        if (name == "local_ai_coord" and arguments.get("action") == "plan_update"
                and original_value.get("success") is True
                and isinstance(original_value.get("mutation_applied"), bool)
                and isinstance(original_value.get("plan_id"), str)
                and isinstance(original_value.get("file_revision"), str)):
            for field in ("plan_id", "file_revision", "mutation_applied", "no_op"):
                if field in original_value:
                    value[field] = original_value[field]
        for field in ("request_id", "context_id", "evidence_id", "artifact_id"):
            if isinstance(original_value.get(field), str):
                value[field] = original_value[field]
        for field in ("evidence_ids", "artifact_ids"):
            items = original_value.get(field)
            if isinstance(items, list) and all(isinstance(item, str) for item in items):
                value[field] = items
    options = {
        "max_response_tokens": arguments.get("max_response_tokens", 0),
        "response_profile": arguments.get("response_profile", ""),
        "reuse_key": arguments.get("reuse_key", ""),
        "tool": name,
    }
    rejection = services_module._subminimum_budget_rejection(options)
    if rejection is not None:
        return ([services_module.mcp_types.TextContent(
            type="text", text=services_module.json_dumps(rejection),
        )], rejection)
    requested, profile, reuse_key, enabled = services_module._response_budget(
        str(arguments.get("action") or name), options
    )
    action = str(arguments.get("action") or "").lower()
    detail_checker = getattr(services_module, "agent_diagnostics_enabled", None)
    detail_enabled = bool(detail_checker and detail_checker(services_module.CFG, arguments))
    budget_enabled = services_module.agent_response_budget_enabled(arguments, detail_enabled)
    from .mcp_response_budget import is_binary_artifact_metadata, is_evidence_page, is_file_page, is_workspace_page
    from .structural_page_contract import is_structural_page
    from .api_spec_page import is_api_spec_page
    if is_binary_artifact_metadata(value, name, arguments):
        return _binary_artifact_metadata_wire(value, arguments.get("artifact_id"), requested,
                                              enabled=enabled, include_budget=budget_enabled)
    if (name == "local_ai_repo" and action == "git_status" and arguments.get("file_offset") is not None
            and isinstance(value, dict) and value.get("success") is True):
        return _complete_inventory_page_wire(value, requested, enabled=enabled, include_budget=budget_enabled,
                                             git_status=True)
    if is_file_page(value, name, arguments.get("action")):
        return _complete_inventory_page_wire(value, requested, enabled=enabled, include_budget=budget_enabled)
    if is_workspace_page(value, name, arguments.get("action")):
        return _complete_inventory_page_wire(value, requested, enabled=enabled, include_budget=budget_enabled, workspace=True)
    if is_api_spec_page(value, name, arguments.get("action")):
        return _api_spec_page_wire(value, requested, enabled=enabled, include_budget=budget_enabled)
    if is_evidence_page(value, name, arguments.get("action")):
        return _evidence_page_wire(value, requested, enabled=enabled, include_budget=budget_enabled)
    if is_structural_page(value, name, arguments.get("action")):
        return _structural_page_wire(value, requested, enabled=enabled, include_budget=budget_enabled)
    if not enabled:
        if (name == "local_ai_coord" and action == "plan_catalog" and isinstance(value, dict)
                and isinstance(value.get("projects"), list)):
            value = {**value, "projects": [
                {key: item for key, item in row.items()
                 if key not in {"_plan_cursors", "_plan_directory_revision"}}
                if isinstance(row, dict) else row for row in value["projects"]
            ]}
        return ([services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(value))], value)

    if (requested < 512 and name == "local_ai_work" and action == "submit"
            and isinstance(value, dict) and isinstance(value.get("success"), bool)
            and isinstance(value.get("work_id"), str) and value["work_id"]):
        acknowledgement = {
            key: value[key] for key in (
                "success", "work_id", "status", "idempotent_replay", "conflict",
                "terminal", "retryable", "outcome_unknown", "operation_not_started", "error",
            ) if key in value and isinstance(value[key], (str, bool))
        }
        if isinstance(acknowledgement.get("error"), str):
            acknowledgement["error"] = acknowledgement["error"][:160]
        acknowledgement["projection_incomplete"] = True
        content = [services_module.mcp_types.TextContent(
            type="text", text="Work result; see structuredContent.",
        )]
        wire = services_module._mcp_wire_view(acknowledgement, structured=True)
        wire["content"] = [item.model_dump(mode="json", exclude_none=True) for item in content]
        if services_module.json_tokens(wire) <= requested:
            return content, acknowledgement

    if (requested < 512 and name == "local_ai_task" and action == "submit"
            and isinstance(value, dict) and isinstance(value.get("job_id"), str)
            and value["job_id"] and isinstance(value.get("success"), bool)):
        # An accepted job already exists. Never turn its acknowledgement into
        # a budget failure that could encourage a duplicate submission.
        acknowledgement = {
            key: value[key] for key in (
                "success", "job_id", "state", "coalesced", "idempotent_replay",
                "durability", "request_id", "terminal", "retryable",
                "outcome_unknown", "operation_not_started", "conflict", "error",
                "trace_id", "task_id", "admission_state",
            ) if key in value and isinstance(value[key], (str, bool))
        }
        if isinstance(acknowledgement.get("error"), str):
            acknowledgement["error"] = acknowledgement["error"][:160]
        acknowledgement["projection_incomplete"] = True
        content = [services_module.mcp_types.TextContent(
            type="text", text="Job result; see structuredContent.",
        )]
        for optional in (None, "task_id", "trace_id", "admission_state", "durability"):
            if optional is not None:
                acknowledgement.pop(optional, None)
            wire = services_module._mcp_wire_view(acknowledgement, structured=True)
            wire["content"] = [item.model_dump(mode="json", exclude_none=True) for item in content]
            if services_module.json_tokens(wire) <= requested:
                return content, acknowledgement

    if (requested < 512 and name in {"local_ai_task", "local_ai_work"} and action == "cancel"
            and isinstance(value, dict) and isinstance(value.get("success"), bool)):
        # Cancellation must remain usable with a small response budget. Keep
        # the actual outcome and identity even if the full job view is large.
        acknowledgement = {
            key: value[key] for key in (
                "success", "job_id", "work_id", "state", "status", "cancel_requested",
                "cleanup_unconfirmed", "terminal", "retryable", "outcome_unknown",
                "operation_not_started", "mutation_applied", "error",
            ) if key in value and isinstance(value[key], (str, bool, int))
        }
        cancellation = value.get("cancellation")
        if isinstance(cancellation, dict) and cancellation.get("workspace_changes") == "retained":
            acknowledgement["cancellation"] = {"workspace_changes": "retained"}
        if isinstance(acknowledgement.get("error"), str):
            acknowledgement["error"] = acknowledgement["error"][:160]
        content = [services_module.mcp_types.TextContent(
            type="text", text="Cancellation result; see structuredContent.",
        )]
        wire = services_module._mcp_wire_view(acknowledgement, structured=True)
        wire["content"] = [item.model_dump(mode="json", exclude_none=True) for item in content]
        if services_module.json_tokens(wire) <= requested:
            return content, acknowledgement

    if (name == "local_ai_coord" and action == "plan_task_edit"
            and isinstance(value, dict) and isinstance(value.get("mutation_applied"), bool)
            and isinstance(value.get("plan_id"), str) and value.get("plan_id")
            and isinstance(value.get("task_id"), str) and value.get("task_id")
            and isinstance(value.get("file_revision"), str) and value.get("file_revision")
            and (value.get("projection_incomplete") is True
                 or services_module.json_tokens(services_module._mcp_wire_view(value, structured=True)) > requested)):
        acknowledgement = {
            "success": True,
            "partial": True,
            "mutation_applied": value["mutation_applied"],
            "plan_id": value["plan_id"],
            "task_id": value["task_id"],
            "file_revision": value["file_revision"],
            "response_budget": {
                "requested_tokens": requested,
                "returned_tokens": 0,
                "truncated": True,
            },
        }
        def acknowledgement_wire() -> dict[str, Any]:
            wire = services_module._mcp_wire_view(acknowledgement, structured=True)
            wire["content"] = [{"type": "text", "text": "Plan edit result; see structuredContent."}]
            return wire

        for _ in range(16):
            returned = services_module.json_tokens(acknowledgement_wire())
            acknowledgement["response_budget"]["returned_tokens"] = returned
            finalized = services_module.json_tokens(acknowledgement_wire())
            if finalized == returned and finalized <= requested:
                return [services_module.mcp_types.TextContent(
                    type="text", text="Plan edit result; see structuredContent.",
                )], acknowledgement
        # The action-specific preflight guarantees sufficient room for this
        # acknowledgement before the underlying plan mutation starts.
        return services_module._build_mcp_budget_payload(name, arguments, {
            "success": False,
            "error": "The write acknowledgement exceeds the configured response budget.",
            "terminal": True,
            "retryable": False,
            "operation_not_started": True,
            "mutation_applied": False,
        })

    if name == "local_ai_coord" and str(arguments.get("action") or "").startswith("task_"):
        memory_wire = services_module._mcp_task_memory_wire(
            value, requested, include_diagnostics=detail_enabled,
            include_response_budget=budget_enabled,
        )
        if memory_wire is not None:
            return memory_wire

    budgeted_error = services_module.copy.deepcopy(value) if isinstance(value, dict) else {}
    if isinstance(budgeted_error, dict) and "response_budget" not in budgeted_error:
        budgeted_error["response_budget"] = {
            "requested_tokens": requested, "returned_tokens": 0,
            "unit": "estimated_tokens", "rejected": True,
        }
    metadata_wire_exceeds_budget = (
        isinstance(budgeted_error, dict)
        and services_module.json_tokens(services_module._mcp_wire_view(budgeted_error, structured=True)) > requested
    )
    if (
        isinstance(value, dict)
        and value.get("success") is False
        and "error" in value
        and (
            "review_scope_complete" in value
            or services_module.json_tokens(services_module._mcp_wire_view(value, structured=True)) > requested
            or metadata_wire_exceeds_budget
        )
    ):
        bounded_error = services_module._mcp_bounded_error(
            value, requested, include_budget=budget_enabled,
        )
        if bounded_error is not None:
            return bounded_error

    protected = (
        *services_module._RELIABILITY_PROTECTED_KEYS,
        *(services_module._COORD_PROTECTED_KEYS if name == "local_ai_coord" else ()),
        *(services_module._CONTEXT_PROTECTED_KEYS if action in {"context", "context_compile"} else ()),
        *(services_module._STATUS_PROTECTED_KEYS if name == "local_ai_status" else ()),
    )
    if name in {"local_ai_artifact", "local_ai_repo"} and action == "source":
        from .source_slice import SOURCE_SLICE_FIELDS
        protected = (*protected, *SOURCE_SLICE_FIELDS)
    if name == "local_ai_repo" and action in {"security_audit", "secret_scan"}:
        protected = (*protected, *services_module._SECURITY_PROTECTED_KEYS)
    if name == "local_ai_repo" and action == "complexity":
        protected = (*protected, *services_module._COMPLEXITY_PROTECTED_KEYS)
    if name == "local_ai_repo" and action == "git_diff":
        protected = (*protected, "diff_sha256", "stats_complete", "paths_complete", "comparison",
                     "rev1", "rev2", "resolved_rev1", "resolved_rev2")
    if (name == "local_ai_repo" and action == "preprocess_status" and arguments.get("root")
            and arguments.get("mode") != "all_projects"):
        # A scoped row carries one indivisible recovery decision. The generic
        # fitter reserves room for accounting even on a diagnostics-free wire.
        if (not budget_enabled and isinstance(value, dict) and value.get("success") is True
                and value.get("partial") is True and isinstance(value.get("projects"), list)):
            wire = services_module._mcp_wire_view(value, structured=True)
            if services_module.json_tokens(wire) <= requested:
                return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], value
        protected = (*protected, "projects")
    if name == "local_ai_repo" and action == "git_status" and arguments.get("path"):
        from .mcp_tools_repo import GIT_STATUS_SCOPE_PROTECTED_KEYS
        protected = (*protected, *GIT_STATUS_SCOPE_PROTECTED_KEYS)
    if name == "local_ai_repo" and action == "topology":
        protected = (*protected, *services_module._TOPOLOGY_PROTECTED_KEYS)
    if name == "local_ai_task" and action == "hardware_benchmark":
        protected = (*protected, *services_module._HARDWARE_BENCHMARK_PROTECTED_KEYS)
    original_tokens = services_module.json_tokens(services_module._mcp_wire_view(value, structured=True))
    raw_efficiency = value.get("token_efficiency") if isinstance(value, dict) else None
    token_metadata = raw_efficiency if isinstance(raw_efficiency, dict) else None

    if (name == "local_ai_coord" and action == "operations_inventory"
            and isinstance(value, dict) and value.get("success") is True
            and isinstance(value.get("items"), list)):
        items = value["items"]
        offset = value.get("offset", arguments.get("offset", 0))
        if type(offset) is not int or offset < 0 or (not items and value.get("has_more") is True):
            return services_module._mcp_bounded_error({
                "success": False, "error": "Invalid operations inventory page",
                "terminal": True, "retryable": False,
            }, requested, include_budget=True)

        def inventory_page(count: int) -> Any:
            more = value.get("has_more") is True or count < len(items)
            truncated = value.get("truncated") is True or count < len(items)
            # Match the HTTP inventory's offset bound when a response is
            # shortened. A smaller wire-only cap strands reachable rows.
            from .registered_project_snapshot import MAX_REGISTRY_OFFSET
            next_offset = offset + count if more and count and offset + count <= MAX_REGISTRY_OFFSET else None
            candidate = {key: item for key, item in value.items()
                         if key not in {"items", "response_budget", "token_efficiency"}}
            candidate.update({
                "items": items[:count], "count": count, "returned_count": count,
                "offset": offset, "has_more": more, "truncated": truncated,
                "next_offset": next_offset, "pagination_limited": more and next_offset is None,
                "complete": offset == 0 and not more and value.get("complete") is True,
                "response_budget": {
                    "requested_tokens": requested, "returned_tokens": 0,
                    "truncated": truncated, "unit": "estimated_tokens",
                    **({"original_tokens": original_tokens} if detail_enabled else {}),
                },
            })
            for _ in range(16):
                wire = services_module._mcp_wire_view(candidate, structured=True)
                returned = services_module.json_tokens(wire)
                if candidate["response_budget"]["returned_tokens"] == returned:
                    break
                candidate["response_budget"]["returned_tokens"] = returned
            if services_module.json_tokens(wire) <= requested:
                return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate
            return None

        low, high = (1 if items else 0), len(items)
        best = None
        while low <= high:
            count = (low + high) // 2
            fitted = inventory_page(count)
            if fitted is None:
                high = count - 1
            else:
                best = fitted
                low = count + 1
        if best is not None:
            return best
        return services_module._mcp_bounded_error({
            "success": False, "error": "A complete inventory entry exceeds the response budget",
            "next_action": "request_larger_response_budget", "terminal": True, "retryable": False,
        }, requested, include_budget=True)

    if (name == "local_ai_repo" and action == "preprocess_status"
            and isinstance(value, dict) and value.get("success") is True
            and isinstance(value.get("inventory_revision"), str)
            and isinstance(value.get("projects"), list)):
        projects = value["projects"]
        offset = value.get("offset")
        if type(offset) is not int or offset < 0:
            return services_module._mcp_bounded_error({
                "success": False, "error": "Invalid project inventory page",
                "terminal": True, "retryable": False,
            }, requested, include_budget=True)

        project_summary_fields = frozenset({
            "status_read_complete", "root", "project", "workspace", "root_available", "content_state", "content_ready",
            "content_coverage", "inventory_size_gap", "is_worktree", "status", "index_status", "phase", "paused", "waiting",
            "error_class", "error_code", "error_age_seconds", "recovery_action", "retry_after",
            "waiting_reason", "retry_in_seconds", "updated_at", "next_check_at", "next_check_in_seconds",
            "step_activity", "phase_index", "total_phases", "phase_progress_pct", "overall_progress_pct", "index_progress_pct",
            "phase_progress_measured", "phase_progress_counts", "speed_str", "eta_str", "last_complete_at",
            "progress_age_seconds", "files", "file_cards", "hashed_files", "rag_files", "rag_coverage_state",
            "rag_indexed_files", "rag_chunked_files", "rag_chunks",
            "rag_vector_coverage_state", "module_cards", "project_cards", "pending_stub_cards",
            "pending_file_card_enrichment", "failed_file_card_enrichment", "unknown_file_card_enrichment",
            "terminal_file_card_enrichment", "file_card_enrichment_state", "code_index_files",
            "code_index_coverage", "external_indexes",
        })

        def compact_project(row: Any) -> Any:
            if not isinstance(row, dict):
                return row
            compact = {key: item for key, item in row.items() if key in project_summary_fields}
            detail = row.get("active_detail")
            if isinstance(detail, str) and detail:
                compact["active_detail"] = detail[:256]
            return compact

        def project_page_summaries(candidate: dict[str, Any], count: int) -> None:
            # The MCP budget may shorten an HTTP page again. Summaries must
            # describe the returned rows, including when those rows are compacted.
            selected = projects[:count]
            valid = all(isinstance(row, dict) and isinstance(row.get("status"), str) for row in selected)
            counts: dict[str, int] = {}
            if valid:
                for row in selected:
                    state = row["status"]
                    counts[state] = counts.get(state, 0) + 1
            if "status_counts" in candidate:
                candidate["status_counts"] = counts if valid else None
            if "queue_summary" in candidate:
                required = ("paused", "waiting", "retry_in_seconds", "next_check_in_seconds")
                if valid and all(all(key in row for key in required) for row in selected):
                    candidate["queue_summary"] = {
                        "scope": "page", "registered_projects": count,
                        "queued_projects": sum(r["status"] == "queued" and not r["paused"] for r in selected),
                        "running_slots": sum(r["status"] == "running" and not r["paused"] for r in selected),
                        "waiting_projects": sum(r["status"] == "waiting" and not r["paused"] for r in selected),
                        "waiting_indicator_projects": sum(bool(r["waiting"]) for r in selected),
                        "paused_projects": sum(bool(r["paused"]) for r in selected),
                        "error_projects": counts.get("error", 0),
                        "retry_cooldown_projects": sum(not r["paused"] and (r["retry_in_seconds"] or 0) > 0 for r in selected),
                        "recheck_scheduled_projects": sum(not r["paused"] and (r["next_check_in_seconds"] or 0) > 0 for r in selected),
                    }
                else:
                    candidate["queue_summary"] = None
            if isinstance(candidate.get("activity_snapshot"), dict):
                activity = dict(candidate["activity_snapshot"])
                observed = activity.get("state") == "observed" and all(
                    isinstance(row, dict) and isinstance(row.get("step_activity"), dict)
                    and isinstance(row["step_activity"].get("state"), str) for row in selected
                )
                activity.update(
                    state="observed" if observed else "unknown",
                    sampled_at=activity.get("sampled_at") if observed else None,
                    executing_projects=sum(r["step_activity"]["state"] == "executing" for r in selected) if observed else None,
                    reserved_projects=sum(r["step_activity"]["state"] == "reserved" for r in selected) if observed else None,
                )
                candidate["activity_snapshot"] = activity
            if isinstance(candidate.get("registered_content_summary"), dict):
                from .preprocess_status import _registered_content_summary

                try:
                    candidate["registered_content_summary"] = _registered_content_summary(selected, scope="page")
                except (KeyError, TypeError, ValueError):
                    candidate["registered_content_summary"] = None
            for key, field, target in (("content_ready_projects", "content_ready", True),
                                       ("empty_projects", "content_state", "empty"),
                                       ("metadata_only_aliases", "content_state", "metadata_only_alias")):
                if key in candidate:
                    candidate[key] = (sum(row[field] == target for row in selected)
                                      if all(isinstance(row, dict) and field in row for row in selected) else None)

        # Whole-server-page aggregates may not survive a shortened wire page.
        aggregate_fields = {
            "status_counts", "activity_snapshot", "queue_summary",
            "registered_content_summary", "content_ready_projects",
            "empty_projects", "metadata_only_aliases",
        }
        has_summary = bool(aggregate_fields.intersection(value))

        def projects_page(count: int, rows: list[Any] | None = None, *,
                          include_summary: bool, compact: bool = False,
                          minimal: bool = False, quota: int = requested) -> tuple[Any, int]:
            rows = projects if rows is None else rows
            omitted = has_summary and not include_summary
            excluded = {"projects", "response_budget", "token_efficiency"}
            if omitted:
                excluded.update(aggregate_fields)
            if minimal:
                # The final compact fallback preserves the page identity and
                # cursor; omitted optional totals must never look like zero.
                fields = {"success", "scope", "inventory_revision", "revision_scope",
                          "registered_count", "invalid_count", "total_projects", "offset",
                          "next_offset", "summary_scope", "summary_omitted", "status_read_complete"}
                candidate = {key: item for key, item in value.items() if key in fields}
                candidate["summary_fields_omitted"] = True
            else:
                candidate = {key: item for key, item in value.items() if key not in excluded}
            more = count < len(projects) or value.get("next_offset") is not None
            candidate.update(projects=rows[:count], next_offset=offset + count if more else None)
            if include_summary and count < len(projects):
                try:
                    project_page_summaries(candidate, count)
                except (KeyError, TypeError, ValueError):
                    for key in aggregate_fields:
                        candidate.pop(key, None)
                    omitted = has_summary
            if omitted:
                candidate.update(summary_scope="omitted_for_wire_budget", summary_omitted=True)
            if compact or minimal:
                candidate["project_detail_level"] = "summary"
            prior_budget = value.get("response_budget")
            truncated = (count < len(projects) or omitted or minimal
                         or (compact and any(rows[i] != projects[i] for i in range(count)))
                         or value.get("truncated") is True
                         or (isinstance(prior_budget, dict) and prior_budget.get("truncated") is True))
            if truncated:
                candidate["truncated"] = True
            candidate["response_budget"] = {
                "requested_tokens": quota, "returned_tokens": 0,
                "truncated": truncated, "unit": "estimated_tokens",
                **({"original_tokens": original_tokens} if detail_enabled else {}),
            }
            for _ in range(16):
                wire = services_module._mcp_wire_view(candidate, structured=True)
                returned = services_module.json_tokens(wire)
                if candidate["response_budget"]["returned_tokens"] == returned:
                    break
                candidate["response_budget"]["returned_tokens"] = returned
            wire = services_module._mcp_wire_view(candidate, structured=True)
            measured = services_module.json_tokens(wire)
            if measured <= quota:
                return ([services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate), measured
            return None, measured

        def fit_prefix(rows: list[Any], *, upper: int, compact: bool = False,
                       minimal: bool = False, include_summary: bool = False) -> tuple[Any, int, int]:
            low, high = (1 if rows else 0), upper
            best, best_count, required = None, 0, 0
            while low <= high:
                count = (low + high) // 2
                fitted, measured = projects_page(count, rows, include_summary=include_summary,
                                                 compact=compact, minimal=minimal)
                if fitted is None:
                    required = measured
                    high = count - 1
                else:
                    best, best_count = fitted, count
                    low = count + 1
            return best, best_count, required

        # Preserve the full server page whenever possible. Then prefer intact
        # complete rows and continuation over redundant aggregate metadata.
        full, required = projects_page(len(projects), include_summary=True)
        if full is not None:
            return full
        if has_summary:
            # Strip oversized per-project details before dropping page summaries.
            # Consumers use those summaries to validate and combine pages.
            compact_projects = [compact_project(row) for row in projects]
            if compact_projects != projects:
                compact_page, _, _ = fit_prefix(compact_projects, upper=len(projects), compact=True, include_summary=True)
                if compact_page is not None:
                    # Prefer shortening intact rows when compacting would also
                    # discard the measured summaries the client needs.
                    if all(not isinstance(value.get(key), dict) or isinstance(compact_page[1].get(key), dict)
                           for key in ("queue_summary", "registered_content_summary")):
                        return compact_page
            rows_only, required = projects_page(len(projects), include_summary=False)
            if rows_only is not None:
                return rows_only
        best, _, _ = fit_prefix(projects, upper=len(projects) - 1)
        if best is not None:
            return best

        # Preserve the local explicitly labeled compact fallback, but only
        # after no intact complete row fits. Do not retain full-page totals on
        # a shortened prefix; recompute truthful summaries from that prefix.
        compact_projects = [compact_project(row) for row in projects]
        if compact_projects != projects:
            best, count, _ = fit_prefix(compact_projects, upper=len(compact_projects), compact=True)
            if best is not None:
                if has_summary:
                    with_summary, _ = projects_page(count, compact_projects, include_summary=True, compact=True)
                    if with_summary is not None:
                        return with_summary
                return best

        essential = frozenset({
            "status_read_complete", "inventory_size_gap", "root", "project", "workspace", "root_available",
            "status", "phase", "paused", "waiting",
            "error_class", "error_code", "recovery_action", "waiting_reason", "retry_in_seconds",
            "phase_progress_pct", "overall_progress_pct", "index_progress_pct", "phase_progress_measured",
            "files", "hashed_files", "file_cards", "code_index_files", "rag_files", "rag_indexed_files",
            "rag_chunked_files", "rag_chunks", "content_state", "content_ready",
        })
        minimal_projects = [
            {key: (item[:128] if key == "waiting_reason" and isinstance(item, str) else item)
             for key, item in row.items() if key in essential}
            if isinstance(row, dict) else row for row in projects
        ]
        best, _, _ = fit_prefix(minimal_projects, upper=len(minimal_projects), minimal=True)
        if best is not None:
            return best
        # Calibrate the minimum actual fallback including the new budget's
        # digit width, rather than suggesting a quota that cannot fit.
        count = 1 if projects else 0
        _, required = projects_page(count, minimal_projects, include_summary=False, minimal=True)
        for _ in range(3):
            _fitted, measured = projects_page(count, minimal_projects, include_summary=False, minimal=True, quota=required)
            if measured <= required:
                break
            required = measured
        rejection = {
            "success": False, "status_code": 413, "error_code": "response_budget_too_small",
            "error": "A complete project inventory entry exceeds the response budget",
            "required_tokens": required,
            "next_action": "request_larger_response_budget",
            "terminal": True, "retryable": False,
        }
        # Preserve actionable error in the text channel too, when it fits.
        wire = services_module._mcp_wire_view(rejection, structured=True)
        if services_module.json_tokens(wire) <= requested:
            return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], rejection
        return services_module._mcp_bounded_error(rejection, requested, include_budget=True)

    if (name == "local_ai_coord" and action == "plan_catalog"
            and isinstance(value, dict) and value.get("success") is True):
        # Catalog cursors span both project and plan pages. Never truncate them
        # independently of the corresponding rows.
        candidate = {key: item for key, item in value.items()
                     if key not in {"response_budget", "token_efficiency"}}
        projects = value.get("projects")
        if isinstance(projects, list):
            candidate["projects"] = [
                {key: item for key, item in row.items()
                 if key not in {"_plan_cursors", "_plan_directory_revision"}}
                if isinstance(row, dict) else row for row in projects
            ]
        candidate["response_budget"] = {
            "requested_tokens": requested, "returned_tokens": 0,
            "truncated": False, "unit": "estimated_tokens",
            **({"original_tokens": original_tokens} if detail_enabled else {}),
        }
        for _ in range(16):
            wire = services_module._mcp_wire_view(candidate, structured=True)
            returned = services_module.json_tokens(wire)
            if candidate["response_budget"]["returned_tokens"] == returned:
                break
            candidate["response_budget"]["returned_tokens"] = returned
        if services_module.json_tokens(wire) <= requested:
            return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate
        # A complete root prefix can be continued using the registry revision.
        # Never cut a plan list or infer offsets across omitted registrations.
        root_offset = value.get("root_offset")
        if (isinstance(projects, list) and len(projects) > 0
                and type(root_offset) is int and root_offset >= 0
                and value.get("page_root_count") == len(projects)
                and value.get("registration_snapshot_complete") is True
                and isinstance(value.get("registry_revision"), str)):
            for count in range(len(projects) - 1, 0, -1):
                prefix = projects[:count]
                if not all(isinstance(row, dict) and row.get("state") == "loaded"
                           and row.get("has_more_plans") is False
                           and row.get("budget_deferred") is not True for row in prefix):
                    continue
                reduced = {**candidate, "projects": candidate["projects"][:count], "page_root_count": count,
                           "next_root_offset": root_offset + count,
                           "next_plan_offset": None, "next_plan_revision": None,
                           "checked_count": count, "unavailable_count": 0,
                           "excluded_count": 0, "unknown_count": 0, "partial": True, "truncated": True}
                reduced["response_budget"] = {**candidate["response_budget"], "truncated": True,
                                              "returned_tokens": 0}
                for _ in range(16):
                    wire = services_module._mcp_wire_view(reduced, structured=True)
                    returned = services_module.json_tokens(wire)
                    if reduced["response_budget"]["returned_tokens"] == returned:
                        break
                    reduced["response_budget"]["returned_tokens"] = returned
                if services_module.json_tokens(wire) <= requested:
                    return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], reduced
            first = projects[0]
            plans = first.get("plans") if isinstance(first, dict) else None
            raw_projects = original_value.get("projects") if isinstance(original_value, dict) else None
            raw_first = raw_projects[0] if isinstance(raw_projects, list) and raw_projects else None
            same_plans = (isinstance(raw_first, dict) and isinstance(plans, list)
                          and raw_first.get("plans") == plans and raw_first.get("root") == first.get("root"))
            cursors = raw_first.get("_plan_cursors") if same_plans else None
            revision = raw_first.get("_plan_directory_revision") if same_plans else None
            if (isinstance(plans, list) and len(plans) > 1 and isinstance(cursors, list)
                    and len(cursors) == len(plans) and all(
                        isinstance(c, dict) and type(c.get("offset")) is int and c["offset"] > 0
                        and type(c.get("invalid")) is int and c["invalid"] >= 0
                        and type(c.get("unreadable")) is int and c["unreadable"] >= 0 for c in cursors)
                    and all(a["offset"] < b["offset"] for a, b in zip(cursors, cursors[1:]))
                    and type(revision) is str and len(revision) == 64
                    and first.get("state") == "loaded"):
                for count in range(len(plans) - 1, 0, -1):
                    observed = cursors[count - 1]
                    cursor = observed["offset"]
                    row = {**candidate["projects"][0], "plans": plans[:count], "partial": True,
                           "has_more_plans": True, "next_plan_offset": cursor, "plan_revision": revision,
                           "invalid_plan_count": observed["invalid"],
                           "unreadable_plan_count": observed["unreadable"]}
                    reduced = {**candidate, "projects": [row], "page_root_count": 1,
                               "next_root_offset": root_offset, "next_plan_offset": cursor,
                               "next_plan_revision": revision, "checked_count": 1,
                               "unavailable_count": 0, "excluded_count": 0, "unknown_count": 0,
                               "partial": True, "truncated": True}
                    reduced["response_budget"] = {**candidate["response_budget"], "truncated": True,
                                                  "returned_tokens": 0}
                    for _ in range(16):
                        wire = services_module._mcp_wire_view(reduced, structured=True)
                        returned = services_module.json_tokens(wire)
                        if reduced["response_budget"]["returned_tokens"] == returned:
                            break
                        reduced["response_budget"]["returned_tokens"] = returned
                    if services_module.json_tokens(wire) <= requested:
                        return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], reduced
        return services_module._mcp_bounded_error({
            "success": False, "error": "Complete catalog page exceeds the response budget",
            "next_action": "request_smaller_limit_or_larger_response_budget",
            "terminal": True, "retryable": False,
        }, requested, include_budget=True)

    if (name == "local_ai_coord" and action == "plan_list" and isinstance(value, dict)
            and value.get("success") is True and isinstance(value.get("plans"), list)):
        plans = value["plans"]
        offset = value.get("offset", arguments.get("offset", 0))
        limit = value.get("limit", arguments.get("limit", 50))
        if type(offset) is not int or offset < 0 or type(limit) is not int or limit < 1:
            return services_module._mcp_bounded_error({
                "success": False, "error": "Invalid plan page identity", "terminal": True,
                "retryable": False,
            }, requested, include_budget=True)
        has_more = value.get("has_more") is True
        if not plans and has_more:
            return services_module._mcp_bounded_error({
                "success": False, "error": "Plan continuation requires a nonempty page",
                "terminal": True, "retryable": False,
            }, requested, include_budget=True)
        diagnostics = detail_enabled
        core_fields = ("id", "title", "file_revision", "rel_path", "lifecycle", "task_count", "updated_at")
        compact_plans = [
            {key: plan[key] for key in core_fields if key in plan} if isinstance(plan, dict) else plan
            for plan in plans
        ]

        def plan_page(count: int, rows: list[Any]) -> Any:
            reduced = rows[:count] != plans[:count]
            more = has_more or count < len(plans)
            truncated = value.get("truncated") is True or count < len(plans) or reduced
            partial = value.get("partial") is True or value.get("complete") is False or more or truncated
            candidate = {key: item for key, item in value.items()
                         if key not in {"plans", "response_budget", "token_efficiency"}}
            candidate.update({
                "plans": rows[:count], "count": count, "offset": offset, "limit": limit,
                "has_more": more, "next_offset": offset + count if more else None,
                "partial": partial, "complete": not partial, "truncated": truncated,
            })
            if reduced:
                candidate["omitted_fields"] = ["plan descriptions and optional metadata"]
            candidate["response_budget"] = {
                "requested_tokens": requested, "returned_tokens": 0,
                "truncated": truncated, "unit": "estimated_tokens",
                **({"original_tokens": original_tokens} if diagnostics else {}),
            }
            for _ in range(16):
                wire = services_module._mcp_wire_view(candidate, structured=True)
                returned = services_module.json_tokens(wire)
                if candidate["response_budget"]["returned_tokens"] == returned:
                    break
                candidate["response_budget"]["returned_tokens"] = returned
            if services_module.json_tokens(wire) <= requested:
                return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate
            return None

        for rows in (plans, compact_plans):
            low, high = (1 if plans else 0), len(plans)
            best = None
            while low <= high:
                count = (low + high) // 2
                fitted = plan_page(count, rows)
                if fitted is None:
                    high = count - 1
                else:
                    best = fitted
                    low = count + 1
            if best is not None:
                return best
        return services_module._mcp_bounded_error({
            "success": False, "error": "A complete plan entry exceeds the response budget",
            "next_action": "request_larger_response_budget", "terminal": True, "retryable": False,
        }, requested, include_budget=True)

    if (name == "local_ai_coord" and action == "plan_get" and isinstance(value, dict)
            and value.get("success") is True):
        protected_plan = ("success", "partial", "truncated", "complete", "plan_id", "file_revision", "rel_path", "plan_summary", "next_action", "incomplete_fields")
        incomplete_spec_fields = _incomplete_plan_spec_revisions(value.get("plan"))

        def plan_wire(candidate: dict[str, Any]) -> dict[str, Any]:
            wire = services_module._mcp_wire_view(candidate, structured=True)
            text_result = {
                key: candidate[key]
                for key in (
                    "success", "partial", "truncated", "complete", "plan_id",
                    "file_revision", "rel_path", "plan_summary", "next_action", "omitted_fields",
                    "incomplete_fields",
                ) if key in candidate
            }
            if "plan_id" not in text_result and isinstance(candidate.get("plan"), dict):
                plan_id = candidate["plan"].get("id")
                if isinstance(plan_id, str) and plan_id:
                    text_result["plan_id"] = plan_id
            wire["content"][0]["text"] = services_module.json_dumps(text_result)
            if isinstance(candidate.get("plan"), dict):
                full_text_result = {**text_result, "plan": candidate["plan"]}
                wire["content"][0]["text"] = services_module.json_dumps(full_text_result)
                if services_module.json_tokens(wire) > requested:
                    wire["content"][0]["text"] = services_module.json_dumps(text_result)
            return wire

        for inner_limit in dict.fromkeys((requested, max(64, requested - 32), max(64, requested // 2), 64)):
            candidate = services_module.budget_response(
                services_module.copy.deepcopy(value), max_tokens=inner_limit, profile=profile,
                reuse_key=reuse_key, protected_keys=protected_plan, token_metadata=token_metadata,
                evidence_store=None,
            )
            if not isinstance(candidate, dict) or candidate.get("success") is not True:
                continue
            candidate_plan = candidate.get("plan")
            compacted_plan = services_module.copy.deepcopy(candidate_plan)
            restored_spec_paths = []
            source_plan = value.get("plan")
            if isinstance(candidate_plan, dict) and isinstance(source_plan, dict):
                if isinstance(source_plan.get("spec_refs"), list) and source_plan["spec_refs"]:
                    candidate_plan["spec_refs"] = services_module.copy.deepcopy(source_plan["spec_refs"])
                    restored_spec_paths.append("plan.spec_refs")
                source_tasks = source_plan.get("tasks")
                candidate_tasks = candidate_plan.get("tasks")
                if isinstance(source_tasks, dict) and isinstance(candidate_tasks, dict):
                    for task_id, source_task in source_tasks.items():
                        candidate_task = candidate_tasks.get(task_id)
                        if not isinstance(source_task, dict) or not isinstance(candidate_task, dict):
                            continue
                        refs = source_task.get("spec_refs")
                        if isinstance(refs, list) and refs:
                            candidate_task["spec_refs"] = services_module.copy.deepcopy(refs)
                            restored_spec_paths.append(f"tasks.{task_id}.spec_refs")
            candidate["partial"] = bool(candidate.get("partial")) or candidate.get("plan") != value.get("plan")
            candidate["truncated"] = bool(candidate.get("truncated")) or candidate.get("plan") != value.get("plan")
            if incomplete_spec_fields:
                candidate["partial"] = True
                candidate["incomplete_fields"] = incomplete_spec_fields
                candidate["next_action"] = "Read the referenced specifications and supply verified revisions."
            candidate["complete"] = not candidate["partial"]
            candidate["response_budget"] = {
                "requested_tokens": requested, "returned_tokens": 0, "unit": "estimated_tokens",
            }
            if (restored_spec_paths and services_module.json_tokens(plan_wire(candidate)) > requested):
                candidate["plan"] = compacted_plan
                candidate["partial"] = True
                candidate["truncated"] = True
                candidate["complete"] = False
                candidate["omitted_fields"] = list(dict.fromkeys([
                    *(candidate.get("omitted_fields") if isinstance(candidate.get("omitted_fields"), list) else []),
                    *restored_spec_paths,
                ]))
            for _ in range(16):
                returned = services_module.json_tokens(plan_wire(candidate))
                candidate["response_budget"]["returned_tokens"] = returned
                if services_module.json_tokens(plan_wire(candidate)) == returned and returned <= requested:
                    content = [services_module.mcp_types.TextContent(type="text", text=plan_wire(candidate)["content"][0]["text"])]
                    return content, candidate
                if returned > requested:
                    break

        partial = {
            "success": True, "partial": True, "truncated": True, "complete": False,
            **{key: value[key] for key in ("plan_id", "file_revision", "rel_path") if key in value},
            "next_action": ("Read plan_board_view and supply verified revisions."
                            if incomplete_spec_fields else "plan_board_view"),
            "response_budget": {
                "requested_tokens": requested, "returned_tokens": 0, "unit": "estimated_tokens",
            },
        }
        for _ in range(16):
            returned = services_module.json_tokens(plan_wire(partial))
            partial["response_budget"]["returned_tokens"] = returned
            finalized = services_module.json_tokens(plan_wire(partial))
            if finalized == returned and finalized <= requested:
                content = [services_module.mcp_types.TextContent(type="text", text=plan_wire(partial)["content"][0]["text"])]
                return content, partial
        return services_module._mcp_bounded_error({"success": False, "error": "Plan identity does not fit the requested MCP response budget."}, requested)

    page_key = "symbols" if action == "code_index" else "results"
    items = value.get(page_key) if (
        name == "local_ai_repo" and action in {"code_index", "search"} and isinstance(value, dict)
    ) else None
    if isinstance(items, list) and value.get("success") is True:
        request_tokens = estimate_request_once()

        def finalize_page_wire(candidate: dict[str, Any]) -> bool:
            # Select the prefix using the stabilized wire, including its accounting fields.
            budget = candidate["response_budget"]
            accounting = candidate.get("token_efficiency")
            returned = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
            for _ in range(16):
                budget["returned_tokens"] = returned
                budget["truncated"] = returned < original_tokens
                if isinstance(accounting, dict):
                    accounting["protocol_tokens_est"] = request_tokens + returned
                    baseline = accounting.get("baseline_tokens_est")
                    if isinstance(baseline, int) and not isinstance(baseline, bool):
                        signed_delta = baseline - returned
                        accounting["token_savings_delta_est"] = signed_delta
                        accounting["avoided_payload_tokens_est"] = max(0, signed_delta)
                finalized = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
                if finalized == returned:
                    return finalized <= requested
                returned = finalized
            return False

        base = dict(value)
        base["response_budget"] = {
            "requested_tokens": requested,
            "original_tokens": original_tokens,
            "returned_tokens": 0,
            "truncated": original_tokens > requested,
            "reused": bool((value.get("response_budget") or {}).get("reused"))
            if isinstance(value.get("response_budget"), dict) else False,
            "unit": "estimated_tokens",
        }
        if action == "code_index":
            fitted = services_module._code_index_prefix_fitting(
                base, value, items, requested, wire_budget=True,
                identity={"root": arguments.get("root"), "query": arguments.get("query")},
                finalize_wire=finalize_page_wire,
            )
        else:
            fitted = services_module._search_prefix_fitting(
                base, value, items, requested, wire_budget=True, finalize_wire=finalize_page_wire,
            )
        if fitted is not None and (not items or fitted.get(page_key)):
            content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(fitted))]
            return content, fitted
        failure: dict[str, Any] = {"success": False, "status_code": 413, "terminal": True, "retryable": False}
        if action == "code_index":
            failure["error"] = (
                "The first complete code-index symbol exceeds the configured MCP response budget."
                if items else
                "The code-index response exceeds the configured MCP response budget."
            )
        else:
            failure.update({
                "error": "No complete search result fits the requested response budget; omit max_response_tokens or use a larger cap.",
                "root": value.get("root"),
                "offset": value.get("offset", 0),
                "limit": value.get("limit", 24),
                "total_matches": value.get("total_matches", 0),
                "has_more": value.get("has_more", False),
                "results": [],
            })
        bounded = services_module._mcp_bounded_error(failure, requested)
        if bounded is not None:
            return bounded

    relation_page_key = action if action in {"callers", "callees", "implementations"} else None
    if (name == "local_ai_repo" and relation_page_key and isinstance(value, dict)
            and value.get("success") is True and isinstance(value.get(relation_page_key), list)):
        items = value[relation_page_key]
        outer_metadata = {
            "requested_tokens": requested,
            "original_tokens": original_tokens,
            "returned_tokens": 0,
            "truncated": original_tokens > requested,
            "reused": bool((value.get("response_budget") or {}).get("reused"))
            if isinstance(value.get("response_budget"), dict) else False,
            "unit": "estimated_tokens",
        }
        from .token_accounting import _projection_raw_tokens

        raw_tokens = _projection_raw_tokens(value)
        fitted_page = None
        for count in range(len(items), -1, -1):
            candidate = services_module._normalize_deterministic(services_module.account_projection(
                value, services_module._relation_page_with_prefix(value, value, relation_page_key, items, count),
                _raw_tokens=raw_tokens,
            ))
            candidate["response_budget"] = dict(outer_metadata)
            for _ in range(16):
                returned = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
                candidate["response_budget"]["returned_tokens"] = returned
                candidate["response_budget"]["truncated"] = returned < original_tokens
                accounting = candidate.get("token_efficiency")
                if isinstance(accounting, dict):
                    accounting["protocol_tokens_est"] = estimate_request_once() + returned
                    baseline = accounting.get("baseline_tokens_est")
                    if isinstance(baseline, int) and not isinstance(baseline, bool):
                        signed_delta = baseline - returned
                        accounting["token_savings_delta_est"] = signed_delta
                        accounting["avoided_payload_tokens_est"] = max(0, signed_delta)
                finalized = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
                if finalized == returned and finalized <= requested:
                    fitted_page = candidate
                    break
                if finalized > requested:
                    break
            if fitted_page is not None:
                break
        if fitted_page is None or (items and not fitted_page.get(relation_page_key)):
            failure = {
                "success": False, "status_code": 413, "terminal": True,
                "retryable": False,
                "error": f"The first complete {relation_page_key[:-1]} result exceeds the configured MCP response budget.",
            }
            bounded = services_module._mcp_bounded_error(failure, requested)
            if bounded is not None:
                return bounded
            minimal_failure = {
                "success": False, "status_code": 413, "terminal": True,
                "retryable": False, "error": "response budget exceeded",
            }
            return [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(minimal_failure))], None
        else:
            content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(fitted_page))]
            return content, fitted_page

    if name == "local_ai_coord" and action == "context_compile" and requested == 128 and isinstance(value, dict):
        # Context recovery must fit the actual structured MCP envelope. Never
        # drop the budget contract merely to retain a verbose context snapshot.
        context = value.get("task_context")
        artifact_id = value.get("task_context_artifact_id") or (context.get("artifact_id") if isinstance(context, dict) else None)
        source_budget = value.get("response_budget", {})
        budget_rejected = isinstance(source_budget, dict) and source_budget.get("rejected") is True
        if isinstance(artifact_id, str) and artifact_id or value.get("success") is True or budget_rejected:
            candidates = []
            if isinstance(artifact_id, str) and artifact_id:
                candidates.append({"success": value.get("success") is True,
                                   "task_context_artifact_id": artifact_id,
                                   "response_budget": {"requested_tokens": requested, "returned_tokens": 0}})
            candidates.append({"success": False, "error": "max_response_tokens too small",
                               "next_action": "request_larger_response_budget",
                               "response_budget": {"requested_tokens": requested, "returned_tokens": 0, "rejected": True}})
            for candidate in candidates:
                content = [services_module.mcp_types.TextContent(type="text", text="See structured context recovery.")]
                wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content],
                        "structuredContent": candidate, "isError": False}
                for _ in range(16):
                    returned = services_module.json_tokens(wire)
                    candidate["response_budget"]["returned_tokens"] = returned
                    if services_module.json_tokens(wire) == returned and returned <= requested:
                        return content, candidate

    if action in {"context", "context_compile"} and requested <= 128 and isinstance(value, dict):
        pack = value.get("adaptive_context_pack")
        evidence = pack.get("evidence") if isinstance(pack, dict) else None
        file_line_items = [
            item for item in evidence
            if isinstance(item, dict) and any(key in item for key in ("path", "start_line", "end_line"))
        ] if isinstance(evidence, list) else []
        if file_line_items:
            compact_pack = {
                key: pack[key] for key in ("context_id", "repo_revision", "stale") if key in pack
            }
            compact_pack["evidence"] = [
                {key: item[key] for key in ("evidence_id", "path", "start_line", "end_line", "source") if key in item}
                for item in file_line_items[:1]
            ]
            compact_value = {
                key: value[key] for key in ("success",) if key in value
            }
            compact_value["adaptive_context_pack"] = compact_pack
            compact_value["response_budget"] = {
                "requested_tokens": requested, "original_tokens": original_tokens,
                "returned_tokens": 0, "truncated": True, "unit": "estimated_tokens",
            }
            for structured in (True, False):
                for _ in range(16):
                    returned = services_module.json_tokens(services_module._mcp_wire_view(compact_value, structured=structured))
                    compact_value["response_budget"]["returned_tokens"] = returned
                    finalized = services_module.json_tokens(services_module._mcp_wire_view(compact_value, structured=structured))
                    if finalized == returned and finalized <= requested:
                        content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(compact_value))]
                        return content, compact_value if structured else None

    # The application compactor measures one JSON value, while this finalizer
    # measures both text and structuredContent. Try smaller inner budgets when
    # a candidate fits the former estimate but misses the actual MCP envelope.
    inner_limits = list(dict.fromkeys((
        requested, max(64, requested - 32), max(64, requested // 2),
        max(64, requested // 3), max(64, requested // 4), 64,
    )))
    for inner_limit in inner_limits:
        candidate = services_module.budget_response(
            services_module.copy.deepcopy(value),
            max_tokens=inner_limit,
            profile=profile,
            reuse_key=reuse_key,
            protected_keys=protected,
            token_metadata=token_metadata,
            evidence_store=None,
        )
        if name == "local_ai_repo" and action == "review_diff" and isinstance(value, dict) and isinstance(candidate, dict):
            digest = value.get("review_source_sha256")
            if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                candidate["review_source_sha256"] = digest
        if name == "local_ai_repo" and action == "git_diff" and isinstance(value, dict) and isinstance(candidate, dict):
            digest = value.get("diff_sha256")
            if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                candidate["diff_sha256"] = digest
            for field in ("stats_complete", "paths_complete", "comparison", "rev1", "rev2", "resolved_rev1", "resolved_rev2"):
                if field in value:
                    candidate[field] = value[field]
        if (name == "local_ai_repo" and action == "security_audit"
                and isinstance(value, dict) and isinstance(candidate, dict)
                and isinstance(value.get("findings"), list)):
            returned_findings = candidate.get("findings")
            if not isinstance(returned_findings, list):
                returned_findings = []
                candidate["findings"] = returned_findings
            returned_count = len(returned_findings)
            candidate["findings_returned"] = min(len(value["findings"]), returned_count)
            candidate["findings_truncated"] = (
                value.get("findings_truncated") is True
                or returned_count < len(value["findings"])
            )
        if name in {"local_ai_artifact", "local_ai_repo"} and action == "source" and isinstance(value, dict) and value.get("success") is True:
            if isinstance(candidate, dict) and candidate.get("success") is True and any(candidate.get(key) != value.get(key) for key in SOURCE_SLICE_FIELDS):
                candidate = {
                    "success": False, "status_code": 413, "terminal": True, "retryable": False,
                    "error": "Exact source slice exceeds response budget; increase max_response_tokens or reduce the range/max_chars",
                }
        code_field = {"complete_code": "completion", "scaffold": "code", "speculative_draft": "draft",
                      "generate_tests": "test_code", "generate_tests_for_diff": "test_skeleton"}.get(action)
        code_fields = (("text",) if name == "local_ai_task" and action == "compress" else
                       ("mock_code", "fixture_code") if name == "local_ai_repo" and action == "generate_mocks" else
                       ((code_field,) if code_field else ()))
        if isinstance(value, dict) and value.get("test_code_format") == "fenced_multiple_languages":
            code_fields = (*code_fields, "test_code_format")
        if ((name == "local_ai_task" or (name == "local_ai_repo" and action in {"generate_tests", "generate_tests_for_diff", "generate_mocks"})) and code_fields
                and isinstance(value, dict) and value.get("success") is True
                and isinstance(candidate, dict) and candidate.get("success") is True
                and any(isinstance(value.get(field), str) and candidate.get(field) != value[field] for field in code_fields)):
            candidate = {
                "success": False, "status_code": 413, "terminal": True, "retryable": False,
                "error_code": "response_budget_exceeded", "response_truncated": True,
                "operation_completed": True,
                "error": "Operation completed, but the output exceeds the MCP response envelope.",
                "next_action": "Use a larger max_response_tokens for future completions.",
            }
        if isinstance(candidate, dict):
            previous_meta = candidate.get("response_budget")
            previous_meta = previous_meta if isinstance(previous_meta, dict) else {}
            if name == "local_ai_status" and (
                previous_meta.get("rejected") is True
                or (
                    isinstance(value, dict)
                    and value.get("success") is True
                    and candidate.get("success") is False
                    and candidate.get("error") == "max_response_tokens too small"
                )
            ):
                continue
            detail_checker = getattr(services_module, "detailed_diagnostics_enabled", None)
            include_original_tokens = bool(detail_checker and detail_checker(services_module.CFG))
            candidate["response_budget"] = {
                "requested_tokens": requested,
                **({"original_tokens": previous_meta.get("original_tokens", original_tokens)}
                   if include_original_tokens else {}),
                "returned_tokens": 0,
                "truncated": previous_meta.get("truncated", original_tokens > requested),
                "reused": bool(previous_meta.get("reused")),
                "unit": "estimated_tokens",
                **({"rejected": True} if previous_meta.get("rejected") else {}),
            }
        for _ in range(16):
            returned_tokens = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
            if isinstance(candidate, dict):
                accounting = candidate.get("token_efficiency")
                if isinstance(accounting, dict):
                    accounting["protocol_tokens_est"] = estimate_request_once() + returned_tokens
                    baseline = accounting.get("baseline_tokens_est")
                    if isinstance(baseline, int) and not isinstance(baseline, bool):
                        signed_delta = baseline - returned_tokens
                        accounting["token_savings_delta_est"] = signed_delta
                        accounting["avoided_payload_tokens_est"] = max(0, signed_delta)
                candidate["response_budget"]["returned_tokens"] = returned_tokens
                candidate["response_budget"]["truncated"] = bool(previous_meta.get("truncated")) or returned_tokens < original_tokens
                if previous_meta.get("rejected"):
                    candidate["response_budget"]["rejected"] = True
            finalized = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
            if finalized == returned_tokens and finalized <= requested:
                text_candidate = (
                    {k: v for k, v in candidate.items() if k != "response_budget"}
                    if (arguments.get("action") == "context" and not budget_enabled)
                    else candidate
                )
                content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(text_candidate))]
                return content, candidate
            budget_meta = candidate.get("response_budget") if isinstance(candidate, dict) else None
            if (
                finalized > requested
                and isinstance(budget_meta, dict)
                and budget_meta.get("reused") is False
            ):
                budget_meta.pop("reused", None)

    if name == "local_ai_status" and isinstance(value, dict) and value.get("success") is True:
        # Status identity and capability gates are schema-required. At tight
        # budgets, return an explicitly partial capability map instead of a
        # generic budget error that drops those required fields.
        status_fields = (
            "success", "version", "ollama_online", "active_model", "degraded", "hardware_profile",
        )
        if all(field in value for field in status_fields) and isinstance(value.get("capabilities"), dict):
            candidate = {field: value[field] for field in status_fields}
            candidate["capabilities"] = {}
            for field in ("hub_online", "gpu_admission_state", "vram_pressure",
                          "mcp_catalog_reconnect_required", "mcp_capability_observation"):
                if field in value:
                    candidate[field] = value[field]
            candidate.update(
                truncated=True,
                capabilities_truncated=True,
                next_action="request_larger_response_budget",
            )
            if budget_enabled:
                candidate["response_budget"] = {
                    "requested_tokens": requested, "returned_tokens": 0,
                    "truncated": True, "unit": "estimated_tokens",
                }

            def status_fits() -> bool:
                for _ in range(16):
                    returned = services_module.json_tokens(
                        services_module._mcp_wire_view(candidate, structured=True)
                    )
                    if budget_enabled:
                        candidate["response_budget"]["returned_tokens"] = returned
                    finalized = services_module.json_tokens(
                        services_module._mcp_wire_view(candidate, structured=True)
                    )
                    if finalized == returned:
                        return finalized <= requested
                return False

            source_capabilities = value["capabilities"]
            for name_key, capability in source_capabilities.items():
                if not isinstance(name_key, str) or not isinstance(capability, dict):
                    continue
                compact_capability = {
                    field: capability[field]
                    for field in ("available", "state", "operational_state")
                    if field in capability
                }
                if len(compact_capability) != 3:
                    continue
                candidate["capabilities"][name_key] = compact_capability
                if not status_fits():
                    candidate["capabilities"].pop(name_key)

            if not status_fits():
                candidate["capabilities"].clear()
            candidate["capabilities_truncated"] = len(candidate["capabilities"]) != len(source_capabilities)

            if status_fits() and services_module.validate_operation_output(
                "local_ai_status", "brief", candidate,
            ) is None:
                content = [services_module.mcp_types.TextContent(
                    type="text", text=services_module.json_dumps(candidate),
                )]
                return content, candidate

    # The normal compactor has a 64-token floor. At the smallest transport
    # budgets, build a tighter protected rejection so MCP's required
    # structured result still fits its actual CallToolResult envelope.
    for inner_limit in dict.fromkeys((max(32, requested // 3), max(24, requested // 4), 16, 8)):
        rejection_value = services_module._budget_rejection(
            requested=inner_limit,
            original=original_tokens,
            source=value,
            protected_keys=tuple(dict.fromkeys(("error", "evidence_id", "evidence_ids", *services_module._CONTEXT_PROTECTED_KEYS, *protected))),
        )
        if action in {"context", "context_compile"} and isinstance(value, dict) and not value.get("error"):
            # The inner quota only selects a rejection projection; the outer
            # loop below measures the actual MCP envelope. Keep actionable
            # recovery ahead of optional accounting metadata when the context
            # cannot fit, instead of spending the wire budget on a duplicated
            # error with no way for the agent to obtain the complete context.
            rejection_value["error"] = "max_response_tokens too small"
            rejection_value["next_action"] = "request_larger_response_budget"
        metadata_variants = (
            {
                "requested_tokens": requested, "original_tokens": original_tokens,
                "returned_tokens": 0, "truncated": True, "rejected": True,
                "unit": "estimated_tokens",
            },
            {"requested_tokens": requested, "returned_tokens": 0, "unit": "estimated_tokens", "rejected": True},
            {"requested_tokens": requested, "returned_tokens": 0},
            {"returned_tokens": 0, "unit": "est"},
            {"returned_tokens": 0},
            {},
        )
        for metadata in metadata_variants:
            candidate = services_module.copy.deepcopy(rejection_value)
            if metadata:
                candidate["response_budget"] = dict(metadata)
            else:
                candidate.pop("response_budget", None)
            for _ in range(16):
                wire = services_module._mcp_wire_view(candidate, structured=True)
                returned_tokens = services_module.json_tokens(wire)
                if isinstance(candidate.get("response_budget"), dict):
                    candidate["response_budget"]["returned_tokens"] = returned_tokens
                finalized = services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True))
                if finalized == returned_tokens and finalized <= requested:
                    content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(candidate))]
                    return content, candidate

    # A tiny deterministic error is safer than exposing an over-budget MCP
    # result or claiming a payload was retained when it was not.
    fallback: dict[str, Any] = {"success": False, "error": "tool response exceeds response budget"}
    if isinstance(value, dict):
        ids = value.get("evidence_ids")
        if isinstance(ids, (list, tuple)) and ids:
            fallback["evidence_ids"] = [str(ids[0])[:160]]
        elif value.get("evidence_id"):
            fallback["evidence_id"] = str(value["evidence_id"])[:160]
    fallback["response_budget"] = {
        "requested_tokens": requested,
        "original_tokens": original_tokens,
        "returned_tokens": 0,
        "truncated": True,
        "rejected": True,
        "unit": "estimated_tokens",
    }
    for _ in range(16):
        returned_tokens = services_module.json_tokens(services_module._mcp_wire_view(fallback, structured=True))
        fallback["response_budget"]["returned_tokens"] = returned_tokens
        finalized = services_module.json_tokens(services_module._mcp_wire_view(fallback, structured=True))
        if finalized == returned_tokens and finalized <= requested:
            content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(fallback))]
            return content, fallback
    minimal = {
        "success": False, "error": "budget",
        "response_budget": {"requested_tokens": requested, "returned_tokens": 0},
    }
    for structured in (True, False):
        for _ in range(16):
            returned_tokens = services_module.json_tokens(services_module._mcp_wire_view(minimal, structured=structured))
            minimal["response_budget"]["returned_tokens"] = returned_tokens
            finalized = services_module.json_tokens(services_module._mcp_wire_view(minimal, structured=structured))
            if finalized == returned_tokens and finalized <= requested:
                content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(minimal))]
                return content, minimal if structured else None
    return [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(minimal))], None

def _mcp_budget_payload(name: str, arguments: dict[str, Any], value: Any) -> Any:
    """Project again after pagination/accounting and measure the exact wire."""
    services_module = _get_services_module()
    detail_checker = getattr(services_module, "agent_diagnostics_enabled", None)
    detail_enabled = bool(detail_checker and detail_checker(services_module.CFG, arguments))
    budget_enabled = services_module.agent_response_budget_enabled(arguments, detail_enabled)

    def hide_response_budget(payload: Any) -> Any:
        if not budget_enabled and isinstance(payload, dict):
            budget = payload.pop("response_budget", None)
            if isinstance(budget, dict):
                if budget.get("truncated") is True:
                    payload.setdefault("truncated", True)
                required = budget.get("required_tokens")
                if type(required) is int and required >= 0 and (
                    budget.get("truncated") is True or budget.get("rejected") is True
                ):
                    payload.setdefault("required_tokens", required)
        return payload

    from .mcp_response_budget import is_binary_artifact_metadata, is_evidence_page, is_file_page, is_workspace_page
    from .structural_page_contract import is_structural_page
    from .api_spec_page import is_api_spec_page
    if (is_binary_artifact_metadata(value, name, arguments)
            or is_evidence_page(value, name, arguments.get("action"))
            or is_structural_page(value, name, arguments.get("action"))
            or is_api_spec_page(value, name, arguments.get("action"))
            or is_file_page(value, name, arguments.get("action"))
            or is_workspace_page(value, name, arguments.get("action"))):
        # The receipt-specific fitter already produces the exact mirrored
        # wire; generic artifact finalization must not project it again.
        return services_module._build_mcp_budget_payload(name, arguments, value)

    learning_field = ({
        "candidate_create": "candidate", "candidate_advance": "candidate", "candidate_promote": "decision",
    }.get(arguments.get("action")) if name == "local_ai_task" else None)
    if (learning_field and isinstance(value, dict) and value.get("success") is True
            and isinstance(value.get(learning_field), dict)):
        # A reviewer must never sign a clipped or sanitized candidate. Keep the
        # whole document, or acknowledge the completed mutation without it.
        payload = services_module._agent_output(value, name, arguments)
        requested, _, _, enabled = services_module._response_budget(str(arguments["action"]), {
            "max_response_tokens": arguments.get("max_response_tokens", 0),
            "response_profile": arguments.get("response_profile", ""), "tool": name,
        })
        acknowledgement = {
            "success": True, "mutation_applied": True, "result_omitted": True,
            "candidate_id": value[learning_field].get("candidate_id"),
            "next_action": "read_current_candidate",
            "message": "Learning operation completed; read its current snapshot with HTTP learning action=list.",
        }
        for candidate in (
            payload, acknowledgement,
            {key: item for key, item in acknowledgement.items() if key not in {"message", "candidate_id"}},
            {"success": True, "mutation_applied": True, "result_omitted": True},
        ):
            if not enabled or services_module.json_tokens(services_module._mcp_wire_view(candidate, structured=True)) <= requested:
                return [services_module.mcp_types.TextContent(
                    type="text", text=services_module.json_dumps(candidate),
                )], candidate

    def project_early_result(result: Any) -> Any:
        if not isinstance(result, tuple) or len(result) != 2:
            return result
        contents, structured = result
        if not isinstance(structured, dict):
            return result
        if name == "local_ai_status":
            projector = services_module.project_status_response
        elif name == "local_ai_coord" and arguments.get("action") == "pubsub_poll":
            projector = services_module.project_pubsub_poll_response
        elif (name == "local_ai_coord" and str(arguments.get("action") or "").startswith("task_")):
            safe = services_module._task_private_state_projection(structured)
            projector = None
        elif name == "local_ai_coord" and arguments.get("action") == "wait_for_event":
            projector = services_module.project_wait_event_response
        else:
            projector = services_module.project_agent_response
        if projector is not None:
            safe = projector(structured, enabled=detail_enabled, extra_fields=arguments.get("extra_fields"),
                             include_response_budget=budget_enabled)
        checkpoint_source = (
            services_module._task_private_state_projection(value)
            if name == "local_ai_coord" and str(arguments.get("action") or "").startswith("task_")
            else value
        )
        services_module._restore_checkpoint_projection_fields(checkpoint_source, safe)
        if isinstance(safe, dict):
            if budget_enabled and isinstance(structured.get("response_budget"), dict):
                budget = services_module.copy.deepcopy(structured["response_budget"])
                safe["response_budget"] = budget
            else:
                hide_response_budget(safe)
            for field in ("request_id", "context_id", "evidence_id", "artifact_id"):
                if isinstance(structured.get(field), str):
                    safe[field] = structured[field]
            for field in ("evidence_ids", "artifact_ids"):
                items = structured.get(field)
                if isinstance(items, list) and all(isinstance(item, str) for item in items):
                    safe[field] = items
        if name == "local_ai_status" and len(contents) == 1:
            try:
                text_value = services_module.json.loads(contents[0].text)
            except (AttributeError, TypeError, ValueError):
                text_value = None
            if isinstance(text_value, dict):
                safe_text = projector(text_value, enabled=detail_enabled, extra_fields=arguments.get("extra_fields"),
                                      include_response_budget=budget_enabled)
                services_module._restore_checkpoint_projection_fields(value, safe_text)
                if budget_enabled and isinstance(text_value.get("response_budget"), dict):
                    safe_text["response_budget"] = services_module.copy.deepcopy(text_value["response_budget"])
                else:
                    hide_response_budget(safe_text)
                if safe_text != text_value:
                    contents = [services_module.mcp_types.TextContent(
                        type="text", text=services_module.json_dumps(safe_text),
                    )]
        if (not budget_enabled
                and not (name in {"local_ai_artifact", "local_ai_repo"} and arguments.get("action") == "source")):
            for index, content in enumerate(contents):
                try:
                    text_value = services_module.json.loads(content.text)
                except (AttributeError, TypeError, ValueError):
                    continue
                if isinstance(text_value, dict) and "response_budget" in text_value:
                    clean_text = hide_response_budget(text_value)
                    contents[index] = services_module.mcp_types.TextContent(
                        type="text", text=services_module.json_dumps(clean_text),
                    )
        if safe != structured:
            try:
                mirror = len(contents) == 1 and services_module.json.loads(contents[0].text) == structured
            except (AttributeError, TypeError, ValueError):
                mirror = False
            if mirror:
                contents = [services_module.mcp_types.TextContent(
                    type="text", text=services_module.json_dumps(safe),
                )]
            return contents, safe
        return result

    def artifact_page_prefix() -> Any:
        action = str(arguments.get("action") or "get").lower()
        if (name != "local_ai_artifact" or action not in {"get", "slice"}
                or not isinstance(value, dict) or value.get("success") is not True
                or not isinstance(value.get("artifact_id"), str)
                or isinstance(value.get("offset"), bool) or not isinstance(value.get("offset"), int)
                or not isinstance(value.get("text"), str)):
            return None
        offset, source_text = value["offset"], value["text"]
        if offset < 0:
            return None
        requested, _profile, _reuse_key, enabled = services_module._response_budget(action, {
            "max_response_tokens": arguments.get("max_response_tokens", 0),
            "response_profile": arguments.get("response_profile", ""),
            "reuse_key": arguments.get("reuse_key", ""), "tool": name,
        })
        if not enabled:
            return None
        identity = {key: value[key] for key in ("section", "requested_max_chars", "effective_max_chars") if key in value}
        # A section-relative or explicitly capped cursor is unusable without
        # that same receipt in the text channel. Preserve the existing compact
        # fallback for unrelated scalar gets, but never drop this identity.
        if action == "slice" and not identity:
            return None

        def wire_view(candidate: dict[str, Any]) -> dict[str, Any]:
            wire = services_module._mcp_wire_view(candidate, structured=True)
            if not identity:
                wire["content"][0]["text"] = services_module.json_dumps({
                    key: candidate[key] for key in ("text", "next_offset") if key in candidate
                })
            return wire

        low, high, best = 1, len(source_text), None
        while low <= high:
            chars = (low + high) // 2
            end = offset + chars
            partial = bool(value.get("partial") or value.get("truncated") or chars < len(source_text))
            total_chars = value.get("total_chars")
            has_more = (bool(value.get("has_more")) or value.get("next_offset") is not None
                        or chars < len(source_text) or (type(total_chars) is int and end < total_chars))
            candidate = {
                "success": True, "artifact_id": value["artifact_id"],
                "kind": value.get("kind", "text"), "total_chars": value.get("total_chars", offset + len(source_text)),
                "sections": value.get("sections", []), "offset": offset,
                "text": source_text[:chars], "next_offset": end if has_more else None,
                "has_more": has_more, "partial": partial, "truncated": partial,
                "complete": not has_more and not partial,
                **identity,
                **({"budget_limited": True} if value.get("budget_limited") is True else {}),
                "response_budget": {"requested_tokens": requested, "returned_tokens": 0,
                                    "truncated": partial, "unit": "estimated_tokens"},
            }
            for _ in range(16):
                returned = services_module.json_tokens(wire_view(candidate))
                candidate["response_budget"]["returned_tokens"] = returned
                if services_module.json_tokens(wire_view(candidate)) == returned:
                    break
            if returned <= requested:
                best = candidate
                low = chars + 1
            else:
                high = chars - 1
        if best is None:
            return None
        if identity:
            best = hide_response_budget(best)
        content = [services_module.mcp_types.TextContent(
            type="text", text=wire_view(best)["content"][0]["text"],
        )]
        return content, hide_response_budget(best)

    def pubsub_page_prefix() -> Any:
        if (name != "local_ai_coord" or arguments.get("action") != "pubsub_poll"
                or not isinstance(value, dict) or value.get("success") is not True
                or not isinstance(value.get("messages"), list) or len(value["messages"]) < 2):
            return None
        after_seq = arguments.get("after_seq", 0)
        if after_seq is None:
            after_seq = 0
        if type(after_seq) is not int or after_seq < 0:
            return None
        sequences = []
        for message in value["messages"]:
            if not isinstance(message, dict):
                return None
            sequence = message.get("sequence", message.get("seq"))
            if type(sequence) is not int or sequence <= (sequences[-1] if sequences else after_seq):
                return None
            sequences.append(sequence)

        requested, _profile, _reuse_key, enabled = services_module._response_budget("coord", {
            "max_response_tokens": arguments.get("max_response_tokens", 0),
            "response_profile": arguments.get("response_profile", ""),
            "reuse_key": arguments.get("reuse_key", ""), "tool": name,
        })
        if not enabled:
            return None
        detail_checker = getattr(services_module, "agent_diagnostics_enabled", None)
        detail_enabled = detail_checker(services_module.CFG, arguments) if detail_checker else False
        source = services_module.project_pubsub_poll_response(
            value, enabled=detail_enabled, extra_fields=arguments.get("extra_fields"),
            include_response_budget=services_module.agent_response_budget_enabled(arguments, detail_enabled),
        )
        if not isinstance(source, dict) or not isinstance(source.get("messages"), list):
            return None
        source_messages = source["messages"]
        if len(source_messages) != len(sequences):
            return None

        prior_budget = value.get("response_budget")
        original_tokens = (
            prior_budget.get("original_tokens")
            if isinstance(prior_budget, dict)
            and type(prior_budget.get("original_tokens")) is int
            else services_module.json_tokens(source)
        )
        low, high, best = 1, len(source_messages) - 1, None
        while low <= high:
            count = (low + high) // 2
            candidate = services_module.copy.deepcopy(source)
            candidate["messages"] = source_messages[:count]
            candidate["count"] = count
            candidate["cursor"] = sequences[count - 1]
            candidate["has_more"] = True
            candidate.update(partial=True, truncated=True, complete=False)
            candidate["response_budget"] = {
                "requested_tokens": requested, "original_tokens": original_tokens,
                "returned_tokens": 0, "truncated": True, "unit": "estimated_tokens",
            }
            for _ in range(16):
                returned = services_module.json_tokens(
                    services_module._mcp_wire_view(candidate, structured=True),
                )
                candidate["response_budget"]["returned_tokens"] = returned
                if services_module.json_tokens(
                    services_module._mcp_wire_view(candidate, structured=True),
                ) == returned:
                    break
            if returned <= requested:
                best = candidate
                low = count + 1
            else:
                high = count - 1
        if best is None:
            return None
        best = hide_response_budget(best)
        content = [services_module.mcp_types.TextContent(
            type="text", text=services_module.json_dumps(best),
        )]
        return content, best

    def source_slice_prefix() -> Any:
        if (name not in {"local_ai_artifact", "local_ai_repo"} or arguments.get("action") != "source"
                or not isinstance(value, dict) or value.get("success") is not True
                or not isinstance(value.get("text"), str)
                or isinstance(value.get("offset"), bool) or not isinstance(value.get("offset"), int)):
            return None
        from .source_slice import source_page_prefix
        offset, source_text = value["offset"], value["text"]
        requested, _profile, _reuse_key, enabled = services_module._response_budget("artifact", {
            "max_response_tokens": arguments.get("max_response_tokens", 0),
            "response_profile": arguments.get("response_profile", ""),
            "reuse_key": arguments.get("reuse_key", ""), "tool": name,
        })
        if not enabled or offset < 0 or not source_text:
            return None
        def wire_view(candidate: dict[str, Any]) -> dict[str, Any]:
            wire = services_module._mcp_wire_view(candidate, structured=True)
            wire["content"][0]["text"] = candidate["text"]
            return wire

        def bounded_error() -> Any:
            candidate = {
                "success": False, "status_code": 413, "terminal": True, "retryable": False,
                "error": "Required source identity exceeds response budget",
                "response_budget": {"requested_tokens": requested, "returned_tokens": 0,
                                    "truncated": True, "unit": "estimated_tokens"},
            }
            for _ in range(16):
                wire = services_module._mcp_wire_view(candidate, structured=True)
                wire["content"][0]["text"] = candidate["error"]
                returned = services_module.json_tokens(wire)
                candidate["response_budget"]["returned_tokens"] = returned
                wire = services_module._mcp_wire_view(candidate, structured=True)
                wire["content"][0]["text"] = candidate["error"]
                if services_module.json_tokens(wire) == returned:
                    break
            if returned > requested:
                return None
            content = [services_module.mcp_types.TextContent(
                type="text", text=candidate["error"],
            )]
            return content, hide_response_budget(candidate)

        low, high, best = 1, len(source_text), None
        while low <= high:
            chars = (low + high) // 2
            candidate = {"success": True, **source_page_prefix(value, chars),
                         "response_budget": {"requested_tokens": requested, "returned_tokens": 0,
                                             "unit": "estimated_tokens"}}
            for _ in range(16):
                returned = services_module.json_tokens(wire_view(candidate))
                candidate["response_budget"]["returned_tokens"] = returned
                if services_module.json_tokens(wire_view(candidate)) == returned:
                    break
            if returned <= requested:
                best = candidate
                low = chars + 1
            else:
                high = chars - 1
        if best is None:
            return bounded_error()
        content = [services_module.mcp_types.TextContent(type="text", text=wire_view(best)["content"][0]["text"])]
        return content, hide_response_budget(best)

    def batch_recovery_wire(source: dict[str, Any]) -> Any:
        artifact_id = source.get("output_artifact_id")
        if not isinstance(artifact_id, str) or not artifact_id or source.get("request_not_sent") is True:
            return None
        requested, _, _, enabled = services_module._response_budget("batch", {
            "max_response_tokens": arguments.get("max_response_tokens", 0),
            "response_profile": arguments.get("response_profile", ""),
            "reuse_key": arguments.get("reuse_key", ""), "tool": name,
        })
        if not enabled:
            return None
        recover = {"success": False, "outcome_unknown": True, "retryable": False, "do_not_retry": True,
                   "output_artifact_id": artifact_id}
        if isinstance(source.get("request_id"), str):
            recover["request_id"] = source["request_id"]
        recover["response_budget"] = {"requested_tokens": requested, "returned_tokens": 0, "truncated": True}
        text_value = {"output_artifact_id": artifact_id, "do_not_retry": True}
        content = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(text_value))]
        wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content],
                "structuredContent": recover, "isError": False}
        for _ in range(16):
            actual = services_module.json_tokens(wire)
            recover["response_budget"]["returned_tokens"] = actual
            if services_module.json_tokens(wire) == actual:
                break
        return (content, recover) if services_module.json_tokens(wire) <= requested else None

    if (name == "local_ai_task" and arguments.get("action") == "batch"
            and isinstance(value, dict) and value.get("outcome_unknown") is True):
        recovery = batch_recovery_wire(value)
        if recovery is not None:
            return project_early_result(recovery)
    contents, structured = services_module._build_mcp_budget_payload(name, arguments, value)
    if (name == "local_ai_repo" and arguments.get("action") == "knowledge_query"
            and isinstance(value, dict) and value.get("success") is True):
        evidence_keys = [
            key for key in ("business_logic_draft", "business_logic_search",
                            "business_logic_source_page", "business_logic_record_page")
            if isinstance(value.get(key), dict)
        ]
        if (("business_logic_record_page" in evidence_keys or value.get("query_mode") == "business_logic_record_page")
                and isinstance(value.get("records"), list)):
            evidence_keys.append("records")
        # Compare with the public projection. Diagnostics filtering can remove
        # internal scan counters even when the evidence graph is unchanged.
        safe = services_module._agent_output(value, name, arguments) if evidence_keys else {}
        if evidence_keys and (not isinstance(structured, dict) or any(
                not _same_wire_value(safe.get(key), structured.get(key)) or key not in safe for key in evidence_keys)):
            from .mcp_response_compact import _shorter_business_pages

            requested, _, _, _ = services_module._response_budget("knowledge_query", {
                "max_response_tokens": arguments.get("max_response_tokens", 0),
                "response_profile": arguments.get("response_profile", ""), "tool": name,
            })
            # Keep the evidence graph once in structuredContent when duplicating
            # it in the text channel would silently discard the query result.
            def pages() -> Any:
                if not isinstance(safe, dict) or any(key not in safe for key in evidence_keys):
                    return
                yield safe
                if "business_logic_source_page" in evidence_keys:
                    source_page = safe["business_logic_source_page"]
                    draft = source_page.get("business_logic")
                    if isinstance(draft, dict):
                        for shorter in _shorter_business_pages(draft):
                            yield {**safe, "business_logic_source_page": {**source_page, "business_logic": shorter},
                                   "partial": True, "truncated": True, "complete": False}
                if "business_logic_draft" in evidence_keys:
                    base = safe
                    if safe.get("query_mode") == "business_logic_overview" and "records" not in evidence_keys:
                        # The separate records page remains available. Do not
                        # keep an answer after omitting the records it cites.
                        base = {key: item for key, item in safe.items()
                                if key not in {"records", "grounded_answer", "graph", "record_history"}}
                        if len(base) != len(safe):
                            base.update(partial=True, truncated=True, complete=False, records_omitted=True)
                            yield base
                    for draft in _shorter_business_pages(safe["business_logic_draft"]):
                        yield {**base, "business_logic_draft": draft, "partial": True,
                               "truncated": True, "complete": False}

            message = "Business logic and citations are in structuredContent."
            for candidate in pages():
                candidate = {**candidate}
                candidate.pop("response_budget", None)
                if budget_enabled:
                    candidate["response_budget"] = {
                        "requested_tokens": requested, "returned_tokens": 0, "unit": "estimated_tokens",
                        "truncated": bool(candidate.get("truncated")),
                    }
                for _ in range(8):
                    wire = services_module._mcp_wire_view(candidate, structured=True)
                    wire["content"][0]["text"] = message
                    measured = services_module.json_tokens(wire)
                    if measured > requested:
                        break
                    if not budget_enabled or candidate["response_budget"]["returned_tokens"] == measured:
                        return [services_module.mcp_types.TextContent(type="text", text=message)], candidate
                    candidate["response_budget"]["returned_tokens"] = measured
            return project_early_result(services_module._build_mcp_budget_payload(name, arguments, {
                "success": False, "terminal": True, "retryable": False, "status_code": 413,
                "error": "Business logic and citations exceed the response budget.",
            }))
    if (name in {"local_ai_artifact", "local_ai_repo"} and arguments.get("action") == "source"
            and isinstance(value, dict) and value.get("success") is True
            and isinstance(value.get("text"), str)):
        from .source_slice import source_page_prefix
        returned_text = structured.get("text") if isinstance(structured, dict) else None
        valid_prefix = (isinstance(returned_text, str) and value["text"].startswith(returned_text)
                        and (not value["text"] or bool(returned_text)))
        if (not isinstance(structured, dict) or structured.get("success") is not True or not valid_prefix
                or any(key not in structured or structured[key] != item
                       for key, item in source_page_prefix(value, len(returned_text)).items())):
            partial_source = source_slice_prefix()
            if partial_source is not None:
                return partial_source
            return project_early_result(services_module._build_mcp_budget_payload(name, arguments, {
                "success": False, "status_code": 413, "terminal": True,
                "retryable": False, "error": "Source identity exceeds response budget",
            }))
    if ((name, arguments.get("action")) in (
                ("local_ai_coord", "context_compile"), ("local_ai_repo", "context"),
            )
            and type(arguments.get("max_response_tokens")) is int
            and arguments["max_response_tokens"] >= 128 and isinstance(value, dict)):
        requested = arguments["max_response_tokens"]

        def artifact_pointer(candidate: Any) -> str:
            if not isinstance(candidate, dict):
                return ""
            pointer = candidate.get("task_context_artifact_id")
            if not isinstance(pointer, str) or not pointer:
                nested = candidate.get("task_context")
                pointer = nested.get("artifact_id") if isinstance(nested, dict) else None
            return pointer if isinstance(pointer, str) else ""

        try:
            text_value = services_module.json.loads(contents[0].text)
        except (IndexError, AttributeError, ValueError):
            text_value = None
        projected = structured if isinstance(structured, dict) else text_value
        source_pointer = artifact_pointer(value)
        # Compaction may discard a retrieval identity or shorten a budget
        # error. Recover that protocol decision from the original response,
        # while preserving unrelated scope, transport, and operation failures.
        source_failure = value.get("success") is False and bool(value.get("error")) and (
            value.get("error") not in ("max_response_tokens too small", "compiled context requires artifact retrieval")
            and value.get("next_action") not in ("read_task_context_artifact", "request_larger_response_budget")
        )
        lost_pointer = bool(source_pointer and artifact_pointer(projected) != source_pointer) and not source_failure
        budget_failure = not source_failure and (
            (isinstance(projected, dict) and projected.get("success") is False
             and projected.get("error") == "max_response_tokens too small")
            or value.get("error") == "max_response_tokens too small"
            or value.get("next_action") == "request_larger_response_budget"
        )
        if lost_pointer or budget_failure:
            rejection: dict[str, Any] = {"success": False, "error": "max_response_tokens too small",
                         "next_action": "request_larger_response_budget",
                         "response_budget": {"requested_tokens": requested, "returned_tokens": 0, "rejected": True}}
            candidates = [rejection]
            if source_pointer:
                candidates.insert(0, {
                    "success": False, "complete": False, "partial": True,
                    "error": "compiled context requires artifact retrieval",
                    "next_action": "read_task_context_artifact",
                    "task_context_artifact_id": source_pointer,
                    "response_budget": {"requested_tokens": requested, "returned_tokens": 0, "truncated": True},
                })
            request_id = value.get("request_id")
            if (requested > 128 and isinstance(request_id, str) and 0 < len(request_id) <= 160
                    and all(32 <= ord(char) < 127 for char in request_id)):
                for candidate in candidates:
                    candidate["request_id"] = request_id
            # The finalizer always emits structuredContent, including when
            # a caller returns a text-only tuple. Fit the real envelope:
            # prefer a JSON mirror, then a short human-readable companion.
            for candidate in candidates:
                for compact_text in (False, True):
                    for _ in range(16):
                        text = ("Read the exact task_context_artifact_id."
                                if candidate.get("task_context_artifact_id")
                                else "Increase max_response_tokens.") if compact_text else services_module.json_dumps(candidate)
                        content = [services_module.mcp_types.TextContent(type="text", text=text)]
                        wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content],
                                "structuredContent": candidate, "isError": False}
                        returned = services_module.json_tokens(wire)
                        if candidate["response_budget"]["returned_tokens"] == returned:
                            break
                        candidate["response_budget"]["returned_tokens"] = returned
                    if services_module.json_tokens(wire) <= requested:
                        if not detail_enabled:
                            public_candidate = hide_response_budget(
                                services_module.copy.deepcopy(candidate),
                            )
                            if not compact_text:
                                text = services_module.json_dumps(public_candidate)
                                content = [services_module.mcp_types.TextContent(
                                    type="text", text=text,
                                )]
                            return content, public_candidate
                        return content, candidate
    if (name == "local_ai_coord" and arguments.get("action") == "wait_for_event"
            and isinstance(value, dict) and value.get("success") is True):
        try:
            text_value = services_module.json.loads(next(item.text for item in contents if item.type == "text"))
        except (StopIteration, ValueError, TypeError):
            text_value = None
        expected = {key: value[key] for key in ("message", "event") if key in value}
        def exact_wait_payload(candidate: Any) -> bool:
            return isinstance(candidate, dict) and all(
                key in candidate and services_module.json.dumps(candidate[key], sort_keys=True, separators=(",", ":"))
                == services_module.json.dumps(item, sort_keys=True, separators=(",", ":"))
                for key, item in expected.items()
            )
        if not exact_wait_payload(structured) or not exact_wait_payload(text_value):
            rejection = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                         "error": "Event exceeds response budget; increase max_response_tokens"}
            return project_early_result(services_module._build_mcp_budget_payload(name, arguments, rejection))
    if (name == "local_ai_coord" and arguments.get("action") == "pubsub_poll"
            and isinstance(value, dict) and value.get("success") is True
            and isinstance(value.get("messages"), list)):
        try:
            text_value = services_module.json.loads(next(item.text for item in contents if item.type == "text"))
        except (StopIteration, ValueError, TypeError):
            text_value = None
        expected_messages = services_module.json.dumps(value["messages"], sort_keys=True, separators=(",", ":"))
        if (not isinstance(structured, dict)
                or services_module.json.dumps(structured.get("messages"), sort_keys=True, separators=(",", ":")) != expected_messages
                or not isinstance(text_value, dict)
                or services_module.json.dumps(text_value.get("messages"), sort_keys=True, separators=(",", ":")) != expected_messages):
            partial_page = pubsub_page_prefix()
            if partial_page is not None:
                return partial_page
            rejection = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                         "error": "The first complete pubsub message exceeds response budget; increase max_response_tokens"}
            return project_early_result(services_module._build_mcp_budget_payload(name, arguments, rejection))
    artifact_action = str(arguments.get("action") or "get").lower()
    if (name == "local_ai_artifact" and artifact_action in {"get", "slice"}
            and arguments.get("binary") is not True
            and isinstance(value, dict) and value.get("success") is True):
        if isinstance(value.get("text"), str):
            identity = {key: value[key] for key in ("section", "requested_max_chars", "effective_max_chars") if key in value}
            if identity:
                identity["artifact_id"] = value.get("artifact_id")

            def exact_or_partial(candidate: Any) -> bool:
                if (not isinstance(candidate, dict) or not isinstance(candidate.get("text"), str)
                        or any(candidate.get(key) != expected for key, expected in identity.items())):
                    return False
                exact = (
                    candidate["text"] == value["text"]
                    and candidate.get("offset") == value.get("offset")
                    and candidate.get("next_offset") == value.get("next_offset")
                )
                partial = (
                    candidate.get("partial") is True and candidate.get("truncated") is True
                    and candidate.get("complete") is False
                    and value["text"].startswith(candidate["text"])
                    and candidate.get("offset") == value.get("offset")
                    and candidate.get("next_offset") == candidate.get("offset", 0) + len(candidate["text"])
                )
                return exact or partial

            try:
                text_value = services_module.json.loads(contents[0].text) if len(contents) == 1 else None
            except (AttributeError, TypeError, ValueError):
                text_value = None
            mirrored = (
                isinstance(structured, dict) and isinstance(text_value, dict)
                and all(structured.get(key) == text_value.get(key)
                        for key in ("text", "offset", "next_offset", "partial", "truncated", "complete"))
            )
            if not (exact_or_partial(structured) and exact_or_partial(text_value) and mirrored):
                partial_page = artifact_page_prefix()
                if partial_page is not None:
                    return partial_page
                rejection = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                             "error": "Reduce max_chars or increase max_response_tokens: artifact page exceeds response budget",
                             "artifact_id": value.get("artifact_id", "")}
                if identity:
                    requested, _, _, enabled = services_module._response_budget(artifact_action, {
                        "max_response_tokens": arguments.get("max_response_tokens", 0),
                        "response_profile": arguments.get("response_profile", ""),
                        "reuse_key": arguments.get("reuse_key", ""), "tool": name,
                    })
                    # Even a minimum quota must tell either MCP channel that
                    # no usable scalar page was returned. Drop optional error
                    # detail before dropping the typed terminal status.
                    short = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                             "error": "Artifact page exceeds budget"}
                    for candidate in (rejection, short):
                        wire = services_module._mcp_wire_view(candidate, structured=True)
                        if not enabled or services_module.json_tokens(wire) <= requested:
                            return [services_module.mcp_types.TextContent(type="text", text=wire["content"][0]["text"])], candidate
                    return [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(short))], short
                return project_early_result(services_module._build_mcp_budget_payload(name, arguments, rejection))
        elif isinstance(value.get("slices"), list):
            fields = ("slices", "truncated", "budget_limited")
            try:
                text_value = services_module.json.loads(contents[0].text) if len(contents) == 1 else None
            except (AttributeError, TypeError, ValueError):
                text_value = None
            if (not isinstance(structured, dict) or not isinstance(text_value, dict)
                    or any(candidate.get(key) != value.get(key)
                           for candidate in (structured, text_value) for key in fields)):
                rejection = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                             "error": "Reduce max_chars or increase max_response_tokens: artifact page exceeds response budget",
                             "artifact_id": value.get("artifact_id", "")}
                return project_early_result(services_module._build_mcp_budget_payload(name, arguments, rejection))
        else:
            rejection = {"success": False, "status_code": 413, "terminal": True, "retryable": False,
                         "error": "Reduce max_chars or increase max_response_tokens: artifact page exceeds response budget",
                         "artifact_id": value.get("artifact_id", "")}
            return project_early_result(services_module._build_mcp_budget_payload(name, arguments, rejection))
    if name == "local_ai_task" and arguments.get("action") == "batch" and isinstance(value, dict):
        original_items = value.get("results")
        returned_items = structured.get("results") if isinstance(structured, dict) else None
        if isinstance(original_items, list):
            items_retained = services_module._batch_items_retained(original_items, returned_items)
            if not items_retained:
                rejection = {"success": False, "error": "batch result unavailable in bounded response"}
                if value.get("request_not_sent") is True:
                    rejection["request_not_sent"] = True
                else:
                    rejection["outcome_unknown"] = True
                    rejection["retryable"] = False
                if isinstance(value.get("request_id"), str):
                    rejection["request_id"] = value["request_id"]
                if isinstance(value.get("output_artifact_id"), str):
                    rejection["output_artifact_id"] = value["output_artifact_id"]
                recovery = batch_recovery_wire(rejection)
                if recovery is not None:
                    return project_early_result(recovery)
                requested, _, _, _ = services_module._response_budget("batch", {
                    "max_response_tokens": arguments.get("max_response_tokens", 0),
                    "response_profile": arguments.get("response_profile", ""),
                    "reuse_key": arguments.get("reuse_key", ""), "tool": name,
                })
                bounded = services_module._mcp_bounded_error(rejection, requested)
                return project_early_result(
                    bounded if bounded is not None
                    else services_module._build_mcp_budget_payload(name, arguments, rejection)
                )
    if not isinstance(structured, dict):
        return contents, structured
    is_task_response = name == "local_ai_coord" and str(arguments.get("action") or "").startswith("task_")
    projector = (services_module.project_status_response if name == "local_ai_status"
                 else services_module.project_pubsub_poll_response if name == "local_ai_coord" and arguments.get("action") == "pubsub_poll"
                 else services_module.project_wait_event_response if name == "local_ai_coord" and arguments.get("action") == "wait_for_event"
                 else services_module.project_agent_response)
    safe = (
        services_module._task_private_state_projection(structured)
        if is_task_response
        else projector(structured, enabled=detail_enabled, extra_fields=arguments.get("extra_fields"),
                       include_response_budget=budget_enabled)
    )
    checkpoint_source = (
        services_module._task_private_state_projection(value) if is_task_response else value
    )
    services_module._restore_checkpoint_projection_fields(checkpoint_source, safe)
    def restore_wire_fields(source: dict[str, Any], target: dict[str, Any]) -> None:
        hide_response_budget(target)
        if (name in {"local_ai_artifact", "local_ai_repo"} and arguments.get("action") == "source"
                and source.get("success") is True and source.get("action") == "source"):
            from .source_slice import SOURCE_SLICE_FIELDS
            target.update({key: source[key] for key in SOURCE_SLICE_FIELDS if key in source})
        if name == "local_ai_repo" and arguments.get("action") == "search" and source.get("success") is True:
            from .mcp_response_budget import restore_search_page_metadata

            restore_search_page_metadata(source, target)
        if name == "local_ai_repo" and arguments.get("action") == "review_diff":
            digest = source.get("review_source_sha256")
            if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                target["review_source_sha256"] = digest
        if name == "local_ai_repo" and arguments.get("action") == "git_diff":
            for field in ("diff_sha256", "stats_complete", "paths_complete", "comparison",
                          "rev1", "rev2", "resolved_rev1", "resolved_rev2"):
                if field in source:
                    target[field] = source[field]
        if (name == "local_ai_coord" and arguments.get("action") == "plan_update"
                and source.get("success") is True
                and isinstance(source.get("mutation_applied"), bool)
                and isinstance(source.get("plan_id"), str)
                and isinstance(source.get("file_revision"), str)):
            for field in ("plan_id", "file_revision", "mutation_applied", "no_op"):
                if field in source:
                    target[field] = source[field]
        if budget_enabled and isinstance(source.get("response_budget"), dict):
            target["response_budget"] = services_module.copy.deepcopy(source["response_budget"])
        for field in ("request_id", "context_id", "evidence_id", "artifact_id"):
            if isinstance(source.get(field), str):
                target[field] = source[field]
        for field in ("evidence_ids", "artifact_ids"):
            items = source.get(field)
            if isinstance(items, list) and all(isinstance(item, str) for item in items):
                target[field] = items
        if name == "local_ai_task" and arguments.get("action") == "hardware_benchmark":
            target.update({
                key: source[key] for key in services_module._HARDWARE_BENCHMARK_PROTECTED_KEYS
                if key in source
            })
        compact_response = str(arguments.get("response_profile") or "").strip().lower() == "compact"
        if (not compact_response and target.get("success") is False
                and isinstance(source.get("request_id"), str)):
            target["request_id"] = source["request_id"][:160]
        if (type(arguments.get("max_response_tokens")) is int
                and arguments["max_response_tokens"] >= 128 and not compact_response
                and budget_enabled and isinstance(source.get("response_budget"), dict)):
            target["response_budget"] = services_module.copy.deepcopy(source["response_budget"])
        if (name == "local_ai_coord" and arguments.get("action") == "context_compile"
                and type(arguments.get("max_response_tokens")) is int
                and arguments["max_response_tokens"] > 0
                and budget_enabled and isinstance(source.get("response_budget"), dict)):
            target["response_budget"] = services_module.copy.deepcopy(source["response_budget"])
            for key in ("next_action", "task_context_artifact_id"):
                if isinstance(source.get(key), str):
                    target[key] = source[key]

    if isinstance(safe, dict):
        restore_wire_fields(structured, safe)
    if (not budget_enabled
            and not (name in {"local_ai_artifact", "local_ai_repo"} and arguments.get("action") == "source")):
        for index, content in enumerate(contents):
            try:
                text_value = services_module.json.loads(content.text)
            except (AttributeError, TypeError, ValueError):
                continue
            if isinstance(text_value, dict) and "response_budget" in text_value:
                clean_text = hide_response_budget(text_value)
                contents[index] = services_module.mcp_types.TextContent(
                    type="text", text=services_module.json_dumps(clean_text),
                )
    try:
        raw_source_text = (
            name in {"local_ai_artifact", "local_ai_repo"} and arguments.get("action") == "source"
            and structured.get("success") is True and len(contents) == 1
            and contents[0].text == structured.get("text")
        )
        text_value = services_module.json.loads(contents[0].text) if len(contents) == 1 and not raw_source_text else None
        if isinstance(text_value, dict):
            text_safe = (
                services_module._task_private_state_projection(text_value)
                if is_task_response
                else projector(text_value, enabled=detail_enabled, extra_fields=arguments.get("extra_fields"),
                               include_response_budget=budget_enabled)
            )
            services_module._restore_checkpoint_projection_fields(checkpoint_source, text_safe)
            if isinstance(text_safe, dict):
                restore_wire_fields(text_value, text_safe)
            mirror = text_safe == safe
            mirror_needs_update = mirror and text_value != safe
        else:
            mirror = False
            mirror_needs_update = False
    except (ValueError, AttributeError):
        mirror = False
        mirror_needs_update = False
    if safe == structured and not mirror_needs_update and not (
        arguments.get("action") == "context" and isinstance(safe, dict)
        and isinstance(safe.get("response_budget"), dict)
    ):
        return contents, structured
    if name == "local_ai_status" and len(contents) == 1:
        try:
            text_value = services_module.json.loads(contents[0].text)
        except (AttributeError, TypeError, ValueError):
            text_value = None
        if isinstance(text_value, dict):
            safe_text = projector(text_value, enabled=detail_enabled, extra_fields=arguments.get("extra_fields"),
                                  include_response_budget=budget_enabled)
            if budget_enabled and isinstance(text_value.get("response_budget"), dict):
                budget = services_module.copy.deepcopy(text_value["response_budget"])
                safe_text["response_budget"] = budget
            else:
                hide_response_budget(safe_text)
            if safe_text != text_value:
                contents = [services_module.mcp_types.TextContent(
                    type="text", text=services_module.json_dumps(safe_text),
                )]
    # Task-memory responses can have a short human-readable text companion.
    # Keep that companion; JSON mirrors must match the structured result.
    budget = safe.get("response_budget")
    request_token_estimate = None
    for _ in range(16):
        if mirror:
            text_payload = (
                {k: v for k, v in safe.items() if k != "response_budget"}
                if (arguments.get("action") == "context" and not budget_enabled)
                else safe
            )
            contents = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(text_payload))]
        wire = {
            "content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
            "structuredContent": safe, "isError": False,
        }
        returned = services_module.json_tokens(wire)
        if isinstance(budget, dict):
            budget["returned_tokens"] = returned
        accounting = safe.get("token_efficiency")
        if isinstance(accounting, dict):
            if request_token_estimate is None:
                request_token_estimate = services_module.tool_request_tokens(name, arguments)
            accounting["protocol_tokens_est"] = request_token_estimate + returned
            baseline = accounting.get("baseline_tokens_est")
            if isinstance(baseline, int) and not isinstance(baseline, bool):
                accounting["token_savings_delta_est"] = baseline - returned
                accounting["avoided_payload_tokens_est"] = max(0, baseline - returned)
        if mirror:
            text_payload = (
                {k: v for k, v in safe.items() if k != "response_budget"}
                if (arguments.get("action") == "context" and not budget_enabled)
                else safe
            )
            contents = [services_module.mcp_types.TextContent(type="text", text=services_module.json_dumps(text_payload))]
        wire["content"] = [item.model_dump(mode="json", exclude_none=True) for item in contents]
        if services_module.json_tokens(wire) == returned:
            break
    return contents, safe

async def _compact_mcp_call_tool(name: str, arguments: dict[str, Any]) -> Any:
    services_module = _get_services_module()
    # Status is a lightweight health read. Tool discovery reconciles the
    # configured catalog without loading historical evaluation evidence.
    call_started = time.monotonic()
    arguments = dict(arguments)
    # Validate the caller's exact request. Guessing a root, rewriting an action,
    # dropping fields or stripping source text changes the authorized operation.
    pending_accounting: list[dict[str, Any]] = []
    pending_token = services_module._PENDING_MCP_ACCOUNTING.set(pending_accounting)
    pending_adoption = _PendingWireAdoption()
    adoption_token = _CURRENT_WIRE_ADOPTION.set(pending_adoption)
    pending_context_reuse: list[dict[str, Any] | None] | None = [] if arguments.get("reuse_key") else None
    context_reuse_token = (_PENDING_WIRE_CONTEXT_REUSE.set(pending_context_reuse)
                           if pending_context_reuse is not None else None)
    call_token = services_module._CURRENT_MCP_CALL_ARGUMENTS.set((name, dict(arguments)))
    session_token = services_module._CURRENT_OPENCODE_SESSION_ID.set(_current_opencode_session_id())
    instance_token = services_module._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.set(_current_opencode_client_instance_id())

    def finalize(result: Any, *, account_unwrapped_error: bool = False) -> Any:
        if not isinstance(result, tuple) or len(result) != 2:
            return result
        contents, structured_value = result
        if isinstance(structured_value, dict):
            context_rejection = (
                name == "local_ai_coord"
                and str(arguments.get("action") or "").lower() in {"context", "context_compile"}
                and structured_value.get("success") is False
                and structured_value.get("error") == "max_response_tokens too small"
            )
            if context_rejection:
                structured_value.setdefault("next_action", "request_larger_response_budget")
            if name == "local_ai_status" or context_rejection:
                safe_value = services_module._agent_output(structured_value, name, arguments)
                try:
                    parsed_text = services_module.json.loads(contents[0].text) if len(contents) == 1 else None
                except (AttributeError, TypeError, ValueError):
                    parsed_text = None
                if isinstance(parsed_text, dict):
                    safe_text = services_module._agent_output(parsed_text, name, arguments)
                    if safe_text != parsed_text:
                        contents = [services_module.mcp_types.TextContent(
                            type="text", text=services_module.json_dumps(safe_text),
                        )]
                structured_value = safe_value
        active_adapter = (
            services_module._client_adapter if getattr(services_module, "_SHARED_HTTP_TRANSPORT", False)
            else services_module.ClientRegistry.get(agent_header=services_module.os.environ.get("LOCAL_AI_AGENT"))
        )
        if active_adapter.capabilities.prompt_cache_shield:
            if structured_value is not None:
                normalized = active_adapter.normalize_for_cache(structured_value)
                # Cache-key normalization may round floats. Emitted contracts,
                # message payloads and evidence must retain their exact values.
                if _same_wire_value(structured_value, normalized):
                    structured_value = normalized
            elif contents and hasattr(contents[0], "text"):
                try:
                    parsed = services_module.json.loads(contents[0].text)
                    normalized = active_adapter.normalize_for_cache(parsed)
                    if _same_wire_value(parsed, normalized):
                        norm_text = services_module.json_dumps(normalized)
                        contents = [services_module.mcp_types.TextContent(type="text", text=norm_text)]
                except Exception:
                    pass
        if structured_value is None:
            text_value = contents[0].text
            try:
                candidate_value = services_module.json.loads(text_value)
            except Exception:
                candidate_value = {}
            context_rejection = (
                name == "local_ai_coord"
                and str(arguments.get("action") or "").lower() in {"context", "context_compile"}
                and isinstance(candidate_value, dict)
                and candidate_value.get("success") is False
                and candidate_value.get("error") == "max_response_tokens too small"
            )
            if context_rejection:
                candidate_value.setdefault("next_action", "request_larger_response_budget")
            if name == "local_ai_status" or context_rejection:
                candidate_value = services_module._agent_output(candidate_value, name, arguments)
                text_value = services_module.json_dumps(candidate_value)
                contents = [services_module.mcp_types.TextContent(type="text", text=text_value)]
            emitted_response = {
                "content": [{"type": "text", "text": text_value}],
                "structuredContent": candidate_value,
                "isError": False,
            }
            result = (contents, candidate_value)
        else:
            candidate_value = structured_value
            result = (contents, candidate_value)
            emitted_response = {
                "content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
                "structuredContent": candidate_value, "isError": False,
            }
        # Status filtering and cache normalization run after wire compaction.
        # Reconcile the complete emitted envelope here, never the inner JSON
        # token count produced by the ordinary Python response projector.
        budget = candidate_value.get("response_budget") if isinstance(candidate_value, dict) else None
        emitted_tokens = services_module.json_tokens(emitted_response)
        if isinstance(budget, dict):
            text_payloads = []
            raw_source_text = (
                name in {"local_ai_artifact", "local_ai_repo"} and arguments.get("action") == "source"
                and candidate_value.get("success") is True and len(contents) == 1
                and contents[0].text == candidate_value.get("text")
            )
            # A source file may itself contain a response_budget JSON key.
            # Only mutate actual mirrored protocol envelopes, never file text.
            if not raw_source_text:
                for index, content in enumerate(contents):
                    try:
                        payload = services_module.json.loads(content.text)
                    except (AttributeError, TypeError, ValueError):
                        continue
                    if isinstance(payload, dict) and isinstance(payload.get("response_budget"), dict):
                        text_payloads.append((index, payload))
            for _ in range(16):
                returned = emitted_tokens
                budget["returned_tokens"] = returned
                for index, payload in text_payloads:
                    payload["response_budget"]["returned_tokens"] = returned
                    contents[index] = services_module.mcp_types.TextContent(
                        type="text", text=services_module.json_dumps(payload),
                    )
                emitted_response["content"] = [item.model_dump(mode="json", exclude_none=True) for item in contents]
                emitted_tokens = services_module.json_tokens(emitted_response)
                if emitted_tokens == returned:
                    break
            result = (contents, candidate_value)
        requested, _, _, enabled = services_module._response_budget(str(arguments.get("action") or name), {
            "max_response_tokens": arguments.get("max_response_tokens", 0),
            "response_profile": arguments.get("response_profile", ""), "tool": name,
        })
        if enabled and emitted_tokens > requested:
            # A changed count can require another digit in both JSON mirrors.
            # Refit against the same hard quota before accounting or emission.
            contents, candidate_value = services_module._mcp_budget_payload(name, arguments, candidate_value)
            result = (contents, candidate_value)
            emitted_response = {
                "content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
                "structuredContent": candidate_value, "isError": False,
            }
            emitted_tokens = services_module.json_tokens(emitted_response)
        # No further changes to this private wire occur below. The same final
        # token receipt supplies quota and every pending accounting event.
        wire_response_receipt = (emitted_response, emitted_tokens)
        adoption_items = pending_adoption.close()
        wire_duration_ms = (services_module.time.monotonic() - call_started) * 1000
        outcome = services_module._operation_outcome(candidate_value)
        wire_success = None if outcome in {"in_progress", "outcome_unknown"} else outcome in {"used", "fallback_used"}
        for item in adoption_items:
            _record_wire_adoption_item(services_module, item, candidate_value, duration_ms=wire_duration_ms)
        for item in pending_accounting:
            measured = dict(item["measured"])
            raw_tokens = max(0, int(measured.get("raw_response_tokens_est", 0) or 0))
            input_saved = max(0, int(measured.get("gross_input_tokens_avoided_est", 0) or 0))
            measured["projected_response_tokens_est"] = emitted_tokens
            if raw_tokens:
                output_saved = max(0, raw_tokens - emitted_tokens)
                measured["gross_output_tokens_avoided_est"] = output_saved
                measured["output_savings_source"] = "response_compaction" if output_saved else ""
                if input_saved:
                    measured["gross_cloud_tokens_avoided_est"] = input_saved
                    source_name = str(measured.get("input_savings_source", ""))
                    measured["savings_breakdown"] = {source_name: input_saved} if source_name else {}
                else:
                    measured["gross_cloud_tokens_avoided_est"] = output_saved
                    measured["savings_breakdown"] = {"response_compaction": output_saved} if output_saved else {}
            # finalize_tool_accounting computes the actual item request cost
            # from its own arguments. A separate raw-outer protocol estimate
            # in metadata was discarded by token_efficiency_metadata.
            metadata = dict(item["metadata"])
            item_response = item["response"]
            services_module._record_tool_accounting(
                tool_name=item["tool_name"], arguments=item["arguments"], response=emitted_response,
                measured=measured, metadata=metadata,
                event_id=item.get("event_id", ""), duration_ms=wire_duration_ms,
                call_success=wire_success,
                include_request_id=item.get("include_request_id", False),
                record_agent_diagnostics=item.get("record_agent_diagnostics", False),
                attribution_request_id=item.get("attribution_request_id", ""),
                _wire_response_receipt=wire_response_receipt,
                result_id_value=item_response["result_id"] if isinstance(item_response, dict) and "result_id" in item_response else "",
            )
        if not pending_accounting:
            # Early instrumented rejection already owns an event ID. A wire
            # validation rejection before the wrapper gets one ID here. Never
            # count the same failed external call twice in endpoint statistics.
            event_id = adoption_items[0].event_id if adoption_items else services_module.uuid.uuid4().hex
            if not adoption_items and name in services_module._ADOPTION_TOOLS:
                services_module._record_adoption(name, arguments, candidate_value, wire_duration_ms,
                                                 event_id=event_id)
            services_module._record_tool_accounting(
                tool_name=name, arguments=arguments, response=emitted_response, measured={},
                metadata={}, _wire_response_receipt=wire_response_receipt,
                event_id=event_id, duration_ms=wire_duration_ms, call_success=wire_success,
            )
        if pending_context_reuse:
            _finish_wire_context_reuse(pending_context_reuse, candidate_value,
                                       services_module=services_module, same_value=_same_wire_value)
        return result

    try:
        selector = "detail" if name == "local_ai_status" else "action"
        validation_arguments = dict(arguments)
        reconnect = services_module._catalog_reconnect_error(name, validation_arguments)
        if reconnect is not None:
            return finalize(services_module._mcp_budget_payload(name, arguments, reconnect), account_unwrapped_error=True)
        validation = services_module.validate_operation_call(name, validation_arguments, features=services_module.FEATURES)
        if validation is not None:
            status_code, error = validation
            if "expected one of " in error and error.count(",") > 8:
                import difflib
                supplied_act = str(validation_arguments.get(selector, ""))
                available = [x.strip() for x in error.split("expected one of ", 1)[1].split(",")]
                matches = difflib.get_close_matches(supplied_act, available, n=3, cutoff=0.4)
                if matches:
                    error = f"invalid action {supplied_act!r} for {name}; did you mean: {', '.join(matches)}?"
                else:
                    error = f"invalid action {supplied_act!r} for {name}; choose from {len(available)} registered actions (e.g. {', '.join(available[:5])}, ...)"
            from .operation_contracts import operation_argument_hint
            hint = operation_argument_hint(name, validation_arguments.get(selector, ""), services_module.FEATURES) if status_code == 400 else {}
            if hint and "allowed_arguments" in hint:
                import difflib
                unknown_keys = [k for k in validation_arguments if k not in hint["allowed_arguments"] and k != selector]
                if unknown_keys and "suggestion" not in hint:
                    matches = difflib.get_close_matches(unknown_keys[0], hint["allowed_arguments"], n=1, cutoff=0.55)
                    if matches:
                        hint["suggestion"] = f"Did you mean '{matches[0]}'?" 
            payload = {
                "success": False, "status_code": status_code,
                "terminal": True, "retryable": False, "error": error,
                **({"unsupported": True} if status_code == 403 and "disabled" in error.casefold() else {}),
                **({"argument_help": hint} if hint else {}),
            }
            return finalize(services_module._mcp_budget_payload(name, arguments, payload), account_unwrapped_error=True)
        try:
            tool_obj = services_module.mcp._tool_manager.get_tool(name) if hasattr(services_module.mcp, "_tool_manager") else None
            if tool_obj is None and name in services_module._ALL_REGISTERED_TOOLS:
                tool_obj = services_module._ALL_REGISTERED_TOOLS[name]
            if tool_obj is not None:
                raw = await tool_obj.run(arguments, convert_result=False)
            else:
                raw = await services_module.mcp._tool_manager.call_tool(name, arguments, convert_result=False)
        except Exception as exc:
            # A tool may have committed before its response failed. Never replay
            # an opaque tool invocation or inspect exception text for retry hints.
            contract = services_module.operation_contract(name) or {}
            selector_field = contract.get("selector_field", "action")
            selected = arguments.get(selector_field)
            if selector_field not in arguments:
                selected = operation_parameters_schema(
                    name, services_module.FEATURES,
                ).get("properties", {}).get(selector_field, {}).get("default")
            action_contract = contract.get("actions", {}).get(selected, {})
            read_only = action_contract.get("side_effects") == "read_only"
            # FastMCP wraps handler errors in ToolError and retains their cause.
            # Follow a bounded explicit cause chain without reading private text.
            transient = False
            cause: BaseException | None = exc
            seen_causes: set[int] = set()
            for _ in range(8):
                if cause is None or id(cause) in seen_causes:
                    break
                seen_causes.add(id(cause))
                if isinstance(cause, (ConnectionError, TimeoutError)):
                    transient = True
                    break
                cause = cause.__cause__
            retryable = read_only and transient
            payload = {
                "success": False, "status_code": 500,
                "terminal": not retryable, "retryable": retryable,
                "error": "MCP tool invocation failed",
                "error_type": type(exc).__name__,
            }
            if not read_only:
                payload.update({
                    "outcome_unknown": True, "do_not_retry": True,
                    "next_action": "inspect_operation_state_before_retry",
                })
            return finalize(services_module._mcp_budget_payload(name, arguments, payload), account_unwrapped_error=True)
        selector = "detail" if name == "local_ai_status" else "action"
        action = arguments.get(selector)
        if not isinstance(action, str) or action not in services_module.operation_actions(name, services_module.FEATURES):
            available_actions = services_module.operation_actions(name, services_module.FEATURES)
            action = available_actions[0] if available_actions else ""
        output_error = services_module.validate_operation_output(name, action, raw)
        if output_error is not None:
            payload = operation_output_contract_failure(name, action, output_error)
            # Keep a safe correlation ID on failures; never echo malformed output.
            request_id = raw.get("request_id") if isinstance(raw, dict) else None
            if isinstance(request_id, str) and 0 < len(request_id) <= 160 and all(
                32 <= ord(char) < 127 for char in request_id
            ):
                payload["request_id"] = request_id
            return finalize(services_module._mcp_budget_payload(name, arguments, payload), account_unwrapped_error=True)
        if isinstance(raw, (dict, list)):
            return finalize(services_module._mcp_budget_payload(name, arguments, raw))
        if isinstance(raw, str):
            return finalize(services_module._mcp_budget_payload(name, arguments, {"text": raw}))
        return finalize(services_module._mcp_budget_payload(name, arguments, {
            "success": False, "status_code": 500, "terminal": True,
            "retryable": False, "error": "MCP tool returned unsupported result type",
        }), account_unwrapped_error=True)
    finally:
        for item in pending_adoption.close():
            _record_wire_adoption_item(services_module, item, None, abandoned=True)
        _CURRENT_WIRE_ADOPTION.reset(adoption_token)
        services_module._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.reset(instance_token)
        services_module._CURRENT_OPENCODE_SESSION_ID.reset(session_token)
        services_module._CURRENT_MCP_CALL_ARGUMENTS.reset(call_token)
        services_module._PENDING_MCP_ACCOUNTING.reset(pending_token)
        if context_reuse_token is not None:
            _PENDING_WIRE_CONTEXT_REUSE.reset(context_reuse_token)
