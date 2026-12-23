from __future__ import annotations

from typing import Any, Literal, TypeAlias

from .operation_contracts import operation_actions

WorkAction: TypeAlias = Literal.__getitem__(operation_actions("local_ai_work", None))


def local_ai_work(
    action: WorkAction,
    root: str = ".",
    task: str = "",
    work_id: str = "",
    task_id: str = "",
    acceptance_criteria: list[str] | None = None,
    constraints: list[str] | None = None,
    mode: str = "bounded",
    allowed_paths: list[str] | None = None,
    approved_commands: list[str] | None = None,
    permissions: dict[str, Any] | None = None,
    budget: dict[str, Any] | None = None,
    timeout_seconds: float = 90.0,
    answer: str = "",
    response_profile: str = "compact",
    return_fields: list[str] | None = None,
    max_output_tokens: int = 0,
    keep_failed_workspace: bool = False,
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    reuse_key: str = "",
) -> dict[str, Any]:
    """MCP public tool entrypoint. Whole-task local execution with durable verified handoff. See dynamic description for policy and response projection."""
    from . import mcp_server as services_module
    if action == "submit" and mode != "bounded":
        return {"success": False, "unsupported": True, "terminal": True, "retryable": False, "error": "local_ai_work submit requires mode='bounded'"}
    if isinstance(action, str) and action in {"submit", "continue"} and not services_module.FEATURES.operation_enabled("local_ai_work", action):
        return {"success": False, "unsupported": True, "terminal": True, "retryable": False,
                "error_code": "bounded_work_disabled", "error": "bounded local work is disabled in configuration"}
    valid_actions = tuple(services_module.WorkAction.__args__)
    if not isinstance(action, str) or action not in valid_actions:
        action_label = action if isinstance(action, str) else f"<{type(action).__name__}>"
        return services_module._invalid_action("local_ai_work", action_label, valid_actions, "Use submit for a closed task and one bounded wait/get for handoff.")
    raw_work_call = services_module._CURRENT_MCP_CALL_ARGUMENTS.get()
    budget_supplied = bool(raw_work_call and raw_work_call[0] == "local_ai_work" and "budget" in raw_work_call[1])
    permissions_supplied = bool(raw_work_call and raw_work_call[0] == "local_ai_work" and "permissions" in raw_work_call[1])
    payload: dict[str, Any] = {
        "action": action, "root": services_module._client_root(root), "task": task, "work_id": work_id, "task_id": task_id,
        "acceptance_criteria": acceptance_criteria or [], "constraints": constraints or [], "mode": mode,
        "permissions": permissions if permissions is not None or permissions_supplied else {}, "budget": budget if budget is not None or budget_supplied else {}, "timeout_seconds": timeout_seconds, "answer": answer,
        "response_profile": response_profile, "return_fields": return_fields or [], "max_output_tokens": max_output_tokens,
        "keep_failed_workspace": keep_failed_workspace,
    }
    if allowed_paths is not None:
        payload["allowed_paths"] = allowed_paths
    if approved_commands is not None:
        payload["approved_commands"] = approved_commands
    transport_timeout = services_module._timeout("quick")
    if action == "wait":
        client_limit = max(0.0, float(getattr(services_module.CLIENT, "max_request_timeout", transport_timeout)))
        # Reserve a bounded response margin even with a large quick timeout.
        transport_margin = min(5.0, transport_timeout, client_limit / 2.0)
        effective_wait = min(max(0.0, float(timeout_seconds)), 90.0, max(0.0, client_limit - transport_margin))
        payload["timeout_seconds"] = effective_wait
        transport_timeout = min(client_limit, effective_wait + transport_margin)
    result = services_module.CLIENT.post("/api/work-orders", payload, timeout=transport_timeout)
    projected = services_module._compact(result, "status")
    if action == "submit" and isinstance(result, dict) and isinstance(projected, dict):
        for key in ("work_id", "status", "idempotent_replay", "conflict", "outcome_unknown",
                    "terminal", "retryable", "operation_not_started"):
            item = result.get(key)
            if isinstance(item, bool) or (isinstance(item, str) and len(item) <= 160
                                          and not any(ord(c) < 32 or ord(c) == 127 for c in item)):
                projected[key] = item
    return projected
