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
    """List, plan, or persist and read unverified recipe experiment attempts."""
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
            result = {"success": True, **build_recipe_discovery_response(request, config=services_module.CFG)}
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
            store = RecipeCandidateStore(state_dir)
            if action == "experiment_record":
                if (not isinstance(request, dict) or not isinstance(request.get("candidate"), dict)
                        or not isinstance(request.get("spec"), dict)):
                    return {"success": False, "status_code": 400, "error": "recipe_experiment_candidate_and_spec_required",
                            "terminal": True, "retryable": False}
                record = store.record_experiment(
                    request["candidate"], request["spec"], outcome=request.get("outcome"),
                )
                result = {
                    "success": True,
                    "experiment": record,
                    "execution": {"performed": False, "activation_performed": False},
                }
            elif action == "experiment_plan":
                experiments = request.get("experiments") if isinstance(request, dict) else None
                if not isinstance(experiments, list):
                    return {"success": False, "status_code": 400,
                            "error": "recipe_experiment_schedule_required",
                            "terminal": True, "retryable": False}
                from .recipe_experiment_scheduler import plan_recipe_experiment_schedule
                result = {
                    "success": True,
                    "schedule": plan_recipe_experiment_schedule(
                        store, experiments, max_experiments=request.get("max_experiments", 8),
                    ),
                }
            elif action == "experiment_inspect":
                if (not isinstance(request, dict) or not isinstance(request.get("candidate"), dict)
                        or not isinstance(request.get("spec"), dict)):
                    return {"success": False, "status_code": 400,
                            "error": "recipe_experiment_candidate_and_spec_required",
                            "terminal": True, "retryable": False}
                from .recipe_task_qualification_adapter import inspect_task_qualification_for_recipe
                result = {
                    "success": True,
                    "inspection": inspect_task_qualification_for_recipe(
                        request["candidate"], request["spec"], request.get("run"),
                        request.get("qualification"), run_artifact_id=request.get("run_artifact_id"),
                    ),
                }
            elif action == "experiment_get":
                experiment_id = request.get("experiment_id") if isinstance(request, dict) else None
                if not isinstance(experiment_id, str):
                    return {"success": False, "status_code": 400, "error": "recipe_experiment_id_required",
                            "terminal": True, "retryable": False}
                record = store.find_experiment(experiment_id)
                result = {"success": True, "experiment": record}
            else:
                result = {
                    "success": True,
                    "candidate_versions": store.list_versions(),
                    "execution": {"performed": False, "activation_performed": False},
                }
        except RecipeCandidateStoreError as exc:
            return {
                "success": False,
                "status_code": 400 if action.startswith("experiment_") else 503,
                "error_code": str(exc),
                "terminal": True,
                "retryable": False,
            }
    return services_module._compact(result, "artifact")
