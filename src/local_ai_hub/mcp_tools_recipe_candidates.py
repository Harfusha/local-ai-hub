from __future__ import annotations

from typing import Any, Literal, TypeAlias

from .operation_contracts import operation_actions

RecipeCandidatesAction: TypeAlias = Literal[*operation_actions("local_ai_recipe_candidates")]


def local_ai_recipe_candidates(
    action: RecipeCandidatesAction = "list",
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    response_profile: str = "",
    reuse_key: str = "",
) -> dict[str, Any]:
    """List persisted portable recipe candidate versions without executing or activating them."""
    from . import mcp_server as services_module

    tool = "local_ai_recipe_candidates"
    if not services_module.operation_enabled(services_module.FEATURES, tool):
        return {
            "success": False,
            "status_code": 403,
            "unsupported": True,
            "terminal": True,
            "retryable": False,
            "error": f"{tool} is disabled in configuration",
        }
    arguments: dict[str, Any] = {}
    if extra_fields is not None:
        arguments["extra_fields"] = extra_fields
    error = services_module.validate_operation_arguments(tool, action, arguments)
    if error is not None:
        return {"success": False, "status_code": 400, "error": error, "terminal": True, "retryable": False}

    from .recipe_candidate_store import RecipeCandidateStore, RecipeCandidateStoreError
    from .state_paths import configured_state_dir

    try:
        state_dir = configured_state_dir(services_module.CFG, create=False)
        result = {
            "success": True,
            "candidate_versions": RecipeCandidateStore(state_dir).list_versions(),
            "execution": {"performed": False, "activation_performed": False},
        }
    except RecipeCandidateStoreError:
        return {
            "success": False,
            "status_code": 503,
            "error_code": "recipe_candidate_store_unavailable",
            "terminal": True,
            "retryable": False,
        }
    return services_module._compact(result, "artifact")
