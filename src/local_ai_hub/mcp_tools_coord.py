from __future__ import annotations

import math
import sys
import time
from typing import Any, Literal, TypeAlias

from local_ai_hub.operation_contracts import TASK_FENCE_MUTATION_ACTIONS, operation_actions
from .task_memory_wire import restore_checkpoint_projection_fields

CoordAction: TypeAlias = Literal.__getitem__(operation_actions("local_ai_coord", None))


def _remember_opencode_task_fence(services_module: Any, session_id: str, task_id: str, fence: Any) -> bool:
    if not isinstance(fence, dict) or fence.get("work_id") != task_id:
        return False
    fences = services_module._OPENCODE_TASK_ATTEMPT_FENCES
    with services_module._OPENCODE_TASK_ATTEMPT_FENCES_LOCK:
        key = (session_id, task_id)
        if key not in fences and len(fences) >= 512:
            return False
        fences[key] = dict(fence)
    return True


def _opencode_task_fence(services_module: Any, session_id: str, task_id: str) -> dict[str, Any] | None:
    with services_module._OPENCODE_TASK_ATTEMPT_FENCES_LOCK:
        fence = services_module._OPENCODE_TASK_ATTEMPT_FENCES.get((session_id, task_id))
        return dict(fence) if isinstance(fence, dict) else None


def _has_live_opencode_task_fence(services_module: Any, session_id: str, task_id: str) -> bool:
    # Check and evict under one lock so a concurrent renewal cannot be discarded.
    key = (session_id, task_id)
    fences = services_module._OPENCODE_TASK_ATTEMPT_FENCES
    with services_module._OPENCODE_TASK_ATTEMPT_FENCES_LOCK:
        fence = fences.get(key)
        expiry = fence.get("expires_at") if isinstance(fence, dict) else None
        if type(expiry) in {int, float} and time.time() < expiry <= sys.float_info.max:
            return True
        fences.pop(key, None)
        return False


def _forget_opencode_task_fence(services_module: Any, session_id: str, task_id: str) -> None:
    with services_module._OPENCODE_TASK_ATTEMPT_FENCES_LOCK:
        services_module._OPENCODE_TASK_ATTEMPT_FENCES.pop((session_id, task_id), None)


def _refresh_opencode_task_fence(
    services_module: Any, session_id: str, task_id: str, previous: Any, renewed: Any,
) -> bool:
    identity = ("resource", "work_id", "attempt_id", "owner_id", "fencing_token", "scope_id")
    previous_expiry = previous.get("expires_at") if isinstance(previous, dict) else None
    renewed_expiry = renewed.get("expires_at") if isinstance(renewed, dict) else None
    if (not isinstance(previous, dict) or not isinstance(renewed, dict)
            or previous.get("work_id") != task_id
            or any(renewed.get(key) != previous.get(key) for key in identity)
            or type(previous_expiry) not in {int, float}
            or type(renewed_expiry) not in {int, float}
            or not math.isfinite(previous_expiry)
            or not math.isfinite(renewed_expiry)
            or renewed_expiry <= previous_expiry):
        return False
    fences = services_module._OPENCODE_TASK_ATTEMPT_FENCES
    with services_module._OPENCODE_TASK_ATTEMPT_FENCES_LOCK:
        key = (session_id, task_id)
        current = fences.get(key)
        if (not isinstance(current, dict)
                or any(current.get(field) != previous.get(field) for field in identity)
                or type(current.get("expires_at")) not in {int, float}
                or not math.isfinite(current["expires_at"])):
            return False
        if current["expires_at"] <= renewed_expiry:
            fences[key] = dict(renewed)
    return True


def _task_fence_arguments(
    services_module: Any, action: str, task_id: str, *, session_id: str,
    client_instance_id: str, attempt_fence: Any, expected_binding: Any,
) -> tuple[dict[str, Any], str | None]:
    """Keep explicit MCP credentials separate from the private OpenCode channel."""
    metadata_session = services_module._CURRENT_OPENCODE_SESSION_ID.get()
    metadata_instance = services_module._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.get()
    if metadata_session and session_id and session_id != metadata_session:
        return {}, "session_id conflicts with the OpenCode session metadata"
    if (metadata_session and client_instance_id
            and client_instance_id != metadata_instance):
        return {}, "client_instance_id conflicts with the OpenCode client metadata"
    selected_session = metadata_session or session_id
    if (selected_session and isinstance(expected_binding, dict)
            and expected_binding.get("session_id") != selected_session):
        return {}, "expected_binding.session_id conflicts with the supplied task session"
    arguments: dict[str, Any] = {}
    if selected_session:
        arguments["session_id"] = selected_session
    if action == "task_claim":
        selected_instance = metadata_instance if metadata_session else client_instance_id
        if selected_instance:
            arguments["client_instance_id"] = selected_instance
    elif action in TASK_FENCE_MUTATION_ACTIONS:
        if metadata_session:
            cached = _opencode_task_fence(services_module, metadata_session, task_id)
            if attempt_fence is not None and attempt_fence != cached:
                return {}, "attempt_fence conflicts with the retained OpenCode task fence"
            if cached is None:
                return {}, "OpenCode task fence is unavailable; claim the task first"
            arguments["attempt_fence"] = cached
        elif attempt_fence is not None:
            arguments["attempt_fence"] = attempt_fence
    return arguments, None


def local_ai_coord(
    action: CoordAction,
    root: str = ".",
    paths: list[str] | None = None,
    id: str = "",
    lease_id: str = "",
    owner: str = "",
    purpose: str = "agent edit",
    key: str = "",
    value: str | None = None,
    query: str = "",
    command: str = "",
    command_id: str = "",
    ttl_seconds: int | None = None,
    max_tokens: int = 0,
    task: str = "",
    task_id: str = "",
    question_id: str = "",
    question: str = "",
    answer: str = "",
    contract: dict[str, Any] | None = None,
    receipt: dict[str, Any] | None = None,
    checkpoint: dict[str, Any] | None = None,
    budget: dict[str, Any] | None = None,
    status: str = "",
    reason: str | None = None,
    generation: str = "",
    consent: bool = False,
    audit_reason: str = "",
    record: dict[str, Any] | None = None,
    record_id: str = "",
    contradicts_record_id: str | None = None,
    supersedes_record_id: str | None = None,
    criterion: str = "",
    board_id: str = "",
    section: str = "",
    scope: str = "",
    target_scope: str = "",
    target_scope_id: str | None = None,
    approver: str = "",
    fingerprint: dict[str, Any] | None = None,
    tool_outcome: dict[str, Any] | None = None,
    state_revision: str = "",
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    response_profile: str = "",
    reuse_key: str = "",
    include_diagnostics: bool = False,
    include_stale: bool = False,
    clone_id: str = "",
    worktree_id: str = "",
    branch: str = "",
    repository_id: str = "",
    session_id: str = "",
    client_instance_id: str = "",
    attempt_fence: dict[str, Any] | None = None,
    expected_binding: dict[str, Any] | None = None,
    expected_root: str | None = None,
    expected_criteria: list[str] | None = None,
    expected_binding_revision: str | None = None,
    expected_task_revision: float | None = None,
    repository_revision: str = "",
    phase: str = "",
    focus: list[str] | None = None,
    preload_profile: str = "",
    since_hash: str = "",
    expected_version: int | None = None,
    after_seq: int | None = None,
    after_ts: float | None = None,
    format: str | None = None,
    sync_action: str | None = None,
    stream_id: str | None = None,
    events: list[dict[str, Any]] | None = None,
    limit: int | None = None,
    offset: int | None = None,
    content: Any = None,
    author: str = "agent",
    remote_sections: dict[str, Any] | None = None,
    topic: str = "default",
    message: Any = None,
    publisher: str = "agent",
    goal: str = "",
    target_paths: list[str] | None = None,
    test_command: str = "",
    swarm_id: str = "",
    role: str = "Coder",
    swarm_action: str = "submit_patch",
    payload: dict[str, Any] | None = None,
    state: str = "",
    inventory_filters: dict[str, Any] | None = None,
    scope_offset: int | None = None,
    scope_end: int | None = None,
    registry_revision: str | None = None,
    source_branch: str = "",
    target_branch: str = "HEAD",
    worktree_path: str = "",
    delete_branch: bool = True,
    output_path: str = "training_dataset.jsonl",
    min_receipts: int = 1,
    laya_operation: dict[str, Any] | None = None,
    name: str = "",
    title: str = "",
    description: str = "",
    capacity: int = 1,
    timeout: float = 0.0,
    filter_payload: dict[str, Any] | None = None,
    include: list[str] | None = None,
    confidence: float | None = None,
    allow_adopt: bool = False,
    operator_waiver: dict[str, Any] | None = None,
    acceptance_criteria: list[str] | None = None,
    criteria: list[str] | None = None,
    kind: str = "",
    next_action: str = "",
    blockers: list[str] | None = None,
    evidence_ids: list[str] | None = None,
    summary: str = "",
    result: str = "",
    plan_id: str = "",
    expected_revision: str | None = None,
    idempotency_key: str = "",
    task_data: dict[str, Any] | None = None,
    lifecycle: str | None = None,
    default_target_ref: str | None = None,
    spec_refs: list[dict[str, Any]] | None = None,
    accountable_role: str | None = None,
    tasks: dict[str, Any] | None = None,
    task_offset: int = 0,
    plan_offset: int = 0,
    plan_revision: str | None = None,
    task_limit: int = 64,
    plan_task_id: str = "",
    steering_id: str = "",
    spec_rel_path: str = "",
    spec_content: str = "",
    expected_spec_revision: str = "",
    execution_patch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """MCP public tool entrypoint. Coordinate project-scoped task questions, memory, plans, and GPU reservations. Task-bound questions use the shared Git project and task ID; taskless questions stay session-local. Claim a session-bound task with its exact session_id and a stable client_instance_id, then forward its returned attempt_fence with each mutation and retain the renewed fence. The OpenCode metadata channel retains these credentials privately. For session-bound checkpoint, resume, completion, and cancellation, send the current session_id and attempt_fence plus a stable idempotency_key and expected_binding_revision from task_get.binding_revision; task_checkpoint also requires expected_revision from task_get.checkpoint_revision. The Hub derives the exact reviewed binding only after both revisions match. Explicit binding fields, when supplied, must agree. `gpu_reservation_status` takes only `action` (no root) and reports owner, generation, state and expiry; reports `reaped=true` after expiry cleanup. Unresolved state includes a non-secret `reason_code` and remains fail-closed. `gpu_reservation_release` requires `generation`, `consent=true` and a non-empty `audit_reason`; release is allowed after expiry or when the owner process is confirmed gone. `gpu_reservation_release_authorized` requires explicit consent and an audit reason, without a status or owner-liveness preflight. It releases a valid reservation and capacity leases for that exact generation, or records a durable operator-release marker when the reservation file is already missing, allowing the scheduler to clear only stale in-memory external admission. Other generations are preserved; release can interrupt GPU work using the released generation. Malformed metadata and symlinks remain fail-closed. Never unlink reservation files directly. ask persists a repository/session-scoped question; retrieve it later with the same question_id, root and session_id. answer records an operator response under the authorized repository root. Durable knowledge is published through the operator-reviewed Git workflow. Public actions remain limited to the contract enum; unscoped memory relation/reaping storage remains private. Claim overlapping edit paths before concurrent Hub work. Use scoped Agent OS memory_find/memory_record for reusable findings; workspace memo actions are operator-only and unavailable through this tool. Native peer agents are coordinated by the host rather than by this Hub tool."""
    from . import mcp_server as services_module
    reason_supplied = reason is not None
    if reason is None:
        reason = ""
    if not services_module.FEATURES.coord:
        return {"success": False, "unsupported": True, "error": "local_ai_coord is disabled in configuration"}
    if attempt_fence is not None and action not in TASK_FENCE_MUTATION_ACTIONS:
        return services_module.contract_error("attempt_fence is only valid for fenced task mutations", status_code=400)
    if expected_binding_revision is not None and (
        action not in {"task_checkpoint", "task_resume", "task_complete", "task_transition"}
        or action == "task_transition" and status != "cancelled"
    ):
        return services_module.contract_error("expected_binding_revision is supported only for checkpoint, resume, complete, and cancellation", status_code=400)
    if client_instance_id != "" and action != "task_claim":
        return services_module.contract_error("client_instance_id is only valid for action='task_claim'", status_code=400)
    if target_scope_id is not None and action != "memory_promote":
        return services_module.contract_error("target_scope_id is only valid for action='memory_promote'", status_code=400)
    if (action.startswith("task_") and session_id != ""
            and action not in TASK_FENCE_MUTATION_ACTIONS | {"task_claim", "task_repair_session"}):
        return services_module.contract_error(f"session_id is not valid for action='{action}'", status_code=400)
    if action in {"gpu_reservation_status", "gpu_reservation_release", "gpu_reservation_release_authorized", "gpu_capacity_lease_release", "gpu_scheduler_capacity_lease_release"}:
        supplied = {"action": action}
        if action == "gpu_reservation_release":
            supplied.update(generation=generation, consent=consent, audit_reason=audit_reason)
        elif action == "gpu_reservation_release_authorized":
            supplied.update(consent=consent, audit_reason=audit_reason)
        elif action in {"gpu_capacity_lease_release", "gpu_scheduler_capacity_lease_release"}:
            supplied.update(lease_id=lease_id, owner=owner, generation=generation, consent=consent,
                            audit_reason=audit_reason)
        contract_error_value = services_module.validate_operation_arguments("local_ai_coord", action, supplied)
        if contract_error_value:
            return services_module.contract_error(contract_error_value, status_code=400)
        operation = {
            "action": {
                "gpu_reservation_status": "status",
                "gpu_reservation_release": "release",
                "gpu_reservation_release_authorized": "release_authorized",
                "gpu_capacity_lease_release": "release_laya_capacity_lease",
                "gpu_scheduler_capacity_lease_release": "release_scheduler_capacity_lease",
            }[action],
            "generation": generation,
            "consent": consent,
            "audit_reason": audit_reason,
        }
        if action in {"gpu_capacity_lease_release", "gpu_scheduler_capacity_lease_release"}:
            operation.update(lease_id=lease_id, owner=owner)
        try:
            return services_module.CLIENT.post("/api/gpu-reservation", operation, timeout=services_module._timeout("quick"))
        except Exception:
            # A lost response may follow a committed release; never replay it here.
            return {"success": False, "outcome_unknown": True,
                    "error": "GPU reservation operation response unavailable; inspect status before retrying"}
    if action in {"plan_catalog", "operations_inventory"}:
        options = services_module._CURRENT_RESPONSE_OPTIONS.get() or {}
        raw_call = services_module._CURRENT_MCP_CALL_ARGUMENTS.get()
        supplied = (raw_call[1] if raw_call is not None and raw_call[0] == "local_ai_coord"
                    else options.get("arguments") if options.get("tool") == "local_ai_coord" else None)
        if not isinstance(supplied, dict):
            supplied = {"action": action}
            if offset is not None:
                supplied["offset"] = offset
            if action in {"plan_catalog", "operations_inventory"} and state_revision:
                supplied["state_revision"] = state_revision
            if action == "plan_catalog" and plan_offset:
                supplied["plan_offset"] = plan_offset
            if action == "plan_catalog" and plan_revision is not None:
                supplied["plan_revision"] = plan_revision
            if action == "plan_catalog" and limit is not None:
                supplied["limit"] = limit
            if action == "operations_inventory":
                supplied["kind"] = kind
                for field, value in (("scope_offset", scope_offset), ("scope_end", scope_end),
                                     ("registry_revision", registry_revision)):
                    if value is not None:
                        supplied[field] = value
                if inventory_filters is not None:
                    supplied["inventory_filters"] = inventory_filters
                if limit is not None:
                    supplied["limit"] = limit
            if root != ".":
                supplied["root"] = root
        else:
            supplied = dict(supplied)
            supplied.pop("changed_paths", None)
        error = services_module.validate_operation_arguments("local_ai_coord", action, supplied)
        if error:
            return services_module.contract_error(error, status_code=400)
        arguments = {key: value for key, value in supplied.items()
                     if key in {"offset", "state_revision", "plan_offset", "plan_revision", "kind", "limit", "inventory_filters",
                                "scope_offset", "scope_end", "registry_revision"}}
        return services_module.CLIENT.coord(action=action, **arguments)
    if isinstance(action, str) and action.startswith("plan_"):
        # Preserve omission versus explicit null; do not inject other actions' defaults.
        options = services_module._CURRENT_RESPONSE_OPTIONS.get() or {}
        raw_call = services_module._CURRENT_MCP_CALL_ARGUMENTS.get()
        supplied = (
            raw_call[1] if raw_call is not None and raw_call[0] == "local_ai_coord"
            else options.get("arguments") if options.get("tool") == "local_ai_coord" else None
        )
        if not isinstance(supplied, dict):
            current = locals().copy()
            if not reason_supplied:
                current.pop("reason", None)
            signature = services_module.inspect.signature(services_module.local_ai_coord)
            supplied = {name: value for name, value in current.items()
                        if name in signature.parameters and value != signature.parameters[name].default}
        else:
            supplied = dict(supplied)
        # Host-injected path hints are shared transport metadata, not part of
        # the file-backed plan operation contract.
        supplied.pop("changed_paths", None)
        error = services_module.validate_operation_arguments("local_ai_coord", action, supplied)
        if error:
            return services_module.contract_error(error, status_code=400)
        metadata = services_module.operation_contract("local_ai_coord")["actions"][action]
        arguments = {name: value for name, value in supplied.items() if name in metadata["allowed"]}
        if action == "plan_update":
            requested_budget, _, _, budget_enabled = services_module._response_budget("coord", options)
            if budget_enabled and 0 < requested_budget:
                acknowledgement = {
                    "success": True, "mutation_applied": False, "no_op": False,
                    "plan_id": plan_id, "file_revision": "f" * 64,
                }
                wire = services_module._mcp_wire_view(acknowledgement, structured=True)
                wire["content"] = [{"type": "text", "text": services_module.json_dumps(acknowledgement)}]
                if services_module.json_tokens(wire) > requested_budget:
                    return {
                        "success": False, "error": "Plan update acknowledgement exceeds the response budget.",
                        "terminal": True, "retryable": False, "operation_not_started": True,
                        "mutation_applied": False,
                    }
        if action == "plan_task_edit":
            requested_budget, _, _, budget_enabled = services_module._response_budget("coord", options)
            if budget_enabled and 0 < requested_budget:
                # The persisted file revision is a SHA-256. Check the same
                # compact acknowledgement emitted by the MCP wire layer before
                # dispatch, using the actual IDs and the longer boolean value.
                acknowledgement = {
                    "success": True, "partial": True, "mutation_applied": False,
                    "plan_id": plan_id, "task_id": task_id, "file_revision": "f" * 64,
                    "response_budget": {"requested_tokens": requested_budget,
                                        "returned_tokens": requested_budget, "truncated": True},
                }
                wire = services_module._mcp_wire_view(acknowledgement, structured=True)
                wire["content"] = [{"type": "text", "text": "Plan edit result; see structuredContent."}]
                if services_module.json_tokens(wire) > requested_budget:
                    return {
                        "success": False, "error": "Plan edit acknowledgement exceeds the response budget.",
                        "terminal": True, "retryable": False, "operation_not_started": True,
                        "mutation_applied": False,
                    }
        if action == "plan_board_view":
            from .registered_project_snapshot import MAX_REGISTRY_OFFSET

            requested, _, _, enabled = services_module._response_budget("coord", options)
            size, start = arguments.get("limit", 50), arguments.get("offset", 0)
            if (enabled and type(size) is int and 1 <= size <= 100
                    and type(start) is int and 0 <= start <= MAX_REGISTRY_OFFSET + 1 - size):
                # Page before grouping. Rich cards cost about 700 tokens in the dual MCP envelope.
                arguments["limit"] = min(size, max(1, requested // 700))
        result = services_module.CLIENT.coord(action=action, **arguments)
        if action == "plan_list" and isinstance(result, dict) and result.get("success") is True:
            # The wire layer paginates the intact list against the final MCP
            # envelope, preserving a cursor for the exact returned prefix.
            return result
        if action in {"plan_create", "plan_update", "plan_task_edit", "plan_task_delete", "plan_archive"} and isinstance(result, dict) and result.get("success") is True:
            no_op = result.get("no_op")
            if isinstance(no_op, bool):
                result = {**result, "mutation_applied": not no_op}
        if (action == "plan_update" and isinstance(result, dict) and result.get("success") is True
                and isinstance(result.get("mutation_applied"), bool)
                and result.get("plan_id") == plan_id and isinstance(result.get("file_revision"), str)
                and result["file_revision"]):
            # A write acknowledgement must survive response budgeting. The
            # full plan can be read separately after the committed revision.
            return {key: result[key] for key in (
                "success", "mutation_applied", "plan_id", "file_revision", "no_op"
            ) if key in result}
        if action == "plan_board_view" and isinstance(result, dict) and result.get("success") is True:
            raw_columns = result.get("columns", {})
            compact_columns = {}
            for col_name, items in raw_columns.items():
                if not isinstance(items, list):
                    compact_columns[col_name] = items
                    continue
                compact_items = []
                for it in items:
                    if isinstance(it, dict):
                        card = {
                            "id": it.get("id") or it.get("task_id"),
                            "task_id": it.get("task_id") or it.get("id"),
                            "plan_id": it.get("plan_id"),
                            "plan_file_revision": it.get("plan_file_revision"),
                            "title": (it.get("title") or it.get("name") or "")[:120],
                            "work_status": it.get("work_status", it.get("status")),
                            "status": it.get("work_status", it.get("status")),
                            "priority": it.get("priority", "medium"),
                        }
                        for key in ("plan_title", "kind", "accountable_role", "work_phase"):
                            if it.get(key):
                                value = it[key]
                                card[key] = (
                                    value[:120]
                                    if key == "plan_title" and isinstance(value, str)
                                    else value
                                )
                        for key in ("next_action", "blocker"):
                            value = it.get(key)
                            if isinstance(value, str) and value:
                                card[key] = value[:240]
                        if it.get("assignee"):
                            card["assignee"] = it["assignee"]
                        if it.get("blocked_by"):
                            card["blocked_by"] = it["blocked_by"]
                        compact_items.append(card)
                    else:
                        compact_items.append(it)
                compact_columns[col_name] = compact_items
            done_cards = compact_columns.get("done")
            # The workspace cursor already advanced past every card in this page.
            if "returned_count" not in result and isinstance(done_cards, list) and len(done_cards) > 8:
                compact_columns["done"] = done_cards[:8]
                result.update(
                    partial=True,
                    truncated=True,
                    complete=False,
                    omitted_fields=["columns.done"],
                    next_action="Use an exact task ID query to inspect omitted completed cards.",
                )
            result["columns"] = compact_columns

        plan_extra = [
            "plan", "plans", "file_revision", "plan_id", "rel_path", "git_branch", "git_head",
            "board", "columns", "items", "tasks",
            "project_root", "counts", "total_items", "plan_filter", "plan_task_id",
            "offset", "limit", "returned_count", "has_more", "next_offset",
            "partial", "complete",
        ]
        plan_get_fits = False
        if action == "plan_get" and isinstance(result, dict) and result.get("success") is True:
            requested, _, _, budget_enabled = services_module._response_budget(action, options)
            plan_get_fits = (
                budget_enabled
                and type(arguments.get("max_response_tokens")) is int
                and services_module.json_tokens(services_module._mcp_wire_view(result, structured=True)) <= requested
            )
        projected = (
            result if plan_get_fits else services_module._compact(
                result,
                "coord" if action.startswith("plan_") or action == "plan_bind_task" else "status",
                plan_extra if action.startswith("plan_") else None,
            )
        )
        if (
            action == "plan_board_view"
            and isinstance(result, dict)
            and result.get("success") is True
            and isinstance(projected, dict)
        ):
            for key in (
                "columns", "counts", "total_items", "project_root", "offset", "limit",
                "returned_count", "has_more", "next_offset", "partial", "complete",
            ):
                if key in result:
                    projected[key] = services_module.copy.deepcopy(result[key])
        if action == "plan_get" and isinstance(result, dict) and result.get("success") is True:
            if (not isinstance(projected, dict) or projected.get("success") is not True or
                projected.get("plan") != result.get("plan") or
                projected.get("file_revision") != result.get("file_revision") or
                not isinstance(result.get("plan"), dict) or
                not isinstance(result.get("file_revision"), str)):
                plan = result.get("plan")
                revision = result.get("file_revision")
                rel_path = result.get("rel_path")
                resolved_plan_id = result.get("plan_id") or (plan.get("id") if isinstance(plan, dict) else "") or plan_id
                if (
                    isinstance(plan, dict)
                    and isinstance(revision, str) and revision
                    and isinstance(rel_path, str) and rel_path
                ):
                    tasks = plan.get("tasks") if isinstance(plan.get("tasks"), dict) else {}
                    status_counts: dict[str, int] = {}
                    active_task_ids: list[str] = []
                    for task_key, task_value in tasks.items():
                        if not isinstance(task_key, str) or not isinstance(task_value, dict):
                            continue
                        status = task_value.get("work_status")
                        if isinstance(status, str) and status:
                            status_counts[status] = status_counts.get(status, 0) + 1
                            if status in {"in_progress", "blocked"} and len(active_task_ids) < 12:
                                active_task_ids.append(task_key)
                    summary = {
                        "id": resolved_plan_id,
                        "title": plan.get("title")[:512] if isinstance(plan.get("title"), str) else None,
                        "lifecycle": plan.get("lifecycle") if isinstance(plan.get("lifecycle"), str) else None,
                        "default_target_ref": (
                            plan.get("default_target_ref")[:256]
                            if isinstance(plan.get("default_target_ref"), str) else None
                        ),
                        "task_count": len(tasks),
                        "task_status_counts": status_counts,
                        "active_task_ids": active_task_ids,
                    }
                    partial_plan = {
                        "success": True,
                        "plan_id": resolved_plan_id,
                        "file_revision": revision,
                        "rel_path": rel_path,
                        "plan_summary": summary,
                        "partial": True,
                        "complete": False,
                        "truncated": True,
                        "next_action": "Use plan_board_view with an exact task ID or fetch a bounded plan source slice.",
                    }
                    partial_projected = services_module._compact(
                        partial_plan,
                        "coord",
                        ["plan_id", "file_revision", "rel_path", "plan_summary", "partial", "complete", "truncated", "next_action"],
                    )
                    requested, _, _, budget_enabled = services_module._response_budget(action, options)
                    if (
                        not budget_enabled
                        or services_module.json_tokens(
                            services_module._mcp_wire_view(partial_projected, structured=True)
                        ) <= requested
                    ):
                        return partial_projected
                incomplete = {
                    "success": False,
                    "error": "Plan response incomplete.",
                    "terminal": True,
                    "retryable": False,
                    "truncated": True,
                    "next_action": "Read plan source slices.",
                }
                if (
                    isinstance(revision, str) and revision and isinstance(rel_path, str) and rel_path):
                    incomplete.update(plan_id=resolved_plan_id, file_revision=revision, rel_path=rel_path)
                return services_module._compact(
                    incomplete, "coord", ["plan_id", "file_revision", "rel_path", "truncated", "next_action"]
                )
            for key in ("truncated", "omitted_fields", "next_action"):
                if key in result:
                    projected[key] = services_module.copy.deepcopy(result[key])
        else:
            for key in ("truncated", "omitted_fields", "next_action"):
                if key in result:
                    projected[key] = services_module.copy.deepcopy(result[key])
        if action in {"plan_list", "plan_board_view"} and isinstance(result, dict) and result.get("success") is True:
            if action == "plan_list":
                has_plans = "plans" in result
                required_fields = ("plans",) if has_plans else ()
                complete_source = isinstance(result.get("plans"), list) if has_plans else True
            else:
                required_fields = (
                    "project_root", "counts", "total_items", "offset", "limit",
                    "returned_count", "has_more", "next_offset", "partial", "complete",
                )
                complete_source = (
                    isinstance(result.get("project_root"), str) and bool(result.get("project_root"))
                    and isinstance(result.get("columns"), dict)
                    and isinstance(projected.get("columns"), dict)
                    and isinstance(result.get("counts"), dict)
                    and isinstance(result.get("total_items"), int)
                    and not isinstance(result.get("total_items"), bool)
                    and result["total_items"] >= 0
                )
            if not isinstance(projected, dict) or (
                projected.get("success") is True
                and (
                    not complete_source
                    or any(projected.get(key) != result.get(key) for key in required_fields)
                )
            ):
                incomplete_plan = {
                    "success": False,
                    "error": "Plan response incomplete.",
                    "terminal": True,
                    "retryable": False,
                    "truncated": True,
                    "next_action": "Fetch a smaller page or source slice.",
                }
                if plan_id:
                    incomplete_plan["plan_id"] = plan_id
                if isinstance(result.get("project_root"), str) and result["project_root"]:
                    incomplete_plan["project_root"] = result["project_root"]
                return services_module._compact(
                    incomplete_plan, "coord", ["plan_id", "project_root", "truncated", "next_action"]
                )
        if action == "plan_task_edit" and isinstance(result, dict) and result.get("success") is True:
            identity_fields = ("mutation_applied", "plan_id", "task_id", "file_revision")
            mutation_applied = result.get("mutation_applied")
            valid_identity = (
                isinstance(mutation_applied, bool)
                and result.get("plan_id") == plan_id
                and result.get("task_id") == task_id
                and isinstance(result.get("file_revision"), str)
                and bool(result.get("file_revision"))
            )
            if isinstance(projected, dict) and projected.get("success") is False:
                failed_projection = dict(projected)
                failed_projection["projection_incomplete"] = True
                for key in identity_fields:
                    if key in result:
                        failed_projection[key] = result[key]
                if not isinstance(mutation_applied, bool):
                    failed_projection["outcome_unknown"] = True
                if isinstance(result.get("rel_path"), str) and result["rel_path"]:
                    failed_projection["rel_path"] = result["rel_path"]
                return failed_projection
            if (
                not valid_identity
                or not isinstance(projected, dict)
                or projected.get("success") is not True
                or any(projected.get(key) != result.get(key) for key in identity_fields)
            ):
                incomplete = {
                    "success": False,
                    "error": "Plan edit response incomplete; inspect persisted plan revision before continuing.",
                    "terminal": True,
                    "retryable": False,
                    "projection_incomplete": True,
                }
                for key in identity_fields:
                    if key in result:
                        incomplete[key] = result[key]
                if not isinstance(mutation_applied, bool):
                    incomplete["outcome_unknown"] = True
                if isinstance(result.get("rel_path"), str) and result["rel_path"]:
                    incomplete["rel_path"] = result["rel_path"]
                return incomplete
        return projected
    if after_seq is not None and (isinstance(after_seq, bool) or not isinstance(after_seq, int) or not 0 <= after_seq <= services_module.MAX_EVENT_SEQUENCE):
        return services_module.contract_error(f"after_seq must be an integer between 0 and {services_module.MAX_EVENT_SEQUENCE}")
    if not isinstance(action, str) or action not in services_module.operation_actions("local_ai_coord", None):
        return services_module._invalid_action(
            "local_ai_coord", action, services_module.operation_actions("local_ai_coord", None),
            "Use a canonical advertised coordination action.",
        )
    if action in {"negative_knowledge_preview", "negative_knowledge_record", "negative_knowledge_find", "incident_decision"}:
        try:
            if not isinstance(root, str) or not root.strip() or root != root.strip() or not services_module.is_rooted_path(root):
                raise services_module.RepositoryScopeError(
                    "incident operations require an explicit absolute repository root",
                    "incident_root_required",
                )
            root = str(services_module.canonical_repository_root(root))
            if isinstance(record, dict):
                services_module.reject_retired_tenancy_fields(record)
                if "root" in record:
                    raise services_module.RepositoryScopeError("record cannot override root", "invalid_incident_root")
        except services_module.RepositoryScopeError as exc:
            return services_module.contract_error(str(exc), status_code=exc.status_code)
    if action == "task_sync":
        rejection = services_module._subminimum_budget_rejection({"max_response_tokens": max_response_tokens})
        if rejection is not None:
            return rejection
    if action == "task_sync":
        if status or key or task_id or ttl_seconds is not None or max_tokens != 0 or record is not None:
            return services_module.contract_error("task_sync accepts only sync_action, stream_id, after_seq, limit, and events")
        sync_inputs = {
            name: value for name, value in {
                "sync_action": sync_action,
                "stream_id": stream_id,
                "after_seq": after_seq,
                "limit": limit,
                "events": events,
            }.items() if value is not None
        }
        sync_error = services_module.validate_operation_arguments("local_ai_coord", action, sync_inputs)
        if sync_error is not None:
            return services_module.contract_error(sync_error, status_code=400)
        sync_act = "export" if sync_action is None else sync_action
        if sync_act == "export":
            sync_stream = "" if stream_id is None else stream_id
            sync_after_seq = 0 if after_seq is None else after_seq
            sync_limit = 1000 if limit is None else limit
            return services_module._compact(services_module.CLIENT.post("/api/agent-state/events/delta", {
                "action": "export", "root": root, "stream_id": sync_stream,
                "after_seq": sync_after_seq, "limit": sync_limit,
            }, timeout=services_module._timeout("quick")), "status")
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/events/delta", {
            "action": "import", "root": root, "events": events,
        }, timeout=services_module._timeout("quick")), "status")
    sync_only_inputs = {
        name: value for name, value in {
            "sync_action": sync_action,
            "stream_id": stream_id,
            "events": events,
        }.items() if value is not None
    }
    if sync_only_inputs:
        sync_error = services_module.validate_operation_arguments("local_ai_coord", action, sync_only_inputs)
        if sync_error is not None:
            return services_module.contract_error(sync_error, status_code=400)
    board_actions = {
        "blackboard_update", "blackboard_get", "blackboard_merge", "blackboard_delete",
    }
    pubsub_actions = {"pubsub_publish", "pubsub_poll"}
    board_arguments: dict[str, services_module.Any] | None = None
    if action in board_actions | pubsub_actions:
        ignored_values = {
            "paths": paths, "lease_id": lease_id, "key": key, "value": value,
            "query": query, "command": command, "ttl_seconds": ttl_seconds,
            "max_tokens": max_tokens, "task": task, "question_id": question_id,
            "question": question, "answer": answer, "contract": contract,
            "receipt": receipt, "checkpoint": checkpoint, "status": status,
            "reason": reason, "record": record, "record_id": record_id,
            "criterion": criterion, "scope": scope,
            "target_scope": target_scope, "approver": approver,
            "fingerprint": fingerprint, "tool_outcome": tool_outcome,
            "include_diagnostics": include_diagnostics, "include_stale": include_stale,
            "clone_id": clone_id, "worktree_id": worktree_id, "branch": branch,
            "repository_id": repository_id, "session_id": session_id,
            "repository_revision": repository_revision,
            "phase": phase, "focus": focus, "preload_profile": preload_profile,
            "since_hash": since_hash, "sync_action": sync_action,
            "stream_id": stream_id, "events": events, "format": format,
        }
        unexpected_values = {
            name: supplied for name, supplied in ignored_values.items()
            if supplied is not None and supplied is not False and supplied != "" and supplied != 0
            and not (name == "format" and supplied == "markdown")
        }
        if unexpected_values:
            return services_module.contract_error(
                f"action='{action}' accepts only canonical fields; unexpected field {sorted(unexpected_values)[0]!r}",
                status_code=400,
            )
        canonical_inputs: dict[str, services_module.Any] = {"root": root}
        if action in board_actions:
            if not isinstance(task_id, str) or not isinstance(board_id, str) or not isinstance(section, str):
                return services_module.contract_error("task_id, board_id, and section must be strings", status_code=400)
            if task_id:
                canonical_inputs["task_id"] = task_id
            if board_id:
                canonical_inputs["board_id"] = board_id
            if action in {"blackboard_update", "blackboard_get", "blackboard_delete"} and section:
                canonical_inputs["section"] = section
            if action == "blackboard_update":
                canonical_inputs.update(content=content, author=author)
                if expected_version is not None:
                    canonical_inputs["expected_version"] = expected_version
            elif action == "blackboard_merge" and remote_sections is not None:
                canonical_inputs["remote_sections"] = remote_sections
            if action != "blackboard_update" and (
                content is not None or author != "agent" or expected_version is not None
            ):
                return services_module.contract_error("content, author, and expected_version are only valid for action='blackboard_update'", status_code=400)
            if action != "blackboard_merge" and remote_sections is not None:
                return services_module.contract_error("remote_sections is only valid for action='blackboard_merge'", status_code=400)
            if action == "blackboard_merge" and section:
                return services_module.contract_error(f"section is not valid for action='{action}'", status_code=400)
            board_arguments = canonical_inputs
        else:
            if task_id or board_id or section or content is not None or author != "agent" or remote_sections is not None or expected_version is not None:
                return services_module.contract_error(f"task and blackboard fields are not valid for action='{action}'", status_code=400)
            canonical_inputs.update(topic=topic)
            if action == "pubsub_publish":
                canonical_inputs.update(message=message, publisher=publisher)
                if after_seq is not None or limit is not None or after_ts is not None:
                    return services_module.contract_error("after_seq, limit, and after_ts are only valid for action='pubsub_poll'", status_code=400)
            else:
                if message is not None or publisher != "agent":
                    return services_module.contract_error("message and publisher are only valid for action='pubsub_publish'", status_code=400)
                if after_seq is not None:
                    canonical_inputs["after_seq"] = after_seq
                if limit is not None:
                    canonical_inputs["limit"] = limit
                if after_ts is not None:
                    canonical_inputs["after_ts"] = after_ts
        validation_error = services_module.validate_operation_arguments(
            "local_ai_coord", action, canonical_inputs,
        )
        if validation_error is not None:
            return services_module.contract_error(validation_error, status_code=400)
    unexpected_coord_values: dict[str, dict[str, services_module.Any]] = {
        "ask": {"record_id": record_id, "key": key, "query": query, "value": value, "answer": answer},
        "answer": {"record_id": record_id, "key": key, "query": query, "value": value, "question": question},
        "task_cleanup_worktree": {"key": key},
        "context_compile": {
            "query": query, "value": value, "key": key, "record_id": record_id,
            "status": status, "fingerprint": fingerprint, "ttl_seconds": ttl_seconds,
        },
        "verify_receipt": {
            "checkpoint": checkpoint, "task_id": task_id, "criterion": criterion,
            "key": key, "value": value, "query": query, "status": status, "record": record,
        },
        "verify_completion": {"query": query, "value": value, "key": key},
        "verify_export": {"query": query, "value": value, "key": key, "section": section, "status": status},
        "swarm_dispatch": {
            "task": task, "value": value, "query": query, "paths": paths,
            "command": command, "approver": approver, "target_scope": target_scope,
            "key": key, "task_id": task_id,
        },
        "swarm_step": {
            "task": task, "task_id": task_id, "key": key, "target_scope": target_scope,
            "query": query, "record": record, "value": value, "paths": paths,
            "command": command, "approver": approver,
        },
        "swarm_status": {"task_id": task_id, "key": key, "task": task},
        "swarm_list": {"status": status},
        "swarm_cancel": {
            "task": task, "task_id": task_id, "key": key, "target_scope": target_scope,
            "query": query, "record": record, "value": value,
        },
        "worktree_lease": {"task": task, "task_id": task_id, "key": key, "value": value, "lease_id": lease_id, "worktree_path": worktree_path},
        "worktree_release": {
            "task": task, "task_id": task_id, "key": key, "value": value,
            "lease_id": lease_id, "target_scope": target_scope, "status": status,
        },
        "simulate_merge": {
            "task": task, "task_id": task_id, "key": key, "value": value,
            "branch": branch, "target_scope": target_scope, "query": query,
        },
        "curate_dataset": {
            "task": task, "task_id": task_id, "key": key, "value": value,
            "query": query, "status": status, "target_scope": target_scope,
        },
        "negative_knowledge_preview": {
            "key": key, "value": value, "query": query, "reason": reason,
            "status": status, "record_id": record_id, "tool_outcome": tool_outcome,
            "fingerprint": fingerprint, "state_revision": state_revision,
            "repository_revision": repository_revision,
        },
        "negative_knowledge_record": {
            "key": key, "value": value, "query": query, "reason": reason,
            "status": status, "record_id": record_id, "tool_outcome": tool_outcome,
            "fingerprint": fingerprint, "state_revision": state_revision,
            "repository_revision": repository_revision, "paths": paths,
        },
        "negative_knowledge_find": {
            "key": key, "value": value, "reason": reason, "status": status,
            "record_id": record_id, "tool_outcome": tool_outcome, "fingerprint": fingerprint,
            "record": record, "state_revision": state_revision,
            "repository_revision": repository_revision,
        },
        "incident_decision": {
            "value": value, "query": query, "reason": reason, "status": status,
            "record_id": record_id, "tool_outcome": tool_outcome, "record": record,
            "repository_revision": repository_revision, "key": key,
        },
    }
    if action in unexpected_coord_values and any(
        (value != "" if isinstance(value, str) else value != 0 if type(value) is int else value is not None)
        for value in unexpected_coord_values[action].values()
    ):
        return services_module.contract_error(f"action='{action}' accepts only canonical fields", status_code=400)
    if action in {"negative_knowledge_preview", "negative_knowledge_record", "incident_decision"} and limit is not None:
        return services_module.contract_error(f"limit is not valid for action='{action}'", status_code=400)
    if receipt is not None and action != "verify_receipt":
        return services_module.contract_error("receipt is only valid for action='verify_receipt'", status_code=400)
    if since_hash != "" and action != "context_compile":
        return services_module.contract_error("since_hash is only valid for action='context_compile'", status_code=400)
    if format is not None and action not in {"verify_export", "curate_dataset"}:
        return services_module.contract_error("format is only valid for action='verify_export' or 'curate_dataset'", status_code=400)
    if action == "curate_dataset" and type(min_receipts) is not int:
        return services_module.contract_error("min_receipts must be an integer for action='curate_dataset'", status_code=400)
    if action in {"curate_dataset", "laya_decision"} and laya_operation is not None and type(laya_operation) is not dict:
        return services_module.contract_error("laya_operation must be an object", status_code=400)
    if action == "laya_decision" and type(laya_operation) is not dict:
        return services_module.contract_error("laya_operation is required for action='laya_decision'", status_code=400)
    if action == "curate_dataset" and isinstance(laya_operation, dict) and laya_operation.get("action") == "annotate_language":
        return services_module.contract_error("Laya language annotation requires the local operator HTTP route", status_code=403)
    coord_canonical_inputs: dict[str, dict[str, services_module.Any]] = {
        "task_checkpoint": {
            "root": root, "task_id": task_id, "checkpoint": checkpoint,
            **({"expected_revision": expected_revision} if expected_revision is not None else {}),
        },
        "ask": {
            "root": root, **({"session_id": session_id} if session_id else {}),
            "question_id": question_id, "question": question, "task_id": task_id,
        },
        "answer": {"root": root, "question_id": question_id, "answer": answer, "task_id": task_id},
        "task_cleanup_worktree": {"root": root, "task_id": task_id},
        "task_zombie_reap": {"root": root, "task_id": task_id},
        "context_compile": {
            "root": root, "task_id": task_id, "since_hash": since_hash,
            "max_tokens": max_tokens or 4000, "include_diagnostics": include_diagnostics,
            "clone_id": clone_id, "worktree_id": worktree_id, "branch": branch,
            "repository_id": repository_id, "session_id": session_id,
            "repository_revision": repository_revision, "phase": phase,
            "focus": focus or [], "preload_profile": preload_profile,
        },
        "verify_receipt": {"root": root, "receipt": receipt},
        "verify_completion": {"root": root, "task_id": task_id, "repository_revision": repository_revision},
        "verify_export": {"root": root, "task_id": task_id, "format": "markdown" if format is None else format},
        "swarm_dispatch": {
            "root": root, "goal": goal,
            "target_paths": [] if target_paths is None else target_paths,
            "test_command": test_command, "author": author,
        },
        "swarm_step": {
            "root": root, "swarm_id": swarm_id, "role": role,
            "swarm_action": swarm_action, "payload": {} if payload is None else payload,
        },
        "swarm_status": {"root": root, "swarm_id": swarm_id},
        "swarm_list": {"root": root, "state": state},
        "swarm_cancel": {"root": root, "swarm_id": swarm_id, "reason": reason},
        "worktree_lease": {"root": root, "branch": branch},
        "worktree_release": {
            "root": root, "worktree_path": worktree_path,
            "worktree_id": worktree_id, "delete_branch": delete_branch, "branch": branch,
        },
        "simulate_merge": {"root": root, "source_branch": source_branch, "target_branch": target_branch},
        "curate_dataset": {
            "root": root,
            "output_path": output_path,
            "min_receipts": min_receipts,
            "format": "jsonl" if format is None else format,
            "laya_operation": laya_operation,
        },
        "laya_decision": {"root": root, "laya_operation": laya_operation},
        "negative_knowledge_preview": {"root": root, "record": record},
        "negative_knowledge_record": {"root": root, "record": record},
        "negative_knowledge_find": {
            "root": root, "query": query,
            "limit": 100 if limit is None else limit,
        },
        "incident_decision": {
            "root": root, "fingerprint": fingerprint,
            "state_revision": state_revision,
        },
        "wait_for_event": {k: v for k, v in {"root": root, "topic": topic, "timeout": timeout, "filter_payload": filter_payload}.items() if v is not None and v != ""},
        "semaphore_acquire": {k: v for k, v in {"root": root, "name": name, "capacity": capacity, "timeout": timeout, "ttl_seconds": ttl_seconds, "purpose": purpose, "owner": owner}.items() if v is not None and v != ""},
        "semaphore_release": {k: v for k, v in {"root": root, "name": name, "lease_id": lease_id, "owner": owner}.items() if v is not None and v != ""},
        "semaphore_status": {k: v for k, v in {"root": root, "name": name}.items() if v is not None and v != ""},
        "session_briefing": {k: v for k, v in {"root": root, "session_id": session_id, "include": include}.items() if v is not None and v != ""},
    }
    if action in coord_canonical_inputs:
        canonical_inputs = coord_canonical_inputs[action]
        if action == "context_compile" and paths is not None:
            canonical_inputs["paths"] = paths
        validation_error = services_module.validate_operation_arguments(
            "local_ai_coord", action, canonical_inputs,
        )
        if validation_error is not None:
            return services_module.contract_error(validation_error, status_code=400)
    if action == "task_checkpoint":
        required_checkpoint_fields = {
            "phase": str,
            "next_action": str,
            "affected_paths": list,
            "evidence_ids": list,
            "blockers": list,
            "state_data": dict,
        }
        if type(checkpoint) is not dict:
            return services_module.contract_error(
                "checkpoint must be a canonical object for action='task_checkpoint'",
                status_code=400,
            )
        if set(checkpoint) - set(required_checkpoint_fields):
            return services_module.contract_error(
                "checkpoint accepts only phase, next_action, affected_paths, evidence_ids, "
                "blockers and state_data. Omit response-only fields such as state_data_omitted.",
                status_code=400,
            )
        missing = sorted(set(required_checkpoint_fields) - set(checkpoint))
        if missing:
            return services_module.contract_error(
                f"checkpoint is missing required field '{missing[0]}' for action='task_checkpoint'",
                status_code=400,
            )
        for field, expected_type in required_checkpoint_fields.items():
            if type(checkpoint[field]) is not expected_type:
                return services_module.contract_error(
                    f"checkpoint.{field} must be {expected_type.__name__} for action='task_checkpoint'",
                    status_code=400,
                )
        if not checkpoint["phase"].strip() or not checkpoint["next_action"].strip():
            return services_module.contract_error(
                "checkpoint.phase and checkpoint.next_action must be non-empty strings",
                status_code=400,
            )
        for field in ("affected_paths", "evidence_ids", "blockers"):
            if any(type(value) is not str for value in checkpoint[field]):
                return services_module.contract_error(
                    f"checkpoint.{field} items must be strings for action='task_checkpoint'",
                    status_code=400,
                )
        state_data = checkpoint.get("state_data")
        if isinstance(state_data, dict) and "memory_audit" in state_data:
            audit = state_data["memory_audit"]
            if not isinstance(audit, dict) or (not audit.get("used_ids") and not (isinstance(audit.get("not_used_reason"), str) and audit["not_used_reason"].strip())):
                return services_module.contract_error(
                    "checkpoint.state_data.memory_audit requires used_ids or nonempty not_used_reason",
                    status_code=400,
                )
    if action == "worktree_release" and not worktree_path and not worktree_id:
        return services_module.contract_error("worktree_path or worktree_id is required for action='worktree_release'", status_code=400)
    requested_root = str(root or "").strip()
    if action in {"curate_dataset", "laya_decision", "task_budget_increase"} and not services_module.is_rooted_path(requested_root):
        return services_module.contract_error(f"explicit absolute root is required for action='{action}'", status_code=400)
    root = services_module._client_root(root)
    if action.startswith("task_"):
        rejection = services_module._subminimum_budget_rejection({"max_response_tokens": max_response_tokens})
        if rejection is not None:
            return rejection
    task_fence_kwargs: dict[str, Any] = {}
    if action in TASK_FENCE_MUTATION_ACTIONS | {"task_claim"}:
        fence_inputs = {"root": root, "task_id": task_id}
        if action == "task_checkpoint":
            fence_inputs["checkpoint"] = checkpoint
        if action == "task_rollback" and reason_supplied:
            fence_inputs["reason"] = reason
        if expected_binding_revision is not None:
            fence_inputs["expected_binding_revision"] = expected_binding_revision
        for field, field_value in (
            ("session_id", session_id), ("client_instance_id", client_instance_id),
            ("attempt_fence", attempt_fence),
        ):
            if field_value is not None and field_value != "":
                fence_inputs[field] = field_value
        validation_error = services_module.validate_operation_arguments("local_ai_coord", action, fence_inputs)
        if validation_error is not None:
            return services_module.contract_error(validation_error, status_code=400)
        task_fence_kwargs, fence_error = _task_fence_arguments(
            services_module, action, task_id, session_id=session_id,
            client_instance_id=client_instance_id, attempt_fence=attempt_fence,
            expected_binding=expected_binding,
        )
        if fence_error is not None:
            return services_module.contract_error(fence_error, status_code=409)
    if action == "task_zombie_reap":
        reap_payload = {
            "action": "reap_expired", "auto_recover": True,
            "root": root, "task_id": task_id, **task_fence_kwargs,
        }
        opencode_session_id = services_module._CURRENT_OPENCODE_SESSION_ID.get()
        requested, _, _, budget_enabled = services_module._response_budget(action, {
            "max_response_tokens": max_response_tokens,
            "response_profile": response_profile,
            "reuse_key": reuse_key,
            "tool": action,
        })
        if budget_enabled:
            reap_payload["response_budget_tokens"] = requested
        result = services_module.CLIENT.post(
            "/api/agent-state/tasks", reap_payload, timeout=services_module._timeout("quick")
        )
        if opencode_session_id and isinstance(result, dict):
            renewed = result.get("attempt_fence")
            if renewed is not None:
                current = _opencode_task_fence(services_module, opencode_session_id, task_id)
                if not _refresh_opencode_task_fence(
                    services_module, opencode_session_id, task_id, current, renewed,
                ):
                    return services_module.contract_error("OpenCode task lease renewal was not confirmed", status_code=409)
                result = {key: value for key, value in result.items() if key != "attempt_fence"}
        if (opencode_session_id and isinstance(result, dict)
                and result.get("success") is True and result.get("task_status") in {"completed", "failed", "cancelled"}):
            _forget_opencode_task_fence(services_module, opencode_session_id, task_id)
        return services_module._compact(result, "coord")
    if action == "task_cleanup_worktree":
        cleanup_payload = {
            "action": "cleanup_worktree", "task_id": task_id, "root": root, **task_fence_kwargs,
        }
        opencode_session_id = services_module._CURRENT_OPENCODE_SESSION_ID.get()
        requested, _, _, budget_enabled = services_module._response_budget(action, {
            "max_response_tokens": max_response_tokens,
            "response_profile": response_profile,
            "reuse_key": reuse_key,
            "tool": action,
        })
        if budget_enabled:
            cleanup_payload["response_budget_tokens"] = requested
        result = services_module.CLIENT.post(
            "/api/agent-state/tasks", cleanup_payload, timeout=services_module._timeout("quick")
        )
        if opencode_session_id and isinstance(result, dict):
            renewed = result.get("attempt_fence")
            if renewed is not None:
                current = _opencode_task_fence(services_module, opencode_session_id, task_id)
                if not _refresh_opencode_task_fence(
                    services_module, opencode_session_id, task_id, current, renewed,
                ):
                    return services_module.contract_error("OpenCode task lease renewal was not confirmed", status_code=409)
                result = {key: value for key, value in result.items() if key != "attempt_fence"}
        return services_module._compact(result, "coord")
    if action in {"ask", "answer"}:
        question_payload = {
            "action": action, "root": root,
            "question_id": question_id, "task_id": task_id,
        }
        if action == "ask":
            question_payload["question"] = question
            if not task_id:
                question_payload["session_id"] = session_id
        else:
            question_payload["answer"] = answer
        requested, _, _, budget_enabled = services_module._response_budget(action, {
            "max_response_tokens": max_response_tokens,
            "response_profile": response_profile,
            "reuse_key": reuse_key,
            "tool": action,
        })
        if budget_enabled:
            question_payload["response_budget_tokens"] = requested
        return services_module._compact(services_module.CLIENT.coord(**question_payload), "status", extra_fields=["question"])
    if action.startswith("task_"):
        task_kwargs: dict[str, services_module.Any] = {
            "action": action, "task_id": task_id, "contract": contract,
            "checkpoint": checkpoint, "status": status, "reason": reason,
            "root": root, "include_stale": include_stale,
            **task_fence_kwargs,
        }
        if action == "task_rollback" and not reason_supplied:
            task_kwargs.pop("reason")
        if ttl_seconds is not None:
            task_kwargs["ttl_seconds"] = ttl_seconds
        if action == "task_budget_increase":
            task_kwargs = {"action": action, "root": root, "task_id": task_id,
                           "reason": reason, "budget": budget}
        if action == "task_repair_session":
            task_kwargs = {"action": action, "root": root, "task_id": task_id,
                           "session_id": session_id, "reason": reason}
        if action in {"task_checkpoint", "task_transition", "task_complete", "task_resume"}:
            if expected_binding_revision is not None:
                task_kwargs["expected_binding_revision"] = expected_binding_revision
            if expected_binding is not None:
                task_kwargs["expected_binding"] = expected_binding
            if expected_root is not None:
                task_kwargs["expected_root"] = expected_root
            if expected_criteria is not None:
                task_kwargs["expected_criteria"] = expected_criteria
        if expected_task_revision is not None:
            if action != "task_checkpoint":
                return services_module.contract_error(
                    "expected_task_revision is supported only for task_checkpoint",
                    status_code=400,
                )
            task_kwargs["expected_revision"] = expected_task_revision
        if idempotency_key and action in {
            "task_checkpoint", "task_transition", "task_complete", "task_resume",
        }:
            task_kwargs["idempotency_key"] = idempotency_key
        if action in {
            "task_create", "task_claim", "task_checkpoint", "task_fail", "task_transition", "task_complete",
            "task_rollback", "task_resume", "task_heartbeat", "task_budget_increase", "task_repair_session",
        }:
            budget_options = {
                "max_response_tokens": max_response_tokens,
                "response_profile": response_profile,
                "reuse_key": reuse_key,
                "tool": action,
            }
            subminimum = services_module._subminimum_budget_rejection(budget_options)
            if subminimum is not None:
                return subminimum
            requested, _, _, budget_enabled = services_module._response_budget(action, budget_options)
            if budget_enabled:
                task_kwargs["response_budget_tokens"] = requested
        if action == "task_list":
            task_kwargs["query"] = query
            task_kwargs["limit"] = limit if limit is not None else 20
            if offset is not None:
                task_kwargs["offset"] = offset
            if status:
                task_kwargs["status"] = status
            if owner:
                task_kwargs["owner"] = owner
        if action == "task_fail":
            fail_reason = reason or "Task failed"
            task_kwargs["reason"] = fail_reason
        if action == "task_checkpoint" and expected_revision is not None:
            task_kwargs["expected_revision"] = expected_revision
        if action in {"task_checkpoint", "task_transition", "task_complete", "task_resume"}:
            if expected_binding is not None:
                task_kwargs["expected_binding"] = expected_binding
            if expected_root is not None:
                task_kwargs["expected_root"] = expected_root
            if expected_criteria is not None:
                task_kwargs["expected_criteria"] = expected_criteria
            if idempotency_key:
                task_kwargs["idempotency_key"] = idempotency_key
        opencode_session_id = services_module._CURRENT_OPENCODE_SESSION_ID.get()
        opencode_instance_id = services_module._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.get()
        if opencode_session_id and action == "task_create":
            task_kwargs["context"] = {"session_id": opencode_session_id}
        if action == "task_create":
            task_inputs: dict[str, services_module.Any] = {
                "root": root, "task_id": task_id, "contract": contract,
            }
            flat_fields = {
                "goal": goal, "task": task, "paths": paths, "scope": scope,
                "acceptance_criteria": acceptance_criteria, "criteria": criteria,
                "title": title, "description": description,
                "criterion": criterion,
            }
            task_inputs.update({
                field: value for field, value in flat_fields.items()
                if value is not None and value not in ("", [], False, 0)
            })
            validation_error = services_module.validate_operation_arguments(
                "local_ai_coord", "task_create", task_inputs,
            )
            if validation_error is not None:
                return services_module.contract_error(validation_error, status_code=400)
        if action == "task_complete" and allow_adopt:
            task_kwargs["allow_adopt"] = True
        if action == "task_complete" and operator_waiver is not None:
            task_kwargs["operator_waiver"] = operator_waiver
        if action == "task_claim":
            claim_kwargs = {
                "action": "task_claim", "task_id": task_id, "owner": owner,
                "root": root, **task_fence_kwargs,
            }
            if "response_budget_tokens" in task_kwargs:
                claim_kwargs["response_budget_tokens"] = task_kwargs["response_budget_tokens"]
            if opencode_session_id:
                if _has_live_opencode_task_fence(services_module, opencode_session_id, task_id):
                    task = services_module.CLIENT.post(
                        "/api/agent-state/tasks", {"action": "get", "root": root, "task_id": task_id},
                        timeout=services_module._timeout("state_control"),
                    )
                    return services_module._compact(task, "task_memory")
            claim_result = services_module.CLIENT.coord(**claim_kwargs)
            if opencode_session_id and isinstance(claim_result, dict):
                if claim_result.get("success") is not True:
                    return services_module._compact(claim_result, "task_memory")
                fence = claim_result.get("attempt_fence")
                if claim_result.get("success") is True and _remember_opencode_task_fence(
                    services_module, opencode_session_id, task_id, fence
                ):
                    claim_result = {key: value for key, value in claim_result.items() if key != "attempt_fence"}
                else:
                    return services_module.contract_error(
                        "OpenCode task lease could not be retained; task mutation remains blocked",
                        status_code=409,
                    )
            return services_module._compact(claim_result, "task_memory")
        task_result = services_module.CLIENT.coord(
            **task_kwargs,
        )
        if (opencode_session_id and action in {
                "task_checkpoint", "task_fail", "task_transition", "task_complete",
                "task_rollback", "task_resume", "task_heartbeat",
        } and isinstance(task_result, dict)):
            renewed = task_result.get("attempt_fence")
            if renewed is not None and action not in {"task_complete", "task_fail"}:
                if not _refresh_opencode_task_fence(
                    services_module, opencode_session_id, task_id,
                    _opencode_task_fence(services_module, opencode_session_id, task_id), renewed,
                ):
                    return services_module.contract_error("OpenCode task lease renewal was not confirmed", status_code=409)
            task_result = {key: value for key, value in task_result.items() if key != "attempt_fence"}
        if (opencode_session_id and isinstance(task_result, dict)
                and task_result.get("success") is True and action == "task_create"):
            created_task = task_result.get("task")
            created_task_id = created_task.get("task_id") if isinstance(created_task, dict) else task_id
            if _opencode_task_fence(services_module, opencode_session_id, created_task_id) is None:
                claim_result = services_module.CLIENT.coord(
                    action="task_claim", task_id=created_task_id,
                    owner=getattr(services_module.CLIENT, "agent", "opencode-local"), root=root,
                    session_id=opencode_session_id, client_instance_id=opencode_instance_id,
                    **({"response_budget_tokens": requested} if budget_enabled else {}),
                )
                fence = claim_result.get("attempt_fence") if isinstance(claim_result, dict) else None
                if (not isinstance(claim_result, dict) or claim_result.get("success") is not True
                        or not _remember_opencode_task_fence(
                            services_module, opencode_session_id, created_task_id, fence
                        )):
                    return services_module.contract_error(
                        "OpenCode task was created but its session lease could not be retained; mutation remains blocked",
                        status_code=409,
                    )
            task_result = {key: value for key, value in task_result.items() if key != "attempt_fence"}
        task_projection = services_module._compact(task_result, "task_memory")
        restore_checkpoint_projection_fields(task_result, task_projection)
        if (opencode_session_id and isinstance(task_result, dict)
                and task_result.get("success") is True
                and action in {"task_complete", "task_fail"}):
            _forget_opencode_task_fence(services_module, opencode_session_id, task_id)
        if (action == "task_list" and isinstance(task_result, dict)
                and task_result.get("success") is True and task_result.get("tasks") == []
                and isinstance(task_projection, dict) and task_projection.get("success") is True):
            task_projection["tasks"] = []
        return task_projection
    if action in {"memory_record", "memory_delete", "memory_promote"}:
        supplied = {"action": action, "root": root, "scope": scope}
        if action == "memory_record":
            supplied["key"] = key
            if value is not None:
                supplied["value"] = value
            if contradicts_record_id is not None:
                supplied["contradicts_record_id"] = contradicts_record_id
            if supersedes_record_id is not None:
                supplied["supersedes_record_id"] = supersedes_record_id
        if action in {"memory_delete", "memory_promote"}:
            supplied["record_id"] = record_id
        if action == "memory_promote":
            supplied["target_scope"] = target_scope
            if target_scope_id is not None:
                supplied["target_scope_id"] = target_scope_id
        for field, field_value in (
            ("task_id", task_id), ("session_id", session_id), ("clone_id", clone_id),
            ("worktree_id", worktree_id), ("branch", branch),
        ):
            if field_value:
                supplied[field] = field_value
        for alias, alias_value in (("name", name), ("content", content), ("query", query)):
            if alias_value not in (None, ""):
                supplied[alias] = alias_value
        contract_error_value = services_module.validate_operation_arguments("local_ai_coord", action, supplied)
        if contract_error_value:
            return services_module.contract_error(contract_error_value, status_code=400)
    if action.startswith("memory_"):
        if value is None:
            value = ""
        mem_root = root if (requested_root and requested_root != ".") else services_module._workspace
        mem_include_all = True if (action == "memory_find" and not requested_root and not scope) else False
        memory_kwargs = {"action": action, "root": mem_root}
        for field, field_value in (
            ("scope", scope), ("task_id", task_id),
            ("session_id", session_id), ("clone_id", clone_id),
            ("worktree_id", worktree_id), ("branch", branch),
        ):
            if field_value:
                memory_kwargs[field] = field_value
        if action == "memory_record":
            memory_kwargs.update(key=key, value=value)
            if status:
                memory_kwargs["status"] = status
            if contradicts_record_id is not None:
                memory_kwargs["contradicts_record_id"] = contradicts_record_id
            if supersedes_record_id is not None:
                memory_kwargs["supersedes_record_id"] = supersedes_record_id
        elif action == "memory_find":
            memory_kwargs["query"] = query
            if key:
                memory_kwargs["key"] = key
            if status:
                memory_kwargs["status"] = status
        elif action in {"memory_get", "memory_delete", "memory_promote"}:
            memory_kwargs["record_id"] = record_id
        if action == "memory_promote":
            memory_kwargs["target_scope"] = target_scope
            if target_scope_id is not None:
                memory_kwargs["target_scope_id"] = target_scope_id
        if kind:
            memory_kwargs["kind"] = kind
        if mem_include_all:
            memory_kwargs["include_all_scopes"] = True
        if limit is not None:
            memory_kwargs["limit"] = limit
        if ttl_seconds is not None:
            memory_kwargs["ttl_seconds"] = ttl_seconds
        if confidence is not None:
            memory_kwargs["confidence"] = confidence
        return services_module._compact(services_module.CLIENT.coord(**memory_kwargs), "task_memory")
    if action == "context_compile":
        return services_module._context_pack_projection(services_module.CLIENT.post("/api/agent-state/context", {
            "action": "compile", "task_id": task_id,
            "token_budget": max_tokens or 4000, "root": root,
            "changed_paths": paths or [],
            "since_hash": since_hash,
            "compact": True,
            "include_diagnostics": bool(include_diagnostics),
            "clone_id": clone_id,
            "worktree_id": worktree_id,
            "branch": branch,
            "repository_id": repository_id,
            "session_id": session_id,
            "repository_revision": repository_revision,
            "phase": phase,
            "focus": list(focus or []),
            "preload_profile": preload_profile,
        }, timeout=services_module._timeout("context")))
    if action == "record_native_receipt":
        if not task_id or not criterion or not command_id:
            return services_module.contract_error("record_native_receipt requires task_id, criterion, and command_id")
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/verification", {
            "action": "native_receipt", "root": root, "task_id": task_id,
            "criterion": criterion, "command_id": command_id,
        }, timeout=services_module._timeout("quick")), "verify")
    if action == "verify_receipt":
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/verification", {
            "action": "receipt", "receipt": receipt, "root": root,
        }, timeout=services_module._timeout("quick")), "verify")
    if action == "verify_completion":
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/verification", {
            "action": "completion", "task_id": task_id, "root": root,
            "repository_revision": repository_revision,
        }, timeout=services_module._timeout("quick")), "verify")
    if action == "verify_export":
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/verification", {
            "action": "export", "task_id": task_id, "root": root,
            "format": "markdown" if format is None else format,
        }, timeout=services_module._timeout("quick")), "verify")
    if action == "negative_knowledge_preview":
        try:
            from .repo_knowledge import RepoKnowledgeStore
            from .repo_project_incidents import build_project_incident_record

            incident = dict(record) if isinstance(record, dict) else {}
            canonical = build_project_incident_record(
                RepoKnowledgeStore(root), incident, provenance={"origin_kind": "agent_preview"},
            )
        except Exception as exc:
            return services_module.contract_error(str(exc), status_code=400)
        return services_module._compact(services_module.CLIENT.post("/api/repo/knowledge/manage", {
            "action": "preview_batch", "root": root,
            "records": [{"record": canonical, "expected_revision": ""}],
        }, timeout=services_module._timeout("quick")), "task_memory")
    if action == "negative_knowledge_record":
        rec = dict(record) if isinstance(record, dict) else {}
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/incidents", {
            **rec, "action": "record", "root": root,
        }, timeout=services_module._timeout("quick")), "task_memory")
    if action == "negative_knowledge_find":
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/incidents", {
            "action": "find", "root": root,
            "query": query, "limit": 100 if limit is None else limit,
        }, timeout=services_module._timeout("state_control")), "task_memory")
    if action == "incident_decision":
        return services_module._compact(services_module.CLIENT.coord(
            action=action, fingerprint=fingerprint, state_revision=state_revision,
            root=root,
        ), "status")
    if action == "client_status":
        from local_ai_hub.client_adapters.registry import (
            ClientRegistry,
        )
        agent_header = services_module.os.environ.get("LOCAL_AI_AGENT")
        adapter = ClientRegistry.get(agent_header=agent_header)
        report = adapter.capability_report(repo_root=services_module._client_root(root))
        report["success"] = True
        return services_module._compact(report, "coord")
    if action == "claim":
        result = services_module.CLIENT.post("/api/leases/claim_batch", {
            "owner": owner, "root": root, "paths": paths or [], "ttl_seconds": 900 if ttl_seconds is None else ttl_seconds, "purpose": purpose,
        })
        if isinstance(result, dict) and result.get("success") is True:
            lease = result.get("lease_id")
            if not isinstance(lease, str) or not services_module.re.fullmatch(r"lease_[0-9a-f]{20}", lease):
                return services_module._compact({"success": False, "mutation_applied": True, "outcome_unknown": True,
                                 "error": "lease claim returned invalid lease identity"})
            result = {key: result[key] for key in ("success", "lease_id", "expires_at") if key in result}
            result["mutation_applied"] = True
        return services_module._compact(result)
    if action == "release":
        result = services_module.CLIENT.post("/api/leases/release", {"owner": owner, "lease_id": lease_id})
        if isinstance(result, dict) and result.get("success") is True:
            rows = result.get("released_rows")
            if type(rows) is not int or rows < 0:
                return services_module._compact({"success": False, "outcome_unknown": True,
                                 "error": "lease release returned invalid row count"})
            result = {"success": True, "released_rows": rows, "mutation_applied": rows > 0}
        return services_module._compact(result)
    if action == "renew":
        return services_module._compact(services_module.CLIENT.post("/api/leases/renew", {"owner": owner, "lease_id": lease_id, "ttl_seconds": 900 if ttl_seconds is None else ttl_seconds}))
    if action == "leases":
        return services_module._compact(services_module.CLIENT.get(f"/api/leases?root={services_module.quote(root)}"))
    if board_arguments is not None:
        payload = {"action": action.removeprefix("blackboard_"), **board_arguments}
        return services_module._compact(services_module.CLIENT.post(
            "/api/agent-state/blackboard", payload, timeout=services_module._timeout("quick")
        ), "status")
    if action == "swarm_dispatch":
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/swarm/dispatch", {
            "goal": goal,
            "target_paths": [] if target_paths is None else target_paths,
            "test_command": test_command,
            "author": author,
            "root": root or ".",
        }, timeout=services_module._timeout("quick")), "status")
    if action == "swarm_step":
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/swarm/step", {
            "swarm_id": swarm_id,
            "role": role,
            "action": swarm_action,
            "payload": {} if payload is None else payload,
            "root": root or ".",
        }, timeout=services_module._timeout("quick")), "status")
    if action == "swarm_status":
        return services_module._compact(services_module.CLIENT.get(f"/api/agent-state/swarm/{services_module.quote(swarm_id)}?root={services_module.quote(root)}", timeout=services_module._timeout("quick")), "status")
    if action == "swarm_list":
        params = [f"root={services_module.quote(root)}"]
        if state:
            params.append(f"state={services_module.quote(state)}")
        return services_module._compact(services_module.CLIENT.get(f"/api/agent-state/swarm?{'&'.join(params)}", timeout=services_module._timeout("quick")), "status")
    if action == "swarm_cancel":
        return services_module._compact(services_module.CLIENT.post("/api/agent-state/swarm/cancel", {"swarm_id": swarm_id, "reason": reason, "root": root or "."}, timeout=services_module._timeout("quick")), "status")
    if action == "worktree_lease":
        return services_module._compact(services_module.CLIENT.coord(action="worktree_lease", root=root, branch=branch or None), "status")
    if action == "worktree_release":
        return services_module._compact(services_module.CLIENT.coord(action="worktree_release", root=root, worktree_path=worktree_path, worktree_id=worktree_id, delete_branch=delete_branch, branch=branch or None), "status")
    if action == "pubsub_publish":
        return services_module._compact(services_module.CLIENT.coord(
            action="pubsub_publish", topic=topic, message=message,
            publisher=publisher, root=root,
        ), "status")
    if action == "pubsub_poll":
        return services_module._compact(services_module.CLIENT.coord(
            action="pubsub_poll", topic=topic, after_seq=after_seq,
            limit=limit, after_ts=after_ts, root=root,
        ), "status")
    if action == "simulate_merge":
        return services_module._compact(
            services_module.CLIENT.coord(
                action="simulate_merge",
                root=root,
                source_branch=source_branch,
                target_branch=target_branch,
            ),
            "general",
            extra_fields=["mergeable", "conflicts", "exit_code"],
        )
    if action == "curate_dataset":
        payload = {
            "action": "curate_dataset",
            "root": root,
            "output_path": output_path,
            "min_receipts": min_receipts,
            "format": "jsonl" if format is None else format,
        }
        if laya_operation is not None:
            payload["laya_operation"] = laya_operation
        return services_module._compact(services_module.CLIENT.post(
            "/api/agent-state/tasks", payload, timeout=services_module._timeout("quick"),
        ), "status", ["service_available", "model_resident", "runtime"])
    if action == "laya_decision":
        payload = {"action": action, "root": root, "laya_operation": laya_operation}
        return services_module._compact(services_module.CLIENT.post(
            "/api/laya/decision", payload, timeout=services_module._timeout("quick"),
        ), "general", ["service_available", "model_resident", "runtime", "baseline", "decision"])
    if action in {
        "wait_for_event", "semaphore_acquire", "semaphore_release", "semaphore_status",
        "session_briefing",
    }:
        coord_kwargs = dict(
            action=action, root=root,
            name=name,
            capacity=capacity, timeout=timeout, ttl_seconds=ttl_seconds, purpose=purpose,
            owner=owner, lease_id=lease_id, topic=topic,
            filter_payload=filter_payload, limit=limit, include=include, session_id=session_id,
            query=query,
        )
        return services_module._compact(services_module.CLIENT.coord(**coord_kwargs), "status")
    return services_module._invalid_action("local_ai_coord", action, tuple(services_module.CoordAction.__args__), "Use coordination for bounded shared state; the main agent remains the owner of final integration.")
