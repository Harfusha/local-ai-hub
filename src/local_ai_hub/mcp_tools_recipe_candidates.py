from __future__ import annotations

from typing import Any, Literal, TypeAlias

from .operation_contracts import operation_actions

RecipeCandidatesAction: TypeAlias = Literal[*operation_actions("local_ai_recipe_candidates")]


def local_ai_recipe_candidates(
    action: RecipeCandidatesAction = "list",
    request: dict[str, Any] | None = None,
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    response_profile: str = "",
    reuse_key: str = "",
) -> dict[str, Any]:
    """List stored candidates or create an advisory recipe discovery plan."""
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
    if request is not None:
        arguments["request"] = request
    if extra_fields is not None:
        arguments["extra_fields"] = extra_fields
    error = services_module.validate_operation_arguments(tool, action, arguments)
    if error is not None:
        return {"success": False, "status_code": 400, "error": error, "terminal": True, "retryable": False}

    if action == "plan":
        if not isinstance(request, dict):
            return {
                "success": False,
                "status_code": 400,
                "error": "recipe_discovery_request_required",
                "terminal": True,
                "retryable": False,
            }
        from .http_routes_post import build_recipe_discovery_response
        try:
            result = {"success": True, **build_recipe_discovery_response(request)}
        except (TypeError, ValueError) as exc:
            return {
                "success": False,
                "status_code": 400,
                "error": str(exc),
                "terminal": True,
                "retryable": False,
            }
    else:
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
