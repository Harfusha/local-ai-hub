"""Small, dependency-free contracts for public hub operations."""

from __future__ import annotations

from collections.abc import Iterable
import json
import math
import re
from copy import deepcopy
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from typing import Any

from .search_pagination import MAX_PAGE_SIZE, MAX_PAGE_WINDOW, pagination_bounds_error
from .automation import AUTOMATION_REQUEST_SCHEMA
from .agent_instruction_contracts import ASSIST_ARGUMENT_RECIPE, ASSIST_PURPOSE_HINT

from .context_phases import CONTEXT_PHASES
from .request_budget import LIMIT_FIELDS, _validated_limits
from .rag_constants import RAG_WORKSPACE_DEFAULT_LIMIT, RAG_WORKSPACE_MAX_LIMIT, RAG_WORKSPACE_MAX_OFFSET
from .registered_project_snapshot import MAX_REGISTRY_OFFSET

_CALL_GRAPH_MAX_DEPTH = 2

# Keep nested job selectors and submit/retry capability projections aligned.
ASYNC_JOB_ACTIONS = ("delegate", "reason", "review", "review_diff", "second_opinion",
                     "compress", "route", "batch", "speculative_lint", "rag_index")

# These operations can spend inference allowance, including optional retrieval
# stages. Status, cancellation, recovery and local metadata do not accept a new
# allowance. Client-side repo pipelines have no single server-owned ledger.
EXECUTION_BUDGET_ACTIONS = {
    "local_ai_task": frozenset({
        "delegate", "explore", "reason", "continue", "review", "second_opinion",
        "assist", "compress", "route", "batch", "submit",
        "hardware_benchmark", "speculative_draft", "vision", "transcribe",
        "eval_suite", "eval_drift", "complete_code", "scaffold",
    }),
    "local_ai_repo": frozenset({
        "search", "context", "route", "delegate", "solve", "review_diff",
        "generate_tests", "split_changes", "source", "investigate",
    }),
}
EXECUTION_BUDGET_SCHEMA = {
    "type": "object",
    "description": (
        "Whole server request inference allowance, shared by model calls, retries, "
        "fallbacks and auxiliary stages. Omitted limits use profile defaults; "
        "requested limits must fit server ceilings. Async delivery does not reset "
        "the allowance. This object cannot grant model qualification."
    ),
    "properties": {
        field: ({"type": "number", "exclusiveMinimum": 0} if field == "timeout_seconds"
                else {"type": "integer", "minimum": 0})
        for field in sorted(LIMIT_FIELDS)
    },
    "additionalProperties": False,
}
EVIDENCE_GAPS_SCHEMA = {
    "type": "array", "minItems": 1, "maxItems": 8, "uniqueItems": True,
    "description": (
        "Named missing evidence for solve: exact repository-relative source ranges, "
        "at most 200 lines each and 32 KiB total read output. The server checks "
        "root confinement, optional current file hash, deadline and cancellation. "
        "This does not authorize broader discovery or inference."
    ),
    "items": {
        "type": "object", "additionalProperties": False,
        "required": ["name", "path"],
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 256},
            "path": {"type": "string", "minLength": 1, "maxLength": 4096,
                     "pattern": r"^(?![\\/])(?![A-Za-z]:)(?!.*(?:^|[\\/])\.{1,2}(?:[\\/]|$))(?!.*[\\/]{2})(?!.*[\\/]$)[^\x00-\x1F\x7F*?\[\]{}]+$"},
            "start_line": {"type": "integer", "minimum": 1, "maximum": 2**31, "default": 1},
            "end_line": {"type": "integer", "minimum": 1, "maximum": 2**31,
                         "description": "Inclusive end; default start_line + 79, at most 200 lines per gap."},
            "expected_file_sha256": {"type": "string", "maxLength": 64,
                                     "pattern": r"^(?:[0-9a-f]{64})?(?![\s\S])"},
        },
    },
}


def execution_budget_argument_error(tool: str, action: str, value: Any) -> str | None:
    """Use the server ledger's numeric rules at the MCP ingress boundary."""
    if action not in EXECUTION_BUDGET_ACTIONS.get(tool, ()):
        return f"execution_budget is not valid for action='{action}'"
    if not isinstance(value, dict):
        return "execution_budget must be an object"
    try:
        _validated_limits(value, complete=False)
    except (TypeError, ValueError) as exc:
        return str(exc)
    return None

REPO_PHASES = ("", *CONTEXT_PHASES)
SPLIT_CHANGE_MODES = ("summary", "details", "semantic", "preflight", "pr", "release", "artifact", "delta")
PREPROCESS_STATUS_MODES = ("adaptive", "all_projects", "vector_coverage")
REVIEW_DIFF_MODES = ("adaptive", "ast")
REGISTERED_OPERATION_KINDS = ("async_jobs", "work_orders", "swarms")
PREPROCESS_LIFECYCLE_ACTIONS = (
    "preprocess", "preprocess_refresh", "preprocess_business_logic_refresh",
    "preprocess_pause", "preprocess_resume", "preprocess_cancel", "preprocess_unregister",
)
REPO_ROOT_ONLY_ACTIONS = (
    "profile", "map", "briefing", "audit_dependencies", "topology",
    "repo_state", "env_compat", "synthesize_rules",
)
REPO_RELATION_ACTIONS = ("callers", "callees", "implementations")
REPO_CROSS_PROJECT_ACTIONS = ("cross_project_graph", "cross_project_symbols", "cross_project_impact")
REPO_FINAL_ROOT_ACTIONS = ("dead_code", "context_budget", "reachability_dead_code", "call_graph_diff",
                           "semantic_diff", *REPO_CROSS_PROJECT_ACTIONS)
REPO_COHORT_ROOT_ACTIONS = (*REPO_ROOT_ONLY_ACTIONS, *REPO_RELATION_ACTIONS, "verify", "impact", "test_matrix",
                            *REPO_FINAL_ROOT_ACTIONS)
MAX_REPO_PIPELINE_PARALLEL_STEPS = 4
MAX_EVENT_SEQUENCE = (1 << 63) - 1
_INCIDENT_RECORD_SCHEMA = {
    "type": "object",
    "properties": {
        "incident_id": {"type": "string", "maxLength": 128},
        "operation_class": {"type": "string", "enum": ["agent", "command", "tool", "mcp", "verification"]},
        "error_class": {"type": "string", "minLength": 1, "maxLength": 128},
        "signature_hash": {"type": "string", "pattern": "^[0-9a-f]{16,64}$"},
        "resolved": {"type": "boolean"},
        "redacted_message": {"type": "string", "maxLength": 1500},
        "root_cause": {"type": "string", "maxLength": 1500},
        "verified_fix": {"type": "string", "maxLength": 1500},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "affected_paths": {"type": "array", "maxItems": 64, "items": {"type": "string", "maxLength": 512}},
    },
    "required": ["operation_class", "error_class", "signature_hash", "resolved"],
    "additionalProperties": False,
}
_NEGATIVE_KNOWLEDGE_RECORD_SCHEMA = {
    "type": "object",
    "properties": {
        "root_cause": {"type": "string", "maxLength": 1500},
        "verified_fix": {"type": "string", "maxLength": 1500},
        "message": {"type": "string", "maxLength": 4000},
        "operation_class": {"type": "string", "minLength": 1, "maxLength": 128},
        "exit_code": {"type": "integer", "minimum": -(1 << 31), "maximum": (1 << 31) - 1},
        "state_revision": {"type": "string", "maxLength": 256},
        "evidence_ids": {"type": "array", "maxItems": 64, "items": {"type": "string", "maxLength": 256}},
        "affected_paths": {"type": "array", "maxItems": 64, "items": {"type": "string", "minLength": 1, "maxLength": 512}},
    },
    "additionalProperties": False,
}
REPO_PIPELINE_MUTATING_ACTIONS = frozenset({
    "batch_replace", "ast_refactor", "preprocess", "preprocess_refresh", "preprocess_business_logic_refresh",
    "preprocess_pause", "preprocess_resume", "preprocess_cancel", "preprocess_unregister",
})


def normalize_transport_error(status_code: int, payload: Any) -> dict[str, Any]:
    """Normalize errors without replacing explicit delivery/retry state."""
    result = dict(payload) if isinstance(payload, dict) else {"error": str(payload)}
    result["success"] = False
    result["status_code"] = int(status_code)
    retryable = status_code in {408, 425, 429, 500, 502, 503, 504}
    if "retryable" not in result and "terminal" not in result:
        result.update(retryable=retryable, terminal=not retryable)
    elif "retryable" not in result:
        result["retryable"] = not bool(result["terminal"])
    elif "terminal" not in result:
        result["terminal"] = not bool(result["retryable"])
    if isinstance(result.get("error"), str):
        result["error"] = result["error"][:500]
    return result


def contract_error(message: str, *, status_code: int = 400) -> dict[str, Any]:
    return normalize_transport_error(status_code, {"error": message[:500]})


def split_changes_argument_error(arguments: dict[str, Any]) -> str | None:
    mode = arguments.get("mode", "summary")
    if not isinstance(mode, str) or mode not in SPLIT_CHANGE_MODES:
        return f"mode must be one of {', '.join(SPLIT_CHANGE_MODES)} for action='split_changes'"
    limit = arguments.get("limit", 8)
    offset = arguments.get("offset", 0)
    if type(limit) is not int or not 1 <= limit <= 8 or type(offset) is not int or not 0 <= offset <= 100000:
        return "split_changes limit must be 1 through 8 and offset 0 through 100000"
    if mode == "delta":
        if not isinstance(arguments.get("expected_revision"), str):
            return "delta requires expected_revision from a prior summary"
        if not isinstance(arguments.get("current_observed_change_set_id"), str):
            return "delta requires current_observed_change_set_id from a completed summary"
    if arguments.get("continuation_revision") is not None and mode != "delta":
        return "continuation_revision requires delta mode"
    current_id = arguments.get("current_observed_change_set_id")
    if current_id is not None and (
        mode != "delta" or not isinstance(current_id, str) or len(current_id) != 64
        or any(char not in "0123456789abcdef" for char in current_id)
    ):
        return "current_observed_change_set_id requires a 64-character delta observation ID"
    token = arguments.get("continuation_token")
    if token is not None and (not isinstance(token, str) or not 32 <= len(token) <= 128):
        return "continuation_token must be between 32 and 128 characters for action='split_changes'"
    if token is not None and (
        mode != "summary" or bool(arguments.get("changed_paths"))
    ):
        return "continuation_token requires an unscoped summary request"
    return None


def _repo_public_argument_names(actions: Iterable[str]) -> set[str] | None:
    """Prune only fields accepted by no positively closed, exposed action."""
    contract = operation_contract("local_ai_repo")
    if contract is None:
        return None
    names = set(_RESPONSE_BUDGET_PROPERTIES) | {"extra_fields", contract["selector_field"]}
    scoped_fields = _ACTION_SCOPED_FIELDS.get("local_ai_repo", {})
    for action in actions:
        row = contract["actions"].get(action)
        if row is None or row.get("allowed") is None:
            return None
        names.update(field for field in row["allowed"]
                     if field not in scoped_fields or action in scoped_fields[field])
    return names


def repo_pipeline_step_schema(repo_properties: dict[str, Any], repo_actions: Any) -> dict[str, Any]:
    """Preserve registry types and bounds in closed pipeline step inputs."""
    actions = [action for action in repo_actions if action != "pipeline"]
    names = _repo_public_argument_names(actions)
    properties = deepcopy({key: value for key, value in repo_properties.items()
                           if key not in {"steps", "action"} and (names is None or key in names)})
    properties["id"] = {"type": "string", "maxLength": 128}
    properties["action"] = {"type": "string", "enum": actions}
    return {"type": "object", "required": ["action"], "properties": properties, "additionalProperties": False,
            "description": "One independent repository request. Cost-bearing steps use their own server allowance; this client-side pipeline has no aggregate execution_budget."}


def validate_repo_pipeline_step(
    step: Any, *, index: int, step_schema: dict[str, Any], features: Any = None, default_root: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(step, dict):
        return None, f"steps[{index}] must be an object"
    error = _validate_nested_schema(step, step_schema, f"steps[{index}]", "pipeline")
    if error:
        return None, error
    effective = dict(step)
    if "root" not in effective and default_root is not None:
        # Validate the actual root that the step will receive, not an
        # incomplete pre-inheritance request. All-project status is rootless.
        effective["root"] = (
            "" if effective.get("action") == "preprocess_status" and effective.get("mode") == "all_projects"
            else default_root
        )
    arguments = {key: value for key, value in effective.items() if key != "id"}
    error = validate_operation_arguments("local_ai_repo", effective.get("action"), arguments, features=features)
    return (None, error) if error else (effective, None)


def _action_contracts(
    actions: tuple[str, ...],
    *,
    default_effect: str = "read_only",
    read_only: tuple[str, ...] = (),
    effects: dict[str, str] | None = None,
    requirements: dict[str, tuple[str, ...]] | None = None,
    required: dict[str, tuple[str, ...]] | None = None,
    non_empty: dict[str, tuple[str, ...]] | None = None,
    allowed: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, dict[str, Any]]:
    effects = effects or {}
    requirements = requirements or {}
    required = required or {}
    non_empty = non_empty or {}
    allowed = allowed or {}
    result: dict[str, dict[str, Any]] = {}
    for action in actions:
        side_effects = "read_only" if action in read_only else effects.get(action, default_effect)
        safe = side_effects == "read_only"
        result[action] = {
            "required": required.get(action, ()),
            "non_empty": non_empty.get(action, ()),
            "allowed": allowed.get(action),
            "side_effects": side_effects,
            "idempotent": safe,
            "retry_safe": safe,
            "automatic_replay": False,
            "requires": requirements.get(action, ()),
        }
    return result


_STATUS_ACTIONS = ("brief",)

# Placement and resource admission are checked at execution. Discovery must
# not hide cheap configured operations solely because of a hardware label.
# Bounded mutation is distinct: new work requires the effective balanced
# capacity class, while existing orders remain inspectable and cancellable.
# Keep action IDs here so MCP schemas and direct runtime validation share one
# policy table. Unlisted operations retain their existing feature/authority
# gates and are not made GPU-dependent by implication.
HARDWARE_PROFILE_ORDER = ("cpu", "integrated", "low", "balanced", "medium", "high", "max")
_HARDWARE_PROFILE_RANK = {name: rank for rank, name in enumerate(HARDWARE_PROFILE_ORDER)}
CAPABILITY_REGISTRY: dict[str, dict[str, Any]] = {
    "repo.search_summary": {
        "operations": (("local_ai_repo", "search_summaries"),), "minimum_profile": "cpu",
        "backend": "local_model", "authority": "advisory",
        "unavailable_reason": "tasks_disabled",
    },
    "repo.diff_review": {
        "operations": (("local_ai_repo", "review_diff"), ("local_ai_task", "review_diff")), "minimum_profile": "cpu",
        "backend": "local_model", "authority": "advisory",
        "unavailable_reason": "tasks_disabled",
    },
    "repo.solve": {
        "operations": (("local_ai_repo", "solve"),), "minimum_profile": "cpu",
        "backend": "local_model", "authority": "advisory",
        "unavailable_reason": "tasks_disabled",
    },
    "task.semantic_analysis": {
        "operations": (("local_ai_repo", "delegate"),), "minimum_profile": "cpu",
        "backend": "local_model", "authority": "advisory",
        "unavailable_reason": "tasks_disabled",
    },
    "task.advisory_text": {
        "operations": tuple(("local_ai_task", action) for action in (
            "delegate", "explore", "reason", "review", "second_opinion", "continue", "batch"
        )), "minimum_profile": "cpu", "backend": "local_model", "authority": "advisory",
        "advisory_only": True, "unavailable_reason": "tasks_disabled",
    },
    "task.async_submission": {
        "operations": (("local_ai_task", "submit"),), "minimum_profile": "cpu",
        "backend": "local_job_queue", "authority": "queued_advisory",
        "unavailable_reason": "tasks_disabled",
    },
    "task.bounded_assistance": {
        "operations": (("local_ai_task", "assist"),), "minimum_profile": "cpu",
        "backend": "local_model", "authority": "advisory",
        "advisory_only": True,
        "unavailable_reason": "tasks_disabled",
    },
    "task.vision": {
        "operations": (("local_ai_task", "vision"),), "minimum_profile": "cpu",
        "backend": "vision_model", "authority": "advisory", "advisory_only": True,
        "unavailable_reason": "tasks_disabled",
    },
    "task.transcription": {
        "operations": (("local_ai_task", "transcribe"),), "minimum_profile": "cpu",
        "backend": "local_whisper", "authority": "advisory", "advisory_only": True,
        "unavailable_reason": "tasks_disabled",
    },
    "task.code_generation": {
        "operations": tuple(("local_ai_task", action) for action in (
            "complete_code", "scaffold", "speculative_draft"
        )) + (("local_ai_repo", "generate_tests"), ("local_ai_repo", "generate_tests_for_diff")), "minimum_profile": "cpu", "backend": "local_model", "authority": "proposal",
        "unavailable_reason": "tasks_disabled",
    },
    "task.speculative_lint": {
        "operations": (("local_ai_task", "speculative_lint"),),
        "minimum_profile": "cpu", "backend": "local_command", "authority": "local_validation",
        "feature_gate": "speculative_lint", "unavailable_reason": "speculative_lint_disabled",
    },
    "task.automation": {
        "operations": (("local_ai_task", "automation"),), "minimum_profile": "cpu",
        "backend": "browser_automation", "authority": "explicitly_authorized_action",
        "unavailable_reason": "automation_disabled",
    },
    "work.bounded_submission": {
        "operations": (("local_ai_work", "submit"), ("local_ai_work", "continue")), "minimum_profile": "balanced",
        "backend": "local_model", "authority": "bounded_mutation",
        "feature_gate": "bounded_local_work",
        "unavailable_reason": "bounded_local_work_disabled",
    },
}
_CAPABILITY_BY_OPERATION = {
    operation: capability_id
    for capability_id, definition in CAPABILITY_REGISTRY.items()
    for operation in definition["operations"]
}

def capability_minimum_profile(tool: str, action: str) -> str:
    """Return the minimum effective hardware profile for an operation action."""
    capability_id = _CAPABILITY_BY_OPERATION.get((tool, action))
    if capability_id is not None:
        minimum = CAPABILITY_REGISTRY[capability_id].get("minimum_profile")
        return minimum if isinstance(minimum, str) and minimum in _HARDWARE_PROFILE_RANK else "max"
    # Unclassified known operations are cheap by default. Unknown task actions
    # require an explicit policy before they can be exposed.
    if tool == "local_ai_task" and action not in _TASK_ACTIONS:
        return "max"
    return "cpu"


def capability_definition(tool: str, action: str) -> dict[str, Any]:
    """Return the shared policy definition for an operation, if tiered."""
    capability_id = _CAPABILITY_BY_OPERATION.get((tool, action))
    definition = CAPABILITY_REGISTRY.get(capability_id) if capability_id else None
    return deepcopy(definition) if isinstance(definition, dict) else {}


def capability_feature_gate(tool: str, action: str) -> str | None:
    """Return the explicit operator release flag for one capability, if any."""
    gate = capability_definition(tool, action).get("feature_gate")
    return gate if isinstance(gate, str) and gate else None


def capability_profile_available(profile: Any, minimum_profile: str) -> bool:
    """Fail closed for unknown profile names and compare known tier ceilings."""
    if not isinstance(profile, str) or profile not in _HARDWARE_PROFILE_RANK:
        profile = "cpu"
    minimum = minimum_profile if minimum_profile in _HARDWARE_PROFILE_RANK else "max"
    return _HARDWARE_PROFILE_RANK[profile] >= _HARDWARE_PROFILE_RANK[minimum]
_REPO_CONDITIONAL_ROOT_ACTIONS = frozenset({"review_diff", "skeletonize", "preprocess_status"})


_REPO_ACTIONS = (
    "profile", "search", "map", "code_index", "deterministic", "context", "route", "delegate",
    "solve", "review_diff", "impact", "refactor_impact", "resolve_imports", "generate_tests",
    "validate_patch", "audit_dependencies", "ast_outline", "test_matrix", "security_audit",
    "git_status", "repo_state", "verify", "affected_tests", "topology",
    "ast_refactor", "generate_mocks", "split_changes", "synthesize_rules", "code_invariants",
    "generate_dataset", "profile_digest", "callers", "callees", "implementations", "declaration", "dead_code", "secret_scan", "schema_inspect",
    "explain_query", "env_compat", "circular_dependencies", "generate_types", "complexity", "api_spec",
    "dependency_slice", "migration_drift", "package_audit", "structural_search", "context_budget",
    "git_diff", "git_history_search", "hotspots", "generate_tests_for_diff", "cross_repo_contract",
    "reachability_dead_code", "mutation_test", "type_stubs", "skeletonize", "investigate", "diagnose",
    "briefing", "knowledge_query", "batch_replace", "semantic", "intelligence", "pipeline", "preprocess",
    "preprocess_status", "preprocess_refresh", "preprocess_business_logic_refresh", "preprocess_pause", "preprocess_resume", "preprocess_cancel",
    "preprocess_unregister", "call_graph_diff",
    "semantic_diff", "cross_project_graph", "cross_project_symbols", "cross_project_impact",
    "patch", "call_graph", "revert", "find_files", "git_log", "file_info", "source",
)
_TASK_ACTIONS = (
    "delegate", "explore", "reason", "continue", "review", "second_opinion", "assist", "compress", "route", "batch",
    "benchmark", "hardware_benchmark", "evaluation_record", "evaluation_report", "submit", "status", "wait",
    "result", "cancel", "retry", "candidate_create", "candidate_advance", "candidate_promote", "speculative_draft", "vision", "transcribe", "browser",
    "eval_suite", "prompt_eval", "eval_drift", "complete_code", "scaffold", "automation",
)
_RAG_ACTIONS = ("index", "search", "list", "docset_index", "docset_search", "ingest_document", "ingest_diagram")
_COORD_BASE_ACTIONS = ("claim", "renew", "release", "leases", "client_status", "gpu_reservation_status", "gpu_reservation_release", "gpu_reservation_release_authorized", "gpu_capacity_lease_release", "gpu_scheduler_capacity_lease_release")
TASK_FENCE_MUTATION_ACTIONS = frozenset({
    "task_checkpoint", "task_fail", "task_transition", "task_complete",
    "task_rollback", "task_resume", "task_heartbeat", "task_zombie_reap",
    "task_cleanup_worktree",
})
_MEMORY_SCOPE_IDENTITIES = {
    "task": "task_id", "session": "session_id", "clone": "clone_id",
    "worktree": "worktree_id", "branch": "branch",
}
_MEMORY_ACTIONS = ("memory_record", "memory_get", "memory_find", "memory_delete", "memory_promote")
_COORD_ACTIONS = (
    *_COORD_BASE_ACTIONS,
    "laya_decision",
    "task_create", "task_get", "task_checkpoint", "task_rollback", "task_transition", "task_resume", "task_list", "task_budget_increase", "task_repair_session",
    "task_complete", "task_fail", "task_heartbeat", "ask", "answer", "memory_record", "memory_get", "memory_find",
    "memory_promote", "memory_delete", "context_compile",
    "verify_receipt", "verify_completion", "verify_export", "negative_knowledge_preview", "negative_knowledge_record", "negative_knowledge_find", "incident_decision",
    "blackboard_update", "blackboard_get", "blackboard_merge", "blackboard_delete",
    "swarm_dispatch", "swarm_step", "swarm_status", "swarm_list", "swarm_cancel", "worktree_lease",
    "worktree_release", "pubsub_publish", "pubsub_poll", "simulate_merge", "curate_dataset", "task_sync",
    "task_zombie_reap", "task_cleanup_worktree",
    "wait_for_event", "semaphore_acquire", "semaphore_release", "semaphore_status",
    "session_briefing",
    "task_claim", "record_native_receipt",
    "plan_init", "plan_list", "plan_get", "plan_create", "plan_update",
    "plan_task_edit", "plan_task_delete", "plan_validate", "plan_archive",
    "plan_board_view", "plan_bind_task", "plan_reconcile_steering", "plan_catalog", "operations_inventory",
)
_WORK_ACTIONS = ("submit", "status", "wait", "get", "cancel", "continue")
_ARTIFACT_ACTIONS = ("get", "slice", "list", "source")
_ARTIFACT_SCALAR_RANGE_HINT = ("Scalar get/slice accept up to 50000 chars; if MCP text cap is lower, "
                               "follow next_offset and the returned effective_max_chars limit.")
_ADOPTION_TOOL_NAMES = (
    "local_ai_status", "local_ai_repo", "local_ai_task", "local_ai_rag",
    "local_ai_coord", "local_ai_artifact", "local_ai_work", "local_ai_recipe_candidates",
)

_RESPONSE_BUDGET_PROPERTIES = {
    "max_response_tokens": {"type": ["integer", "null"], "minimum": 128, "default": None},
    "response_profile": {
        "type": "string",
        "enum": ["minimal", "compact", "standard", "debug", "delta", "dense"],
        "default": "compact",
    },
    "reuse_key": {"type": "string", "default": ""},
}


def _tool_contract(
    schema_key: str,
    feature_gate: str,
    selector_field: str,
    actions: tuple[str, ...],
    *,
    timeout: str,
    projection: str,
    default_effect: str = "read_only",
    feature_requirements: tuple[str, ...] = (),
    action_requirements: dict[str, tuple[str, ...]] | None = None,
    read_only: tuple[str, ...] = (),
    action_effects: dict[str, str] | None = None,
    required: dict[str, tuple[str, ...]] | None = None,
    non_empty: dict[str, tuple[str, ...]] | None = None,
    allowed: dict[str, tuple[str, ...]] | None = None,
    properties: dict[str, Any] | None = None,
    conditional_properties: dict[str, dict[str, Any]] | None = None,
    selector_required: bool = True,
) -> dict[str, Any]:
    if schema_key == "local_ai_repo":
        required, non_empty = dict(required or {}), dict(non_empty or {})
        for action in actions:
            if action not in _REPO_CONDITIONAL_ROOT_ACTIONS:
                required[action] = tuple(dict.fromkeys((*required.get(action, ()), "root")))
                non_empty[action] = tuple(dict.fromkeys((*non_empty.get(action, ()), "root")))
    return {
        "schema_key": schema_key,
        "feature_gate": feature_gate,
        "feature_requirements": feature_requirements,
        "selector_field": selector_field,
        "selector_required": selector_required,
        "timeout": timeout,
        "projection": projection,
        "properties": {
            **deepcopy(_RESPONSE_BUDGET_PROPERTIES),
            **deepcopy(properties or {}),
        },
        "conditional_properties": deepcopy(conditional_properties or {}),
        "action_order": actions,
        "actions": _action_contracts(
            actions,
            default_effect=default_effect,
            read_only=read_only,
            effects=action_effects,
            requirements=action_requirements,
            required=required,
            non_empty=non_empty,
            allowed=allowed,
        ),
    }


_REPO_MUTATIONS = (
    "batch_replace", "ast_refactor", "preprocess", "preprocess_refresh", "preprocess_business_logic_refresh", "preprocess_pause", "preprocess_resume",
    "preprocess_cancel", "preprocess_unregister", "patch", "revert",
)
_REPO_CONDITIONS: dict[str, tuple[str, ...]] = {
    "batch_replace": ("batch_replacement",),
    "semantic": ("serena",),
    "intelligence": ("has_semantic",),
    "preprocess": ("preprocessing",),
    "preprocess_status": ("preprocessing",),
    "preprocess_refresh": ("preprocessing",),
    "preprocess_business_logic_refresh": ("preprocessing",),
    "preprocess_pause": ("preprocessing",),
    "preprocess_resume": ("preprocessing",),
    "preprocess_cancel": ("preprocessing",),
    "preprocess_unregister": ("preprocessing",),
    "call_graph_diff": ("agent_os",),
    "semantic_diff": ("agent_os",),
    "cross_project_graph": ("agent_os",),
    "cross_project_symbols": ("agent_os",),
    "cross_project_impact": ("agent_os",),
}
ASSIST_PURPOSE_PATTERN = r"^[a-z][a-z0-9_.-]{1,63}(?![\s\S])"
ASSIST_PURPOSE_MIN_LENGTH = 2
ASSIST_PURPOSE_MAX_LENGTH = 64
ASSIST_PURPOSE_FORMAT_HINT = (
    "lowercase slug matching ^[a-z][a-z0-9_.-]{1,63}$ "
    "(2-64 chars, starts with a-z, only a-z/0-9/_ . -, no spaces; e.g. 'summary' or 'summarize_diff')"
)
ASSIST_PURPOSE_DESCRIPTION = (
    "Short lowercase slug describing the requested task "
    "(2-64 chars, ^[a-z][a-z0-9_.-]{1,63}$, no spaces; e.g. 'summary' or 'summarize_diff'); "
    "not a qualification key."
)
_TASK_DELIVERY_ACTIONS = frozenset({
    "delegate", "explore", "reason", "review", "second_opinion", "compress", "route", "batch",
})
_ASSIST_FORBIDDEN_COMMON_FIELDS = (
    "delivery", "latency_budget_ms", "conversation", "profile",
    "task_id", "root", "context", "task", "request_id",
)

_ACTION_SCOPED_FIELDS = {
    "local_ai_status": {},
    "local_ai_rag": {
        "document_languages": frozenset({"index", "docset_index"}),
        "language": frozenset({"search", "docset_search"}),
    },
    "local_ai_artifact": {
        "path": frozenset({"source"}),
        "root": frozenset({"source"}),
        "line_start": frozenset({"source"}),
        "line_end": frozenset({"source"}),
        "expected_file_sha256": frozenset({"source"}),
    },
    "local_ai_task": {
        "execution_budget": EXECUTION_BUDGET_ACTIONS["local_ai_task"],
        "delivery": _TASK_DELIVERY_ACTIONS,
        "latency_budget_ms": _TASK_DELIVERY_ACTIONS,
        "task_kind": frozenset({"assist"}),
        "purpose": frozenset({"assist"}),
        "labels": frozenset({"assist"}),
        "fields": frozenset({"assist"}),
        "task": frozenset(set(_TASK_ACTIONS) - {
            "reason", "second_opinion",
            "assist", "automation", "benchmark", "candidate_advance",
            "candidate_create", "candidate_promote", "complete_code",
            "hardware_benchmark", "prompt_eval", "retry", "scaffold",
            "transcribe", "vision",
        }),
        "path": frozenset(),
        "operation": frozenset({"vision"}),
        "automation": frozenset({"automation"}),
        "approval_receipt": frozenset({"candidate_promote"}),
        "approver": frozenset({"candidate_promote"}),
        "candidate_status": frozenset({"candidate_advance"}),
        "url": frozenset({"browser"}),
        "request_id": frozenset({"submit"}),
        "problem": frozenset({"reason"}),
        "question": frozenset({"second_opinion"}),
        "text": frozenset({"compress", "assist"}),
        "code": frozenset({"review", "code_review"}),
        **{
            name: frozenset({"delegate", "explore", "reason", "review", "second_opinion", "compress", "submit"})
            for name in ("phase", "focus", "preload_profile", "repository_revision")
        },
        "changed_paths": frozenset({"delegate", "explore", "reason", "review", "second_opinion", "compress", "submit"}),
        "include_task_context": frozenset({"delegate", "explore", "continue", "reason", "review", "second_opinion", "submit"}),
    },
    "local_ai_repo": {
        "execution_budget": EXECUTION_BUDGET_ACTIONS["local_ai_repo"],
        "evidence_gaps": frozenset({"solve"}),
        "publish_task_products": frozenset({"solve"}),
        **{
            name: frozenset({"git_history_search", "git_log"})
            for name in ("max_commits", "author", "since", "until")
        },
        "pattern": frozenset({"find_files"}),
        "days": frozenset({"hotspots"}),
        **{
            name: frozenset({"context"})
            for name in (
                "include_diagnostics", "clone_id", "worktree_id", "branch",
                "repository_id", "repository_revision",
            )
        },
        "session_id": frozenset({"context", "solve"}),
        "steps": frozenset({"pipeline"}),
        "edits": frozenset({"batch_replace"}),
        "is_worktree": frozenset({"preprocess"}),
        "parent_root": frozenset({"preprocess"}),
        "path_hints": frozenset({"search", "context"}),
        "source_offset": frozenset({"source"}),
        "expected_file_sha256": frozenset({"source"}),
        "search_mode": frozenset({"search"}),
        "search_snapshot": frozenset({"search"}),
        "limit": frozenset({"search", "code_index", "callers", "callees", "implementations", "hotspots", "call_graph", "find_files", "git_log", "reachability_dead_code", "dead_code", "security_audit", "knowledge_query", "split_changes", "preprocess_status", "api_spec"}),
        "max_results": frozenset({"structural_search"}),
        "offset": frozenset({"search", "code_index", "callers", "callees", "implementations", "find_files", "structural_search", "split_changes", "preprocess_status", "api_spec"}),
        "match_offset": frozenset({"structural_search"}),
        "file_offset": frozenset({"structural_search", "git_status"}),
        "expected_revision": frozenset({"search", "structural_search", "split_changes", "preprocess_status", "api_spec", "git_status"}),
        "current_observed_change_set_id": frozenset({"split_changes"}),
        "continuation_revision": frozenset({"split_changes"}),
        "continuation_token": frozenset({"split_changes"}),
        "directory_hints": frozenset({"context"}),
        "exclude_paths": frozenset({"context"}),
        "force_include_paths": frozenset({"context"}),
        "old_symbol": frozenset({"ast_refactor"}),
        "new_symbol": frozenset({"ast_refactor"}),
        "project_roots": frozenset(REPO_CROSS_PROJECT_ACTIONS),
        "old_code": frozenset({"semantic_diff", "patch"}),
        "new_code": frozenset({"semantic_diff", "patch"}),
        "depth": frozenset({"call_graph", "dependency_slice"}),
        "rev1": frozenset({"git_diff"}),
        "rev2": frozenset({"git_diff"}),
        "base": frozenset({"git_diff", "context", "solve", "split_changes", "affected_tests", "impact", "review_diff"}),
        "head": frozenset({"git_diff", "split_changes"}),
        "start_line": frozenset({"source"}),
        "end_line": frozenset({"source"}),
        "line_start": frozenset({"source"}),
        "line_end": frozenset({"source"}),
        "max_chars": frozenset({"source"}),
        "language": frozenset({"circular_dependencies", "resolve_imports"}),
        "changed_paths": frozenset({"context", "split_changes", "affected_tests", "test_matrix"}),
    },
    "local_ai_coord": {
        "contract": frozenset({"task_create", "task_update"}),
        "attempt_fence": TASK_FENCE_MUTATION_ACTIONS,
        "expected_binding_revision": frozenset({"task_checkpoint", "task_resume", "task_complete", "task_transition"}),
        "client_instance_id": frozenset({"task_claim"}),
        "session_id": TASK_FENCE_MUTATION_ACTIONS | frozenset({
            "task_claim", "task_repair_session", "ask", "context_compile",
            "memory_get", "memory_find", "memory_record", "memory_delete", "memory_promote",
            "session_briefing", "plan_bind_task",
        }),
        "expected_revision": frozenset({"task_checkpoint", "plan_update", "plan_task_edit", "plan_task_delete", "plan_archive", "plan_bind_task", "plan_reconcile_steering"}),
        "scope": frozenset({
            "memory_list", "memory_find", "memory_get", "memory_record", "memory_delete", "memory_promote",
        }),
        "sync_action": frozenset({"task_sync"}),
        "budget": frozenset({"task_budget_increase"}),
        "stream_id": frozenset({"task_sync"}),
        "events": frozenset({"task_sync"}),
        "limit": frozenset({"task_sync", "task_list", "pubsub_poll", "negative_knowledge_find", "plan_list", "plan_board_view", "memory_find", "operations_inventory", "plan_catalog"}),
        "offset": frozenset({"task_list", "plan_list", "plan_board_view", "plan_catalog", "operations_inventory"}),
        "task_offset": frozenset({"plan_validate"}),
        "task_limit": frozenset({"plan_validate"}),
        "after_seq": frozenset({"task_sync", "pubsub_poll"}),
        "receipt": frozenset({"verify_receipt"}),
        "operator_waiver": frozenset({"task_complete"}),
        "since_hash": frozenset({"context_compile"}),
        "format": frozenset({"verify_export", "curate_dataset"}),
        "content": frozenset({"blackboard_update"}),
        "author": frozenset({"blackboard_update", "swarm_dispatch"}),
        "remote_sections": frozenset({"blackboard_merge"}),
        "expected_version": frozenset({"blackboard_update"}),
        "message": frozenset({"pubsub_publish"}),
        "publisher": frozenset({"pubsub_publish"}),
        "topic": frozenset({"pubsub_publish", "pubsub_poll", "wait_for_event"}),
        "after_ts": frozenset({"pubsub_poll"}),
        "goal": frozenset({"swarm_dispatch", "task_update"}),
        "acceptance_criteria": frozenset({"task_update", "plan_reconcile_steering"}),
        "execution_patch": frozenset({"plan_reconcile_steering"}),
        "criteria": frozenset({"task_update"}),
        "kind": frozenset({"memory_record", "memory_find", "memory_list", "operations_inventory"}),
        "inventory_filters": frozenset({"operations_inventory"}),
        "target_paths": frozenset({"swarm_dispatch"}),
        "test_command": frozenset({"swarm_dispatch"}),
        "swarm_id": frozenset({"swarm_step", "swarm_status", "swarm_cancel"}),
        "role": frozenset({"swarm_step"}),
        "swarm_action": frozenset({"swarm_step"}),
        "payload": frozenset({"swarm_step"}),
        "state": frozenset({"swarm_list"}),
        "source_branch": frozenset({"simulate_merge"}),
        "target_branch": frozenset({"simulate_merge"}),
        "worktree_path": frozenset({"worktree_release"}),
        "delete_branch": frozenset({"worktree_release"}),
        "output_path": frozenset({"curate_dataset"}),
        "laya_operation": frozenset({"curate_dataset", "laya_decision"}),
        "min_receipts": frozenset({"curate_dataset"}),
        "command_id": frozenset({"record_native_receipt"}),
        "next_action": frozenset({"task_update"}),
        "blockers": frozenset({"task_update"}),
        "evidence_ids": frozenset({"task_update"}),
        "summary": frozenset({"plan_reconcile_steering"}),
        "result": frozenset(),
        "approver": frozenset(),
        "target_scope": frozenset({"memory_promote"}),
        "target_scope_id": frozenset({"memory_promote"}),
        "record_id": frozenset({"memory_get", "memory_delete", "memory_promote"}),
        "record": frozenset({"negative_knowledge_preview", "negative_knowledge_record"}),
    },
}
OPERATION_CONTRACTS: dict[str, dict[str, Any]] = {
    "local_ai_status": _tool_contract(
        "local_ai_status", "status", "detail", _STATUS_ACTIONS, timeout="quick: 180 seconds by default; configured MCP timeout applies",
        projection="status", read_only=_STATUS_ACTIONS, selector_required=False,
        properties={
            "detail": {"type": "string", "default": "brief"},
            "extra_fields": {"type": "array", "items": {"type": "string"}},
        },
    ),
    "local_ai_repo": _tool_contract(
        "local_ai_repo", "repo", "action", _REPO_ACTIONS, timeout="action-specific: search max 120s, other quick 180s, context 600s, model 1800s, long 2400s",
        projection="repository result", action_requirements=_REPO_CONDITIONS,
        required={
            "revert": ("path",),
            "patch": ("path", "old_code", "new_code"),
            "call_graph": ("query",),
            "ast_outline": ("path",),
            "profile_digest": ("path",),
            "generate_types": ("path",),
            "declaration": ("query",),
            "ast_refactor": ("old_symbol", "new_symbol"),
            "context": ("query",),
            "knowledge_query": ("root", "query"),
            "solve": ("task",),
            "delegate": ("task",),
            "diagnose": ("query",),
            "resolve_imports": ("query",),
            "validate_patch": ("query",),
            "generate_mocks": ("query", "path"),
            "generate_dataset": ("query",),
            "explain_query": ("query",),
            "dependency_slice": ("query",),
            "structural_search": ("query",),
            "source": ("root", "path"),
            "pipeline": ("root", "steps"),
            "batch_replace": ("edits",),
            **{action: ("root",) for action in PREPROCESS_LIFECYCLE_ACTIONS},
            **{action: ("root",) for action in REPO_COHORT_ROOT_ACTIONS if action not in REPO_RELATION_ACTIONS},
            **{action: ("root", "query") for action in REPO_RELATION_ACTIONS},
            "semantic_diff": ("root", "old_code", "new_code"),
            "cross_project_impact": ("root", "query"),
            # git_history_search allows query to be empty for full commit log
            "cross_repo_contract": ("path",),
            "route": ("path",),
            "refactor_impact": ("path",),
            "type_stubs": ("path",),
        },
        non_empty={
            "patch": ("path",),
            "call_graph": ("query",),
            "ast_outline": ("path",),
            "profile_digest": ("path",),
            "generate_types": ("path",),
            "declaration": ("query",),
            "ast_refactor": ("old_symbol", "new_symbol"),
            "context": ("query",),
            "knowledge_query": ("root", "query"),
            "solve": ("task",),
            "delegate": ("task",),
            "diagnose": ("query",),
            "resolve_imports": ("query",),
            "validate_patch": ("query",),
            "generate_mocks": ("query", "path"),
            "generate_dataset": ("query",),
            "explain_query": ("query",),
            "dependency_slice": ("query",),
            "structural_search": ("query",),
            "source": ("root", "path"),
            "batch_replace": ("edits",),
            "pipeline": ("root", "steps"),
            **{action: ("root",) for action in PREPROCESS_LIFECYCLE_ACTIONS},
            **{action: ("root",) for action in REPO_COHORT_ROOT_ACTIONS if action not in REPO_RELATION_ACTIONS},
            **{action: ("root", "query") for action in REPO_RELATION_ACTIONS},
            "cross_project_impact": ("root", "query"),
            "git_history_search": ("query",),
            "cross_repo_contract": ("path",),
            "route": ("path",),
            "refactor_impact": ("path",),
            "type_stubs": ("path",),
        },
        allowed={
            "git_history_search": (
                "root", "query", "max_commits", "author", "since", "until", "path",
            ),
            "knowledge_query": ("root", "query", "limit"),
            "hotspots": ("root", "days", "limit"),
            "security_audit": ("root", "limit"),
            "ast_outline": ("root", "path"),
            "affected_tests": ("root", "path", "changed_paths", "base"),
            "code_invariants": ("root", "path"),
            "profile_digest": ("root", "path", "max_tokens"),
            "schema_inspect": ("root", "path"),
            "generate_types": ("root", "path"),
            "complexity": ("root", "path", "max_tokens", "include_tests"),
            "declaration": ("root", "query", "path"),
            "patch": ("root", "path", "old_code", "new_code"),
            "batch_replace": ("root", "edits", "dry_run", "owner", "lease_id"),
            "pipeline": ("root", "steps"),
            **{action: ("root",) for action in PREPROCESS_LIFECYCLE_ACTIONS if action != "preprocess"},
            "preprocess": ("root", "is_worktree", "parent_root"),
            "preprocess_status": ("root", "mode", "limit", "offset", "expected_revision"),
            **{action: ("root",) for action in REPO_ROOT_ONLY_ACTIONS},
            "verify": ("root", "evidence"),
            "impact": ("root", "base", "staged"),
            "review_diff": ("root", "base", "staged", "task", "diff", "path", "mode", "max_tokens"),
            "dead_code": ("root", "limit"),
            "context_budget": ("root", "path", "max_tokens"),
            "reachability_dead_code": ("root", "path", "limit"),
            "call_graph_diff": ("root", "diff"),
            "semantic_diff": ("root", "old_code", "new_code"),
            "cross_project_graph": ("root", "project_roots"),
            "test_matrix": ("root", "changed_paths"),
            "callers": ("root", "query", "limit", "offset"),
            "callees": ("root", "query", "limit", "offset"),
            "implementations": ("root", "query", "path", "limit", "offset"),
            "call_graph": ("root", "query", "path", "limit", "depth"),
            "ast_refactor": ("root", "path", "old_symbol", "new_symbol", "staged"),
            "context": ("root", "query", "workspace", "mode", "max_tokens", "token_budget", "task_id", "session_id", "phase", "focus", "preload_profile", "repository_revision", "changed_paths", "base", "staged", "guarded", "since_hash", "approval", "override_reason", "clone_id", "worktree_id", "branch", "repository_id", "include_diagnostics", "path_hints", "directory_hints", "exclude_paths", "force_include_paths"),
            "solve": ("root", "task", "workspace", "mode", "max_tokens", "base", "staged", "task_id", "session_id", "evidence_gaps", "publish_task_products"),
            "delegate": ("root", "task", "workspace", "profile", "max_tokens"),
            "investigate": ("root", "query", "path", "include_code"),
            "secret_scan": ("root", "path", "staged"),
            "diagnose": ("root", "query"),
            "search": ("root", "query", "path", "include_code", "path_hints", "limit", "offset", "summarize_results", "search_mode", "search_snapshot", "expected_revision"),
            "code_index": ("root", "query", "limit", "offset", "include_code"),
            "semantic": ("root", "query", "path", "relation"),
            "intelligence": ("root", "query", "path", "relation"),
            "deterministic": ("root", "query"),
            "route": ("root", "query", "path"),
            "refactor_impact": ("root", "query", "path"),
            "resolve_imports": ("root", "query", "language", "extra_fields"),
            "generate_tests": ("root", "query", "path", "template_only"),
            "validate_patch": ("root", "query"),
            "generate_mocks": ("root", "query", "path"),
            "cross_project_symbols": ("root", "query", "project_roots"),
            "cross_project_impact": ("root", "query", "project_roots"),
            "generate_dataset": ("root", "query", "max_tokens", "relation"),
            "explain_query": ("root", "query", "path"),
            "api_spec": ("root", "query", "limit", "offset", "expected_revision"),
            "dependency_slice": ("root", "query", "path", "depth", "max_tokens"),
            "structural_search": ("root", "query", "path", "max_results", "offset", "match_offset", "file_offset", "expected_revision"),
            "migration_drift": ("root", "path"),
            "package_audit": ("root", "path"),
            "git_diff": ("root", "path", "staged", "max_tokens", "rev1", "rev2", "base", "head"),
            "file_info": ("root", "path"),
            "source": ("root", "path", "query", "line_start", "line_end", "start_line", "end_line", "max_chars", "source_offset", "expected_file_sha256"),
            "git_status": ("root", "path", "file_offset", "expected_revision"),
            "revert": ("root", "path"),
            "find_files": ("root", "pattern", "limit", "offset"),
            "git_log": ("root", "query", "max_commits", "author", "since", "until", "path", "limit"),
            "mutation_test": ("root", "path", "diff"),
            "type_stubs": ("root", "path"),
            "split_changes": ("root", "mode", "limit", "offset", "base", "head", "task_id", "expected_revision", "current_observed_change_set_id", "continuation_revision", "continuation_token", "changed_paths"),
            "generate_tests_for_diff": ("root", "diff", "path"),
            "cross_repo_contract": ("root", "path"),
            "circular_dependencies": ("root", "language"),
            "skeletonize": ("root", "query", "path"),
        },
        action_effects={name: "repository_state" for name in _REPO_MUTATIONS},
        read_only=tuple(name for name in _REPO_ACTIONS if name not in _REPO_MUTATIONS),
        properties={
            "action": {"type": "string"},
            "workspace": {"type": "string", "default": ""},
            "root": {"type": "string"},
            "query": {"type": "string", "default": ""},
            "max_commits": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            "author": {"type": "string", "maxLength": 256, "default": "", "pattern": r"^[^\x00-\x1F\x7F]*$"},
            "since": {
                "type": "string", "maxLength": 64, "default": "",
                "pattern": r"^(?:\d{4}-\d{2}-\d{2}|\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2}))?$",
            },
            "until": {
                "type": "string", "maxLength": 64, "default": "",
                "pattern": r"^(?:\d{4}-\d{2}-\d{2}|\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2}))?$",
            },
            "old_symbol": {"type": "string", "maxLength": 512},
            "new_symbol": {"type": "string", "maxLength": 512},
            "base": {"type": "string", "default": "HEAD", "maxLength": 512},
            "head": {"type": "string", "default": "", "maxLength": 512},
            "start_line": {"type": "integer", "minimum": 1, "default": 1},
            "end_line": {"type": "integer", "minimum": 0, "default": 0},
            "line_start": {"type": "integer", "minimum": 1, "default": 1},
            "source_offset": {"type": "integer", "minimum": 0, "maximum": 4194304, "default": 0,
                              "description": "Use next_offset with the original line range and file hash."},
            "expected_file_sha256": {"type": "string", "maxLength": 64, "default": ""},
            "line_end": {"type": "integer", "minimum": 0, "default": 0},
            "max_chars": {"type": "integer", "minimum": 1, "maximum": 50000, "default": 4000},
            "old_code": {"type": ["string", "null"], "default": None, "maxLength": 1_048_576},
            "new_code": {"type": ["string", "null"], "default": None, "maxLength": 1_048_576},
            "rev1": {"type": ["string", "null"], "default": None, "maxLength": 512},
            "rev2": {"type": ["string", "null"], "default": None, "maxLength": 512},
            "path": {"type": "string", "maxLength": 4096, "default": ""},
            "task": {"type": "string", "default": ""},
            "task_id": {"type": "string", "default": ""},
            "evidence_gaps": EVIDENCE_GAPS_SCHEMA,
            "publish_task_products": {"type": ["boolean", "null"], "default": None,
                "description": "Optionally persist named source excerpts as reusable task products. Omitted by default."},
            "include_code": {"type": "boolean", "default": False},
            "search_snapshot": {"type": "boolean", "default": False, "description": "Start a bounded immutable search snapshot at offset 0. Continue with expected_revision=search_revision. Snapshots expire after 120 seconds or earlier eviction."},
            "search_mode": {
                "type": "string", "enum": ["lexical", "rag", "hybrid"],
                "description": "Omitted agent mode uses hybrid for natural-language queries and lexical for exact identifiers; lexical searches current source text, hybrid fuses bounded lexical and semantic candidates without an exact mixed total, and rag searches semantic candidates",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE, "default": 24},
            "max_results": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 30},
            "days": {"type": "integer", "minimum": 1, "maximum": 3650, "default": 30},
            "depth": {"type": "integer", "minimum": 1, "maximum": 5},
            "offset": {"type": "integer", "minimum": 0, "maximum": MAX_PAGE_WINDOW - 1, "default": 0},
            "match_offset": {"type": "integer", "minimum": 0, "maximum": 100_000, "default": 0},
            "file_offset": {"type": ["integer", "null"], "minimum": 0, "maximum": 100_000, "default": None},
            "expected_revision": {"type": ["string", "null"], "minLength": 64, "maxLength": 64,
                                  "pattern": "^[0-9a-f]{64}$", "default": None},
            "current_observed_change_set_id": {"type": ["string", "null"], "minLength": 64, "maxLength": 64,
                                                "pattern": "^[0-9a-f]{64}$", "default": None},
            "continuation_revision": {"type": ["string", "null"], "minLength": 64, "maxLength": 64,
                                       "pattern": "^[0-9a-f]{64}$", "default": None},
            "continuation_token": {"type": ["string", "null"], "minLength": 32, "maxLength": 128,
                                   "default": None},
            "include_diagnostics": {"type": "boolean", "default": False},
            **{name: {"type": "string", "default": ""} for name in (
                "clone_id", "worktree_id", "branch", "repository_id", "session_id", "repository_revision",
            )},
            "steps": {"type": "array", "items": {"type": "object"}},
            "is_worktree": {"type": "boolean", "default": False},
            "parent_root": {"type": "string", "default": ""},
            "project_roots": {"type": "array", "minItems": 1, "maxItems": 128, "uniqueItems": True,
                              "items": {"type": "string", "minLength": 1},
                              "description": "Explicit absolute project roots: unique, including root. Omit for only root."},
            "path_hints": {
                "type": "array",
                "maxItems": 64,
                "items": {
                    "type": "object",
                    "required": ["path", "purpose", "scope"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 1024},
                        "purpose": {"type": "string", "minLength": 1},
                        "scope": {"type": "string", "minLength": 1},
                        "evidence_id": {"type": "string"},
                        "provenance": {"type": "string"},
                        "repository_revision": {"type": "string"},
                        "config_digest": {"type": "string"},
                        "expires_at": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
            },
            **{
                name: {
                    "type": "array",
                    "maxItems": 64,
                    "items": {"type": "string", "minLength": 1},
                }
                for name in ("directory_hints", "exclude_paths", "force_include_paths")
            },
            "include_tests": {"type": "boolean", "default": False},
            "template_only": {"type": "boolean", "default": False,
                              "description": "Generate a deterministic test scaffold without invoking a model."},
            "phase": {"type": "string", "default": ""},
            "focus": {"type": "array", "items": {"type": "string"}},
            "preload_profile": {"type": "string", "default": ""},
            "guarded": {"type": "boolean", "default": False},
            "changed_paths": {"type": "array", "items": {"type": "string"}},
            "since_hash": {"type": "string", "default": ""},
            "approval": {"type": ["boolean", "string"], "default": ""},
            "override_reason": {"type": "string", "default": ""},
            "staged": {"type": "boolean", "default": False},
            "mode": {"type": "string", "enum": ["adaptive", "fast", "all_projects", "vector_coverage", "ast", *SPLIT_CHANGE_MODES]},
            "language": {"type": "string", "default": "auto"},
            "relation": {"type": "string", "default": ""},
            "max_tokens": {"type": "integer", "default": 0},
            "token_budget": {"type": "integer", "default": 0},
            "diff": {"type": "string", "default": ""},
            "name": {"type": "string", "default": ""},
            "text": {"type": "string", "default": ""},
            "evidence": {"type": "array", "items": {"type": "object"}},
            "session_id": {"type": "string", "default": ""},
            "clone_id": {"type": "string", "default": ""},
            "worktree_id": {"type": "string", "default": ""},
            "branch": {"type": "string", "default": ""},
            "repository_id": {"type": "string", "default": ""},
            "repository_revision": {"type": "string", "default": ""},
            "use_cascade": {"type": "boolean"},
            "smart_review": {"type": "boolean"},
            "verify_tests": {"type": "boolean"},
            "pattern": {"type": "string", "default": "*"},
            "extra_fields": {"type": "array", "items": {"type": "string"}},
            "summarize_results": {"type": "boolean", "default": False},
        },
        conditional_properties={
            "subagents": {"profile": {"type": "string", "default": ""}},
            "batch_replacement": {
                "dry_run": {"type": "boolean", "default": False},
                "edits": {
                    "type": "array", "minItems": 1,
                    "description": "Batch replacement operations: exact path, old, new (empty new deletes), optional expected_sha256. Only these canonical keys are accepted.",
                    "items": {
                        "type": "object", "required": ["path", "old", "new"], "additionalProperties": False,
                        "properties": {
                            "path": {"type": "string", "minLength": 1, "description": "Path inside root."},
                            "old": {"type": "string", "minLength": 1, "description": "Unique exact existing text."},
                            "new": {"type": "string", "description": "Replacement text; empty deletes."},
                            "expected_sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$", "description": "Optional current file digest."},
                        },
                    },
                },
                "owner": {"type": "string"},
                "lease_id": {"type": "string"},
            },
        },
    ),
    "local_ai_task": _tool_contract(
        "local_ai_task", "task_tool_available", "action", _TASK_ACTIONS, timeout="model 1800 seconds or long 2400 seconds; HubClient cap applies",
        projection="semantic result", default_effect="local_model_execution",
        action_requirements={"vision": ("vision",)},
        read_only=("status", "wait", "result", "evaluation_report", "prompt_eval"),
        required={
            "assist": ("task_kind", "purpose", "text"),
            "reason": ("problem",),
            "review": ("code",),
            "submit": ("task",),
            "retry": ("root", "job_id"),
            "automation": ("root", "task_id", "automation"),
            "candidate_create": ("candidate_data",),
            "candidate_advance": ("candidate", "candidate_status"),
            "candidate_promote": ("candidate", "approval_receipt"),
        },
        non_empty={
            "assist": ("task_kind", "purpose", "text"),
            "reason": ("problem",),
            "review": ("code",),
            "submit": ("task",),
            "retry": ("root", "job_id"),
            "automation": ("root", "task_id"),
            "candidate_advance": ("candidate", "candidate_status"),
            "candidate_promote": ("candidate",),
        },
        action_effects={
            "submit": "durable_job", "cancel": "durable_job", "retry": "durable_job", "candidate_create": "candidate_store",
            "candidate_advance": "candidate_store", "candidate_promote": "candidate_store", "evaluation_record": "evaluation_store",
            "browser": "browser_capture",
            "automation": "browser_desktop_mutation",
        },
        allowed={
            "assist": ("task_kind", "purpose", "text", "labels", "fields", "language", "max_tokens", "model"),
            "route": ("task", "context", "delivery", "latency_budget_ms"),
            "benchmark": (),
            "retry": ("root", "job_id"),
            "submit": (
                "job_action", "task", "context", "candidate", "complexity", "max_tokens",
                "tasks", "profile", "model", "root", "workspace", "timeout_seconds", "request_id", "changed_paths",
                "task_id", "phase", "focus", "preload_profile", "repository_revision",
                "include_task_context",
            ),
            "automation": ("root", "task_id", "automation"),
            "candidate_create": ("candidate_data",),
            "candidate_advance": ("candidate", "candidate_status"),
            "candidate_promote": ("candidate", "approval_receipt", "approver"),
            "hardware_benchmark": ("model", "prompt", "max_tokens", "context_tokens"),
            "speculative_draft": ("task", "candidate", "context", "root", "model", "max_tokens", "use_cascade", "smart_review", "verify_tests"),
            "vision": (
                "prompt", "candidate", "model", "image_artifact_id", "screenshot_artifact_id",
                "baseline_screenshot_artifact_id", "bundle_artifact_id", "dom_artifact_id",
                "accessibility_artifact_id", "computed_styles_artifact_id", "runtime_artifact_id",
                "network_artifact_id", "source", "cloud_fallback", "root", "dom", "accessibility",
                "computed_styles", "runtime", "viewport", "page", "bundle", "json_schema", "operation",
            ),
            "eval_drift": ("task", "model"),
            "complete_code": ("prompt", "candidate", "language", "max_tokens", "model"),
            "scaffold": ("prompt", "context", "language", "max_tokens", "model"),
            "transcribe": ("candidate", "model", "language"),
            "eval_suite": ("task", "model", "cases"),
            "prompt_eval": ("prompt", "candidate_data"),
        },
        properties={
            "automation": AUTOMATION_REQUEST_SCHEMA,
            "action": {"type": "string"},
            "task_kind": {"type": "string", "enum": ["classify", "extract", "summarize"]},
            "purpose": {
                "type": "string",
                "minLength": ASSIST_PURPOSE_MIN_LENGTH,
                "maxLength": ASSIST_PURPOSE_MAX_LENGTH,
                "description": f"{ASSIST_PURPOSE_DESCRIPTION} {ASSIST_PURPOSE_HINT}",
            },
            "labels": {
                "type": "array", "items": {"type": "string"}, "maxItems": 12,
                "description": "For assist task_kind='classify': 2-12 unique labels matching ^[A-Za-z0-9_.-]{1,64}$; omit for summarize/extract.",
            },
            "fields": {
                "type": "object", "maxProperties": 8,
                "additionalProperties": {"type": "string", "enum": ["string", "integer", "number", "boolean"]},
                "description": "For assist task_kind='extract': 1-8 typed fields ({name: string|integer|number|boolean}); omit for summarize/classify.",
            },
            "url": {"type": "string", "maxLength": 4096, "description": "Loopback HTTP(S) URL for bounded DOM and screenshot capture in the shared daemon."},
            "delivery": {
                "type": "string", "enum": ["sync", "async", "auto"], "default": "sync",
                "description": "Delivery mode ('sync', 'async', or 'auto'). Omit for actions that do not accept delivery (e.g. assist, submit, status).",
            },
            "phase": {"type": "string", "default": ""},
            "focus": {"type": "array", "items": {"type": "string"}},
            "preload_profile": {"type": "string", "default": ""},
            "repository_revision": {"type": "string", "default": ""},
            "include_task_context": {"type": "boolean", "default": False,
                                     "description": "Compile task-scoped context for this model call. Requires task_id."},
            "use_cascade": {"type": "boolean"},
            "smart_review": {"type": "boolean"},
            "verify_tests": {"type": "boolean"},
            "changed_paths": {"type": "array", "items": {"type": "string"}},
            **{name: {"type": "string", "default": ""} for name in (
                "task", "context", "root", "conversation_id", "prompt", "model", "candidate", "code", "question", "text",
                "image_artifact_id", "screenshot_artifact_id", "baseline_screenshot_artifact_id", "bundle_artifact_id", "dom_artifact_id",
                "accessibility_artifact_id", "computed_styles_artifact_id", "runtime_artifact_id",
                "network_artifact_id", "source", "job_id", "evaluation_task_id", "evaluation_cohort",
                "workspace", "approver", "task_id", "language", "request_id",
            )},
            # Match Python str.strip() at dispatch, including Unicode blanks,
            # without a client-dependent regex whitespace class or empty default.
            "problem": {"type": "string", "minLength": 1,
                        "pattern": r"[^\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]",
                        "description": "Supply the explicit non-blank reasoning problem; use context for concise evidence."},
            "complexity": {"type": "string", "default": "auto"},
            "job_action": {
                "type": "string", "default": "reason",
                "description": "Operation to run for action=submit; submit itself is asynchronous.",
            },
            "max_tokens": {"type": "integer", "default": 0},
            "context_tokens": {"type": "integer", "minimum": 4096, "maximum": 262144,
                               "anyOf": [{"maximum": 32768}, {"enum": [65536, 131072, 262144]}],
                               "description": "Above 32768 requires the exact configured, admitted fixed native model and context."},
            "evaluation_days": {"type": "integer", "default": 30},
            "latency_budget_ms": {
                "type": "number", "default": 0,
                "description": "Latency budget in ms for delivery='auto' (0 disables).",
            },
            "timeout_seconds": {"type": "number", "default": 90},
            "evaluation_duration_ms": {"type": "number", "default": 0},
            "conversation": {"type": "boolean", "default": False},
            "cloud_fallback": {"type": "boolean", "default": False},
            "quality_pass": {"type": ["boolean", "null"]},
            "test_pass": {"type": ["boolean", "null"]},
            **{name: {"type": ["string", "object"]} for name in (
                "dom", "accessibility", "computed_styles", "runtime", "bundle",
            )},
            "viewport": {"type": "object"},
            "page": {"type": "object"},
            "candidate_data": {"type": "object"},
            "candidate_status": {
                "type": "string",
                "enum": ["candidate", "replay_passed", "shadow_passed", "canary_passed", "approved", "rolled_back", "rejected"],
                "description": "Record the next learning lifecycle stage. State progression is not evaluation proof or promotion approval.",
            },
            "approval_receipt": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "domain", "action", "store_scope", "candidate_id", "baseline_version",
                    "candidate_version", "candidate_sha256", "reviewer_id", "issued_at",
                    "expires_at", "signature",
                ],
                "properties": {
                    "domain": {"type": "string", "const": "local-ai-hub.learning-promotion.v1"},
                    "action": {"type": "string", "const": "promote"},
                    **{name: {"type": "string", "pattern": "^[0-9a-f]{64}$"} for name in ("store_scope", "candidate_sha256")},
                    **{name: {"type": "string", "minLength": 1} for name in ("candidate_id", "baseline_version", "candidate_version")},
                    "reviewer_id": {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"},
                    "issued_at": {"type": "integer", "minimum": 0},
                    "expires_at": {"type": "integer", "minimum": 1},
                    "signature": {"type": "string", "minLength": 88, "maxLength": 88},
                },
                "description": "Ed25519 approval from a configured learning reviewer, bound to the current approved snapshot, local store, and validity window.",
            },
            "json_schema": {"type": "object"},
            "operation": {
                "type": "string",
                "enum": ["fix", "review", "describe"],
                "description": "Vision request intent; selects whether repository context is requested.",
            },
            "tasks": {"type": "array", "items": {"type": "object"}},
            "cases": {
                "type": "array",
                "minItems": 1,
                "maxItems": 32,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "id": {"type": "string", "maxLength": 120},
                        "input": {"type": "string", "maxLength": 4000},
                        "expected": {"type": "string", "maxLength": 2000},
                        "max_words": {"type": "integer", "minimum": 1, "maximum": 1000},
                        "include_response_text": {"type": "boolean"},
                        "allowed_citations": {
                            "type": "array", "minItems": 1, "maxItems": 32,
                            "items": {"type": "string", "minLength": 1, "maxLength": 512, "pattern": r"^\[[^\[\]\r\n]+:\d+-\d+\]$"},
                        },
                        "required_citations": {
                            "type": "array", "minItems": 1, "maxItems": 32,
                            "items": {"type": "string", "minLength": 1, "maxLength": 512, "pattern": r"^\[[^\[\]\r\n]+:\d+-\d+\]$"},
                        },
                        "forbidden_phrases": {
                            "type": "array", "minItems": 1, "maxItems": 32,
                            "items": {"type": "string", "minLength": 1, "maxLength": 512},
                        },
                    },
                },
            },
            "format": {"type": ["string", "object"]},
            "extra_fields": {"type": "array", "items": {"type": "string"}},
        },
        conditional_properties={
            "subagents": {"profile": {"type": "string", "default": ""}},
        },
    ),
    "local_ai_rag": _tool_contract(
        "local_ai_rag", "rag", "action", _RAG_ACTIONS, timeout="action-specific MCP timeout; HubClient cap applies",
        projection="retrieval result", read_only=("search", "list", "docset_search"),
        action_effects={
            "index": "index_store", "docset_index": "index_store", "ingest_document": "index_store",
            "ingest_diagram": "index_store",
        },
        required={
            "index": ("root",),
            "search": ("root", "query"),
            "docset_index": ("root", "workspace"),
            "docset_search": ("workspace", "query"),
            "ingest_document": ("root", "content"),
            "ingest_diagram": ("root", "image_path"),
        },
        non_empty={
            "index": ("root",),
            "search": ("root", "query"),
            "docset_index": ("root", "workspace"),
            "docset_search": ("workspace", "query"),
            "ingest_document": ("root", "content"),
            "ingest_diagram": ("root", "image_path"),
        },
        allowed={
            "index": ("root", "workspace", "document_languages"),
            "search": ("root", "workspace", "query", "top_k", "language"),
            "docset_index": ("workspace", "root", "document_languages"),
            "docset_search": ("workspace", "query", "top_k", "language"),
            "list": ("limit", "offset"),
            "ingest_document": ("root", "workspace", "content", "title", "metadata"),
            "ingest_diagram": ("root", "workspace", "image_path", "caption", "metadata"),
        },
        properties={
            "action": {"type": "string"},
            "query": {"type": "string", "default": ""},
            "root": {"type": "string", "description": "Explicit absolute authorized repository root required for index, search, docset_index, ingest_document and ingest_diagram; never inferred from adapter cwd."},
            "top_k": {"type": "integer", "default": 6},
            "limit": {
                "type": "integer", "minimum": 1,
                "maximum": RAG_WORKSPACE_MAX_LIMIT,
                "default": RAG_WORKSPACE_DEFAULT_LIMIT,
            },
            "offset": {
                "type": "integer", "minimum": 0,
                "maximum": RAG_WORKSPACE_MAX_OFFSET, "default": 0,
            },
            "workspace": {"type": "string", "default": ""},
            "content": {"type": "string", "default": ""},
            "title": {"type": "string", "default": ""},
            "metadata": {"type": "object"},
            "document_languages": {
                "type": "object", "maxProperties": 4096,
                "propertyNames": {"type": "string", "minLength": 1, "maxLength": 4096},
                "additionalProperties": {
                    "type": ["string", "null"], "maxLength": 64,
                    "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$",
                    "not": {"enum": ["*", "auto", "default", "unknown", "unspecified", "none"]},
                },
            },
            "language": {
                "type": "string", "minLength": 1, "maxLength": 64,
                "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$",
                "not": {"enum": ["*", "auto", "default", "unknown", "unspecified", "none"]},
            },
            "image_path": {"type": "string", "default": ""},
            "caption": {"type": "string", "default": ""},
            "extra_fields": {"type": "array", "items": {"type": "string"}},
        },
    ),
    "local_ai_coord": _tool_contract(
        "local_ai_coord", "coord", "action", _COORD_ACTIONS, timeout="action-specific coordination budget; HubClient cap applies",
        projection="coordination result", default_effect="coordination_state", read_only=(
            "gpu_reservation_status",
            "leases", "client_status", "task_get", "task_list", "memory_get", "memory_find",
            "blackboard_get", "swarm_status", "swarm_list", "pubsub_poll", "verify_export", "context_compile",
            "wait_for_event", "semaphore_status", "session_briefing",
            "plan_list", "plan_get", "plan_validate", "plan_board_view", "plan_catalog", "operations_inventory",
        ),
        action_requirements={
            **{name: ("agent_os",) for name in _COORD_ACTIONS[len(_COORD_BASE_ACTIONS):]},
            "laya_decision": ("laya_enabled",),
        },
        allowed={
            "ask": ("root", "session_id", "question_id", "question", "task_id"),
            "task_budget_increase": ("root", "task_id", "reason", "budget"),
            "task_resume": (
                "root", "task_id", "idempotency_key", "expected_binding", "expected_root", "expected_criteria",
                "session_id", "attempt_fence", "expected_binding_revision",
            ),
            "answer": ("root", "question_id", "answer", "task_id"),
            "task_cleanup_worktree": ("root", "task_id", "session_id", "attempt_fence"),
            "task_zombie_reap": ("root", "task_id", "session_id", "attempt_fence"),
            "context_compile": (
                "root", "task_id", "since_hash", "max_tokens", "paths", "include_diagnostics",
                "clone_id", "worktree_id", "branch", "repository_id", "session_id",
                "repository_revision", "phase", "focus", "preload_profile",
            ),
            "verify_receipt": ("root", "receipt"),
            "verify_completion": ("root", "task_id", "repository_revision"),
            "verify_export": ("root", "task_id", "format"),
            "swarm_dispatch": ("root", "goal", "target_paths", "test_command", "author"),
            "swarm_step": ("root", "swarm_id", "role", "swarm_action", "payload"),
            "swarm_status": ("root", "swarm_id"),
            "swarm_list": ("root", "state"),
            "swarm_cancel": ("root", "swarm_id", "reason"),
            "worktree_lease": ("root", "branch"),
            "worktree_release": ("root", "worktree_path", "worktree_id", "delete_branch", "branch"),
            "simulate_merge": ("root", "source_branch", "target_branch"),
            "curate_dataset": ("root", "output_path", "min_receipts", "format", "laya_operation"),
            "laya_decision": ("root", "laya_operation"),
            "negative_knowledge_preview": ("root", "record"),
            "negative_knowledge_record": ("root", "record"),
            "negative_knowledge_find": ("root", "query", "limit"),
            "incident_decision": ("root", "fingerprint", "state_revision"),
            "task_sync": ("root", "sync_action", "stream_id", "after_seq", "limit", "events"),
            "blackboard_update": ("root", "task_id", "board_id", "section", "content", "author", "expected_version"),
            "blackboard_get": ("root", "task_id", "board_id", "section"),
            "blackboard_merge": ("root", "task_id", "board_id", "remote_sections"),
            "blackboard_delete": ("root", "task_id", "board_id", "section"),
            "pubsub_publish": ("root", "topic", "message", "publisher"),
            "pubsub_poll": ("root", "topic", "after_seq", "limit", "after_ts"),
            "wait_for_event": ("root", "topic", "timeout", "filter_payload"),
            "semaphore_acquire": ("root", "name", "capacity", "timeout", "ttl_seconds", "purpose", "owner"),
            "semaphore_release": ("root", "name", "lease_id", "owner"),
            "semaphore_status": ("root", "name"),
            "session_briefing": ("root", "session_id", "include"),
            "task_claim": ("root", "task_id", "owner", "session_id", "client_instance_id"),
            "client_status": ("root",),
            "gpu_reservation_status": (),
            "gpu_reservation_release": ("generation", "consent", "audit_reason"),
            "gpu_reservation_release_authorized": ("consent", "audit_reason"),
            "gpu_capacity_lease_release": ("lease_id", "owner", "generation", "consent", "audit_reason"),
            "gpu_scheduler_capacity_lease_release": ("lease_id", "owner", "generation", "consent", "audit_reason"),
            "task_create": ("root", "task_id", "contract"),
            "task_checkpoint": (
                "root", "task_id", "checkpoint", "expected_revision", "idempotency_key",
                "expected_binding", "expected_root", "expected_criteria", "session_id", "attempt_fence", "expected_binding_revision",
            ),
            "task_update": ("root", "task_id", "checkpoint", "contract", "goal", "acceptance_criteria", "criteria"),
            "memory_list": ("root", "scope", "query", "limit", "kind"),
            "memory_get": ("root", "scope", "record_id", "task_id", "session_id", "clone_id", "worktree_id", "branch"),
            "memory_find": ("root", "scope", "query", "limit", "kind", "key", "status", "task_id", "session_id", "clone_id", "worktree_id", "branch"),
            "memory_record": ("root", "scope", "key", "value", "kind", "status", "confidence", "ttl_seconds", "task_id", "session_id", "clone_id", "worktree_id", "branch", "contradicts_record_id", "supersedes_record_id"),
            "memory_delete": ("root", "scope", "record_id", "task_id", "session_id", "clone_id", "worktree_id", "branch"),
            "memory_promote": ("root", "scope", "record_id", "target_scope", "target_scope_id", "task_id", "session_id", "clone_id", "worktree_id", "branch"),
            "task_fail": ("root", "task_id", "reason", "session_id", "attempt_fence"),
            "task_list": ("root", "query", "status", "owner", "limit", "offset", "include_stale"),
            "record_native_receipt": ("root", "task_id", "criterion", "command_id"),
            "plan_init": ("root",),
            "plan_list": ("root", "query", "lifecycle", "limit", "offset"),
            "plan_get": ("root", "plan_id"),
            "plan_create": ("root", "plan_id", "title", "description", "lifecycle", "default_target_ref", "spec_refs", "tasks", "accountable_role", "owner", "idempotency_key"),
            "plan_update": ("root", "plan_id", "expected_revision", "title", "description", "lifecycle", "default_target_ref", "spec_refs", "accountable_role", "owner", "idempotency_key"),
            "plan_task_edit": ("root", "plan_id", "expected_revision", "task_id", "task_data", "idempotency_key", "owner"),
            "plan_task_delete": ("root", "plan_id", "expected_revision", "task_id", "idempotency_key", "owner"),
            "plan_validate": ("root", "plan_id", "include", "task_offset", "task_limit"),
            "plan_archive": ("root", "plan_id", "expected_revision", "idempotency_key", "owner"),
            "plan_board_view": ("root", "plan_id", "query", "worktree_id", "limit", "offset"),
            "plan_catalog": ("offset", "state_revision", "plan_offset", "plan_revision", "limit"),
            "operations_inventory": ("kind", "offset", "limit", "inventory_filters", "state_revision",
                                     "scope_offset", "scope_end", "registry_revision"),
            "plan_bind_task": ("root", "task_id", "plan_id", "plan_task_id", "expected_revision", "session_id"),
            "plan_reconcile_steering": ("root", "task_id", "steering_id", "spec_rel_path", "spec_content", "acceptance_criteria", "expected_revision", "expected_spec_revision", "summary", "execution_patch"),
        },
        required={
            "task_create": ("root", "contract"),
            "task_checkpoint": ("root", "task_id", "checkpoint"),
            "plan_init": ("root",),
            "plan_list": ("root",),
            "plan_get": ("root", "plan_id"),
            "plan_validate": ("root", "plan_id"),
            "plan_board_view": ("root",),
            "operations_inventory": ("kind",),
            "session_briefing": ("root",),
            "plan_create": ("root", "title"),
            "plan_update": ("root", "plan_id", "expected_revision"),
            "plan_task_edit": ("root", "plan_id", "task_id", "task_data", "expected_revision"),
            "plan_task_delete": ("root", "plan_id", "task_id", "expected_revision"),
            "plan_archive": ("root", "plan_id", "expected_revision"),
            "plan_bind_task": ("root", "task_id", "plan_id", "plan_task_id"),
            "ask": ("root",),
            "curate_dataset": ("root",),
            "laya_decision": ("root", "laya_operation"),
            "memory_record": ("root", "scope", "key", "value"),
            "memory_delete": ("root", "scope", "record_id"),
            "memory_promote": ("root", "scope", "record_id", "target_scope"),
            "task_budget_increase": ("root", "task_id", "reason", "budget"),
            "answer": ("root", "question_id", "answer"),
            "task_cleanup_worktree": ("task_id",),
            "task_zombie_reap": ("task_id",),
            "context_compile": ("task_id",),
            "verify_receipt": ("receipt",),
            "verify_completion": ("task_id",),
            "verify_export": ("task_id",),
            "blackboard_update": ("board_id", "content"),
            "blackboard_get": ("board_id",),
            "blackboard_merge": ("board_id", "remote_sections"),
            "blackboard_delete": ("board_id",),
            "pubsub_publish": ("message",),
            "swarm_dispatch": ("goal",),
            "swarm_step": ("swarm_id",),
            "swarm_status": ("swarm_id",),
            "swarm_cancel": ("swarm_id",),
            "simulate_merge": ("source_branch",),
            "negative_knowledge_preview": ("root", "record"),
            "negative_knowledge_record": ("root", "record"),
            "negative_knowledge_find": ("root", "query"),
            "incident_decision": ("root", "fingerprint"),
            "wait_for_event": ("topic",),
            "semaphore_acquire": ("name",),
            "semaphore_release": ("name", "lease_id"),
            "task_claim": ("task_id",),
            "record_native_receipt": ("task_id", "criterion", "command_id"),
            "gpu_reservation_release": ("generation", "consent", "audit_reason"),
            "gpu_reservation_release_authorized": ("consent", "audit_reason"),
            "gpu_capacity_lease_release": ("lease_id", "owner", "generation", "consent", "audit_reason"),
            "gpu_scheduler_capacity_lease_release": ("lease_id", "owner", "generation", "consent", "audit_reason"),
        },
        non_empty={
            "task_create": ("contract",),
            "task_checkpoint": ("root", "task_id"),
            "ask": ("root",),
            "curate_dataset": ("root",),
            "laya_decision": ("root",),
            "memory_record": ("root", "scope", "key"),
            "memory_delete": ("root", "scope", "record_id"),
            "memory_promote": ("root", "scope", "record_id", "target_scope"),
            "task_budget_increase": ("root", "task_id", "reason"),
            "answer": ("root", "question_id", "answer"),
            "task_cleanup_worktree": ("task_id",),
            "session_briefing": ("root",),
            "task_zombie_reap": ("task_id",),
            "context_compile": ("task_id",),
            "verify_completion": ("task_id",),
            "verify_export": ("task_id",),
            "blackboard_update": ("board_id",),
            "blackboard_get": ("board_id",),
            "blackboard_merge": ("board_id",),
            "blackboard_delete": ("board_id",),
            "swarm_dispatch": ("goal",),
            "swarm_step": ("swarm_id",),
            "swarm_status": ("swarm_id",),
            "swarm_cancel": ("swarm_id",),
            "simulate_merge": ("source_branch",),
            "negative_knowledge_preview": ("root",),
            "negative_knowledge_record": ("root",),
            "negative_knowledge_find": ("root", "query"),
            "incident_decision": ("root", "fingerprint"),
            "wait_for_event": ("topic",),
            "semaphore_acquire": ("name",),
            "semaphore_release": ("name", "lease_id"),
            "task_claim": ("task_id",),
            "record_native_receipt": ("task_id", "criterion", "command_id"),
            "gpu_reservation_release": ("generation", "audit_reason"),
            "gpu_reservation_release_authorized": ("audit_reason",),
            "gpu_capacity_lease_release": ("lease_id", "owner", "generation", "audit_reason"),
            "gpu_scheduler_capacity_lease_release": ("lease_id", "owner", "generation", "audit_reason"),
            "plan_init": ("root",),
            "plan_list": ("root",),
            "plan_get": ("root", "plan_id"),
            "plan_create": ("root", "title"),
            "plan_update": ("root", "plan_id", "expected_revision"),
            "plan_task_edit": ("root", "plan_id", "task_id", "expected_revision"),
            "plan_task_delete": ("root", "plan_id", "task_id", "expected_revision"),
            "plan_validate": ("root", "plan_id"),
            "plan_archive": ("root", "plan_id", "expected_revision"),
            "plan_board_view": ("root",),
            "plan_bind_task": ("root", "task_id", "plan_id", "plan_task_id"),
            "plan_reconcile_steering": ("root", "task_id", "steering_id", "spec_rel_path", "spec_content", "acceptance_criteria", "expected_revision", "expected_spec_revision"),
        },
        action_effects={name: "coordination_state" for name in _COORD_ACTIONS if name not in {
            "leases", "task_get", "task_list", "memory_get", "memory_find",
            "blackboard_get", "swarm_status", "swarm_list", "pubsub_poll", "verify_export", "context_compile",
            "wait_for_event", "semaphore_status", "session_briefing",
            "plan_list", "plan_get", "plan_validate", "plan_board_view", "plan_catalog", "operations_inventory",
        }},
        properties={
            "action": {"type": "string"},
            "root": {"type": "string", "default": "."},
            "paths": {"type": "array", "items": {"type": "string"}},
            "next_action": {"type": "string", "default": ""},
            "blockers": {"type": "array", "items": {"type": "string"}},
            "evidence_ids": {"type": "array", "items": {"type": "string"}},
            "summary": {"type": "string", "default": ""},
            "result": {"type": "string", "default": ""},
            **{name: {"type": "string", "default": ""} for name in (
                "lease_id", "task_id", "key", "value", "query", "command", "command_id", "task", "status",
                "record_id", "target_scope", "approver", "criterion", "board_id", "section", "scope",
                "clone_id", "worktree_id", "branch", "repository_id", "session_id",
                "repository_revision", "phase", "preload_profile", "since_hash",
                "question_id", "question", "answer", "state_revision", "generation", "audit_reason",
                "name", "item_id", "title", "priority", "assignee", "milestone", "linked_task_id",
                "target_date", "description", "purpose", "owner",
                "plan_id", "idempotency_key", "plan_task_id", "steering_id", "spec_rel_path", "spec_content", "expected_spec_revision", "accountable_role",
            )},
            "plan_offset": {"type": "integer", "minimum": 0, "maximum": MAX_REGISTRY_OFFSET},
            "scope_offset": {"type": "integer", "minimum": 0, "maximum": MAX_REGISTRY_OFFSET},
            "scope_end": {"type": "integer", "minimum": 1, "maximum": MAX_REGISTRY_OFFSET},
            "registry_revision": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "plan_revision": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "reason": {"type": "string"},
            "consent": {"type": "boolean", "default": False},
            "target_scope_id": {
                "type": "string",
                "description": "Explicit destination identity for memory_promote when changing to task, session, clone, worktree or branch scope. Same-scope confirmation retains its current identity; an explicit ID must match it. Global scope has no identity. Source identity fields always identify the existing record.",
            },
            "client_instance_id": {"type": "string", "minLength": 1, "maxLength": 128,
                                   "pattern": "^[A-Za-z0-9_.-]+$",
                                   "description": "Stable client process identity for claiming a session-bound task."},
            "attempt_fence": {
                "type": "object", "additionalProperties": False,
                "description": "Exact active attempt_fence returned by task_claim or the previous task mutation; required for session-bound task mutations outside the OpenCode metadata channel.",
                "required": ["resource", "work_id", "attempt_id", "owner_id", "fencing_token", "expires_at", "scope_id"],
                "properties": {
                    "resource": {"type": "string", "minLength": 1},
                    "work_id": {"type": "string", "minLength": 1},
                    "attempt_id": {"type": "string", "pattern": "^[0-9a-f]{32}$", "minLength": 32, "maxLength": 32},
                    "owner_id": {"type": "string", "minLength": 1},
                    "fencing_token": {"type": "integer", "minimum": 1},
                    "expires_at": {"type": "number"},
                    "scope_id": {"type": "string", "minLength": 1},
                },
            },
            "expected_revision": {"type": "string", "minLength": 1},
            "expected_binding_revision": {
                "type": "string", "pattern": "^[0-9a-f]{64}$", "minLength": 64, "maxLength": 64,
                "description": "Exact immutable binding_revision from task_get or task_claim. Binds the full contract, owner, session and physical project scope without disclosing contract text; checkpoint writes also require expected_revision.",
            },
            "expected_binding": {"type": "object", "additionalProperties": False,
                                 "description": "Optional explicit check of the stored goal and session_id; must agree with expected_binding_revision when supplied. Without that digest, provide this together with expected_root and expected_criteria for session-bound mutations.",
                                 "required": ["goal", "session_id"], "properties": {
                                     "goal": {"type": "string", "minLength": 1},
                                     "session_id": {"type": "string", "minLength": 1}}},
            "expected_root": {"type": "string", "minLength": 1,
                               "description": "Optional explicit check of the task's absolute repository root; must agree with expected_binding_revision when supplied. Required with expected_binding when no binding digest is provided."},
            "expected_criteria": {"type": "array", "minItems": 1, "uniqueItems": True,
                                  "description": "Optional explicit check of the stored contract's exact ordered acceptance criteria; must agree with expected_binding_revision when supplied. Required with expected_binding when no binding digest is provided.",
                                  "items": {"type": "string", "minLength": 1}},
            "lifecycle": {"type": "string", "enum": ["draft", "active", "paused", "completed", "cancelled", "archived"]},
            "default_target_ref": {"type": ["string", "null"]},
            "spec_refs": {"type": "array", "items": {"type": "object"}},
            "task_data": {"type": "object"},
            "execution_patch": {"type": "object", "description": "Explicit verified_execution graph revision accompanying plan steering; newly added criteria require typed units."},
            "task_offset": {"type": "integer", "minimum": 0, "default": 0},
            "task_limit": {"type": "integer", "minimum": 1, "maximum": 128, "default": 64},
            "tasks": {"type": ["object", "null"]},
            "confidence": {"type": ["number", "null"], "minimum": 0, "maximum": 1, "default": None},
            "output_summary": {"type": "string", "default": ""},
            "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
            "criteria": {"type": "array", "items": {"type": "string"}},
            "kind": {"type": "string", "default": ""},
            "allow_adopt": {"type": "boolean", "default": False},
            "operator_waiver": {"type": ["object", "null"], "additionalProperties": False,
                                "required": ["consent", "reason"], "properties": {
                                    "consent": {"const": True},
                                    "reason": {"type": "string", "minLength": 1}}},
            "passed": {"type": "boolean", "default": True},
            "format": {"type": ["string", "null"], "default": None},
            "budget": {"type": "object", "additionalProperties": False, "minProperties": 1,
                       "properties": {"max_tokens": {"type": "integer", "minimum": 0},
                                      "max_compute_seconds": {"type": "number", "minimum": 0},
                                      "max_external_calls": {"type": "integer", "minimum": 0}}},
            "goal": {"type": "string", "default": ""},
            "target_paths": {"type": ["array", "null"], "items": {"type": "string"}},
            "test_command": {"type": "string", "default": ""},
            "author": {"type": "string", "default": "agent"},
            "swarm_id": {"type": "string", "default": ""},
            "role": {"type": "string", "default": "Coder"},
            "swarm_action": {"type": "string", "default": "submit_patch"},
            "payload": {"type": ["object", "null"]},
            "state": {"type": "string", "default": ""},
            "inventory_filters": {"type": ["object", "null"], "default": None,
                "description": "Optional operation inventory state, sort, descending, job_action and since_seconds filters."},
            "source_branch": {"type": "string", "default": ""},
            "target_branch": {"type": "string", "default": "HEAD"},
            "worktree_path": {"type": "string", "default": ""},
            "delete_branch": {"type": "boolean", "default": True},
            "output_path": {"type": "string", "default": "training_dataset.jsonl"},
            "min_receipts": {"type": "integer", "default": 1},
            "laya_operation": {"type": ["object", "null"], "default": None,
                "description": "Explicit Laya operation."},
            "session_id": {"type": "string", "default": "", "maxLength": 256},
            "question_id": {"type": "string", "default": "", "maxLength": 80},
            "question": {"type": "string", "default": "", "maxLength": 16_384},
            "answer": {"type": "string", "default": "", "maxLength": 16_384},
            "content": {},
            "remote_sections": {"type": "object"},
            "expected_version": {"type": "integer", "minimum": 0},
            "message": {},
            "publisher": {"type": "string", "default": "agent"},
            "topic": {"type": "string", "default": "default"},
            "after_ts": {"type": "number", "minimum": 0, "maximum": 1_000_000_000_000},
            "ttl_seconds": {"type": ["integer", "number"], "description": "Optional explicit lifetime; omitted values preserve the selected action's default."},
            "max_tokens": {"type": "integer", "default": 0},
            "receipt": {
                "type": "object",
                "properties": {
                    "receipt_id": {"type": "string", "minLength": 1},
                    "task_id": {"type": "string", "minLength": 1},
                    "criterion": {"type": "string", "minLength": 1},
                    "passed": {"type": "boolean"},
                    "change_intent_id": {"type": "string"},
                    "evidence_id": {"type": "string"},
                    "command_id": {"type": "string"},
                    "repository_revision": {"type": "string"},
                    "observed_at": {"type": "number"},
                    "expires_at": {"type": ["number", "null"]},
                    "details": {"type": "object"},
                },
                "required": ["task_id", "criterion", "passed"],
                "allOf": [{
                    "if": {"properties": {"passed": {"enum": [True]}}, "required": ["passed"]},
                    "then": {"required": ["evidence_id"], "properties": {"evidence_id": {"minLength": 1}}},
                }],
            },
            "sync_action": {"type": "string", "enum": ["export", "import"], "default": "export"},
            "stream_id": {"type": "string", "default": ""},
            "events": {"type": "array", "items": {"type": "object"}},
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 1000},
            "offset": {"type": "integer", "minimum": 0, "maximum": MAX_REGISTRY_OFFSET, "default": 0},
            "contract": {"type": "object"},
            "checkpoint": {
                "type": "object",
                "description": "TaskCheckpoint. Intermediate checkpoints may omit memory_audit. Supplied state_data.memory_audit declarations are validated against the current snapshot; task completion requires an audit when server memory items or warnings exist.",
                "properties": {"state_data": {
                    "type": "object",
                    "properties": {"memory_audit": {
                        "type": "object",
                        "description": "Cite only supplied memory IDs actually used; otherwise provide a nonempty not_used_reason. Used volatile IDs require a current-source check.",
                        "properties": {
                            "used_ids": {"type": "array", "items": {"type": "string"}},
                            "not_used_reason": {"type": "string"},
                            "source_checks": {
                                "type": "object",
                                "additionalProperties": {"type": "object", "properties": {
                                    "source": {"type": "string"},
                                    "evidence_ids": {"type": "array", "items": {"type": "string"}},
                                }},
                            },
                        },
                    }},
                }},
            },
            "record": {"type": "object"},
            "contradicts_record_id": {"type": ["string", "null"]},
            "supersedes_record_id": {"type": ["string", "null"]},
            "fingerprint": {
                "type": "object",
                "properties": {
                    "error_class": {"type": "string", "minLength": 1, "maxLength": 160},
                    "operation_class": {"type": "string", "minLength": 1, "maxLength": 160},
                    "signature_hash": {"type": "string", "minLength": 1, "maxLength": 128},
                },
                "required": ["error_class", "operation_class", "signature_hash"],
                "additionalProperties": False,
            },
            "tool_outcome": {"type": "object"},
            "focus": {"type": "array", "items": {"type": "string"}},
            "include_diagnostics": {"type": "boolean", "default": False},
            "base": {"type": "string", "default": "HEAD"},
            "after_seq": {"type": "integer", "minimum": 0, "maximum": MAX_EVENT_SEQUENCE, "default": 0},
            "include_stale": {"type": "boolean", "default": False},
            "capacity": {"type": "integer", "minimum": 1, "default": 1},
            "timeout": {"type": "number", "minimum": 0, "maximum": 600, "default": 0},
            "labels": {"type": "array", "items": {"type": "string"}},
            "details": {"type": "object"},
            "filter_payload": {"type": "object"},
            "include": {"type": "array", "items": {"type": "string"}},
            "extra_fields": {"type": "array", "items": {"type": "string"}},
        },
    ),
    "local_ai_recipe_candidates": {
        **_tool_contract(
            "local_ai_recipe_candidates", "artifacts", "action",
            ("list", "plan", "experiment_record", "experiment_get", "experiment_inspect", "experiment_plan"),
            timeout="Hub state read, local hardware probe, or bounded recipe evidence persistence; capped by configured max_request_timeout_seconds",
            projection="artifact", read_only=("list", "plan", "experiment_get", "experiment_inspect", "experiment_plan"), selector_required=False,
            required={"plan": ("request",), "experiment_record": ("request",), "experiment_get": ("request",), "experiment_inspect": ("request",), "experiment_plan": ("request",)},
            non_empty={"plan": ("request",), "experiment_record": ("request",), "experiment_get": ("request",), "experiment_inspect": ("request",), "experiment_plan": ("request",)},
            action_effects={"experiment_record": "candidate_store"},
            allowed={"list": (), "plan": ("request",), "experiment_record": ("request",), "experiment_get": ("request",), "experiment_inspect": ("request",), "experiment_plan": ("request",)},
            properties={
                "action": {"type": "string", "default": "list"},
                "request": {
                    "type": "object",
                    "properties": {
                        "candidate_catalog": {"type": "string", "enum": ["selected_stock_models"]},
                        "hardware": {"type": "object"},
                        "candidates": {"type": "array", "items": {"type": "object"}},
                        "role": {"type": "string", "minLength": 1},
                        "measurements": {"type": "array", "items": {"type": "object"}},
                        "benchmark_suite": {"type": "object"},
                        "benchmark_data": {"type": "object"},
                        "portable_recipe_bundles": {"type": "array", "items": {"type": "object"}, "maxItems": 16},
                        "preprocessing_campaign_plan": {"type": "object"},
                        "priority": {"type": "array", "items": {"type": "string"}},
                        "attempted_experiment_ids": {"type": "array", "items": {"type": "string"}},
                        "candidate": {"type": "object"},
                        "spec": {"type": "object"},
                        "run": {"type": "object"},
                        "qualification": {"type": "object"},
                        "run_artifact_id": {"type": "string", "minLength": 1},
                        "experiments": {"type": "array", "items": {"type": "object"}},
                        "max_experiments": {"type": "integer", "minimum": 1, "maximum": 128},
                        "outcome": {"type": "object"},
                        "experiment_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                    },
                    "additionalProperties": False,
                },
                "extra_fields": {"type": "array", "items": {"type": "string"}},
            },
        ),
        "default_action": "list",
        "description": "List recipe candidates, build non-executing discovery and experiment plans, or persist/read an experiment attempt without trusting its result.",
    },
    "local_ai_artifact": {
        **_tool_contract(
            "local_ai_artifact", "artifacts", "action", _ARTIFACT_ACTIONS,
            timeout="HubClient.post default 360 seconds; capped by configured max_request_timeout_seconds",
            projection="artifact", read_only=_ARTIFACT_ACTIONS,
            required={"get": ("artifact_id",), "slice": ("artifact_id",), "source": ("root", "path")},
            non_empty={"get": ("artifact_id",), "slice": ("artifact_id",), "source": ("root", "path")},
            allowed={
                "get": ("artifact_id", "offset", "max_chars", "section", "binary", "slices"),
                "slice": ("artifact_id", "offset", "max_chars", "section", "binary", "slices"),
                "list": (),
                "source": ("path", "line_start", "line_end", "max_chars", "offset", "expected_file_sha256", "root"),
            },
            selector_required=False,
            properties={
                "action": {"type": "string", "default": "get"},
                "artifact_id": {"type": "string", "default": ""},
                "root": {"type": "string", "default": ""},
                "path": {"type": "string", "maxLength": 32768, "default": ""},
                "expected_file_sha256": {"type": "string", "maxLength": 64, "default": ""},
                "line_start": {"type": "integer", "minimum": 1, "maximum": 2147483647, "default": 1},
                "line_end": {"type": "integer", "minimum": 0, "maximum": 2147483647, "default": 0},
                "section": {"type": "string", "maxLength": 512, "default": ""},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "max_chars": {"type": "integer", "minimum": 1, "maximum": 50000, "default": 4000},
                "extra_fields": {"type": "array", "items": {"type": "string"}},
                "binary": {"type": "boolean", "default": False},
                "slices": {
                    "type": "array", "minItems": 1, "maxItems": 16,
                    "items": {
                        "type": "object", "required": ["offset", "max_chars"],
                        "properties": {
                            "offset": {"type": "integer", "minimum": 0},
                            "max_chars": {"type": "integer", "minimum": 1, "maximum": 50000},
                        },
                        "additionalProperties": False,
                    },
                },
            },
        ),
        "default_action": "get",
        "description": "Fetch exact source, evidence, or artifact content. Actions: {actions}.",
    },
    "local_ai_work": _tool_contract(
        "local_ai_work", "work_orchestrator", "action", _WORK_ACTIONS, timeout="work-order timeout is bounded by its request budget",
        projection="verified work-order handoff", read_only=("status", "wait", "get"),
        required={"submit": ("root", "task"), "status": ("work_id",), "wait": ("work_id",),
                  "get": ("work_id",), "cancel": ("work_id",), "continue": ("work_id", "answer")},
        non_empty={"submit": ("root", "task"), "status": ("work_id",), "wait": ("work_id",),
                   "get": ("work_id",), "cancel": ("work_id",), "continue": ("work_id", "answer")},
        action_effects={name: "work_order_state" for name in ("submit", "cancel", "continue")},
        properties={
            "action": {"type": "string"},
            "root": {"type": "string", "default": ""},
            "task": {"type": "string", "default": ""},
            "work_id": {"type": "string", "default": ""},
            "task_id": {"type": "string", "default": ""},
            "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
            "constraints": {"type": "array", "items": {"type": "string"}},
            "mode": {"type": "string", "enum": ["bounded"], "default": "bounded"},
            "allowed_paths": {"type": "array", "maxItems": 128, "items": {"type": "string"}, "description": "Optional narrower scope; otherwise edits stay inside root."},
            "approved_commands": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
            "permissions": {"type": "object"},
            "budget": {"type": "object"},
            "timeout_seconds": {"type": "number", "default": 90},
            "answer": {"type": "string", "default": ""},
            "return_fields": {"type": "array", "items": {"type": "string"}},
            "response_profile": deepcopy(_RESPONSE_BUDGET_PROPERTIES["response_profile"]),
            "extra_fields": {"type": "array", "items": {"type": "string"}},
            "max_output_tokens": {"type": "integer", "default": 0},
            "keep_failed_workspace": {"type": "boolean", "default": False},
        },
    ),
}


for _budget_tool, _budget_actions in EXECUTION_BUDGET_ACTIONS.items():
    _budget_contract = OPERATION_CONTRACTS[_budget_tool]
    _budget_contract["properties"]["execution_budget"] = deepcopy(EXECUTION_BUDGET_SCHEMA)
    for _budget_action in _budget_actions:
        _budget_row = _budget_contract["actions"][_budget_action]
        if _budget_row.get("allowed") is not None and "execution_budget" not in _budget_row["allowed"]:
            _budget_row["allowed"] = (*_budget_row["allowed"], "execution_budget")
# Keep _ACTION_SCOPED_FIELDS truthful relative to every closed `allowed` set.
for _scoped_tool, _scoped_map in _ACTION_SCOPED_FIELDS.items():
    _tool_actions = OPERATION_CONTRACTS[_scoped_tool]["actions"]
    for _scoped_field, _scoped_actions in list(_scoped_map.items()):
        if _scoped_field == "execution_budget":
            continue
        _scoped_map[_scoped_field] = frozenset(
            _act for _act in _scoped_actions
            if _act in _tool_actions
            and (_tool_actions[_act].get("allowed") is None or _scoped_field in _tool_actions[_act]["allowed"])
        )
OPERATION_CONTRACTS["local_ai_repo"]["actions"]["pipeline"]["description"] = (
    "Client-side sequence of independent repository requests. Parent root defaults each scoped step; "
    "all other operation inputs belong to the individual step. Each cost-bearing step has its own "
    "bounded server allowance. An aggregate execution_budget is not accepted."
)


def assist_purpose_error(purpose: Any) -> str | None:
    """Return a precise validation error for assist `purpose`, or None if valid."""
    if type(purpose) is not str:
        return f"purpose must be a string: {ASSIST_PURPOSE_FORMAT_HINT}"
    if not (ASSIST_PURPOSE_MIN_LENGTH <= len(purpose) <= ASSIST_PURPOSE_MAX_LENGTH):
        return (
            f"purpose length {len(purpose)} is outside "
            f"{ASSIST_PURPOSE_MIN_LENGTH}-{ASSIST_PURPOSE_MAX_LENGTH} chars; use a {ASSIST_PURPOSE_FORMAT_HINT}"
        )
    if re.fullmatch(r"[a-z][a-z0-9_.-]{1,63}", purpose) is None:
        return f"purpose has invalid format; use a {ASSIST_PURPOSE_FORMAT_HINT}"
    return None


def _patch_code_constraint() -> dict[str, Any]:
    return {
        "required": ["path", "old_code", "new_code"],
        "properties": {
            "path": {"type": "string", "minLength": 1},
            "old_code": {"type": "string", "minLength": 1},
            "new_code": {"type": "string"},
        },
    }


def patch_code_argument_error(old_code: Any, new_code: Any) -> str | None:
    """Keep omission/null distinct from an explicitly empty replacement."""
    if not isinstance(old_code, str) or not old_code:
        return "patch requires explicit non-empty old_code"
    if not isinstance(new_code, str):
        return "patch requires explicit string new_code; use an empty string only to delete the matched text"
    return None


def _assist_route_constraint(features: Any) -> dict[str, Any]:
    del features
    return {
        "required": ["task_kind", "purpose", "text"],
        "not": {"anyOf": [{"required": [name]} for name in _ASSIST_FORBIDDEN_COMMON_FIELDS]},
        "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": 8192},
            "purpose": {
                "type": "string",
                "minLength": ASSIST_PURPOSE_MIN_LENGTH,
                "maxLength": ASSIST_PURPOSE_MAX_LENGTH,
                "pattern": ASSIST_PURPOSE_PATTERN,
            },
            # This action is synchronous by contract, not an async operation.
            "delivery": False,
            "task": False,
            "language": {"type": "string", "pattern": "^(auto|\\*|[a-z]{2,8})$", "default": "auto"},
            "model": {"type": "string", "maxLength": 128},
            # A zero sentinel is resolved to the existing action default before
            # dispatch; all explicit nonzero assist limits stay bounded.
            "max_tokens": {"type": "integer", "default": 256,
                           "anyOf": [{"const": 0}, {"minimum": 64, "maximum": 512}]},
        },
        "allOf": [
            {
                "if": {"properties": {"task_kind": {"const": "classify"}}, "required": ["task_kind"]},
                "then": {"required": ["labels"], "properties": {
                    "labels": {"type": "array", "minItems": 2, "maxItems": 12, "uniqueItems": True,
                               "items": {"type": "string", "pattern": "^[A-Za-z0-9_.-]{1,64}$"}},
                    "fields": {"maxProperties": 0},
                }},
            },
            {
                "if": {"properties": {"task_kind": {"const": "extract"}}, "required": ["task_kind"]},
                "then": {"required": ["fields"], "properties": {
                    "fields": {"type": "object", "minProperties": 1, "maxProperties": 8,
                               "propertyNames": {"pattern": "^[A-Za-z_][A-Za-z0-9_]{0,63}$"},
                               "additionalProperties": {"type": "string", "enum": ["string", "integer", "number", "boolean"]}},
                    "labels": {"maxItems": 0},
                }},
            },
            {
                "if": {"properties": {"task_kind": {"const": "summarize"}}, "required": ["task_kind"]},
                "then": {"properties": {"labels": {"maxItems": 0}, "fields": {"maxProperties": 0}}},
            },
        ],
    }


def _compression_output_constraint() -> dict[str, Any]:
    # The MCP handler accepts zero for its default target (650), otherwise
    # requires at least 128. Other actions have their own runtime ceilings.
    return {"properties": {"max_tokens": {"type": "integer", "default": 650,
                                        "anyOf": [{"const": 0}, {"minimum": 128}]}}}


def _assist_argument_error(arguments: dict[str, Any], features: Any) -> str | None:
    if features is not None and not getattr(features, "tasks", False):
        return "assist requires an enabled local model runtime"
    kind, purpose = arguments.get("task_kind"), arguments.get("purpose")
    if kind not in {"classify", "extract", "summarize"}:
        return "task_kind must be classify, extract or summarize"
    purpose_error = assist_purpose_error(purpose)
    if purpose_error:
        return purpose_error
    text = arguments.get("text")
    if type(text) is not str:
        return "text must be a string of 1-8192 non-whitespace characters"
    if not 1 <= len(text) <= 8192 or not text.strip():
        return f"text must contain 1-8192 non-whitespace characters (got {len(text)})"
    language = arguments.get("language", "auto")
    if type(language) is not str or not (language in {"auto", "*"} or re.fullmatch(r"[a-z]{2,8}", language)):
        return "language must be 'auto', '*', or a 2-8 letter lowercase code (e.g. 'en', 'cs')"
    model = arguments.get("model", "")
    if type(model) is not str or len(model) > 128:
        return "model must be an optional configured model tag (max 128 chars)"
    max_tokens = arguments.get("max_tokens", 256)
    if type(max_tokens) is not int or (max_tokens != 0 and not 64 <= max_tokens <= 512):
        return "max_tokens must be 0 (default 256) or an integer between 64 and 512"
    labels = arguments.get("labels", [])
    fields = arguments.get("fields", {})
    if kind == "classify":
        if not isinstance(labels, list) or not 2 <= len(labels) <= 12 or (
            any(type(label) is not str or re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", label) is None for label in labels)
            or len(set(labels)) != len(labels)
        ):
            return "classify requires 2-12 unique bounded labels"
        if not isinstance(fields, dict) or fields:
            return "classify does not accept field specifications"
    elif kind == "extract":
        field_types = {"string", "integer", "number", "boolean"}
        if not isinstance(fields, dict) or not 1 <= len(fields) <= 8 or any(
            type(name) is not str or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name) is None
            or type(field_type) is not str or field_type not in field_types
            for name, field_type in fields.items()
        ):
            return "extract requires 1-8 typed fields"
        if not isinstance(labels, list) or labels:
            return "extract does not accept labels"
    elif not isinstance(labels, list) or labels or not isinstance(fields, dict) or fields:
        return "summarize accepts only text and its purpose label"
    return None


def operation_contract(tool: str) -> dict[str, Any] | None:
    """Return the authored contract for a tool, if it has one."""
    return OPERATION_CONTRACTS.get(tool)


def mcp_accounting_labels(tool: Any, action: Any, *, recorded_labels: bool = False) -> tuple[str, str]:
    """Only authored MCP names and fixed accounting sentinels may be retained.

    This is metadata normalization, never dispatch or capability authorization.
    Raw request names can still be counted for token cost before this boundary.
    """
    contract = OPERATION_CONTRACTS.get(tool) if type(tool) is str else None
    default = action is None or (type(action) is str and (action == "" or recorded_labels and action == "default"))
    if contract is None:
        return "unknown", "default" if default else "invalid"
    if default:
        return tool, "default"
    if type(action) is str and action in contract.get("actions", {}):
        return tool, action
    return tool, "invalid"


def operation_guide_cards(features: Any = None) -> dict[str, Any]:
    """Small, feature-aware examples derived from the same public action contracts."""
    examples: dict[str, dict[str, Any]] = {
        "local_ai_status": {"detail": "brief"},
        "local_ai_repo": {"action": "context", "root": "ABS_ROOT", "query": "Bounded repository question", "mode": "adaptive"},
        "local_ai_task": {"action": "delegate", "task": "Summarize supplied evidence", "context": "EVIDENCE"},
        "local_ai_rag": {"action": "search", "root": "ABS_ROOT", "query": "Meaning to retrieve"},
        "local_ai_coord": {"action": "memory_find", "root": "ABS_ROOT", "query": "Known finding"},
        "local_ai_artifact": {"action": "slice", "artifact_id": "ARTIFACT_ID", "offset": 0, "max_chars": 1000},
        "local_ai_work": {"action": "status", "work_id": "WORK_ID"},
    }
    tips = {
        "local_ai_status": "One bounded readiness check before local-model work.",
        "local_ai_repo": "Context first; reuse evidence; fetch exact slices only when needed.",
        "local_ai_task": "Supply bounded evidence; deterministic tools establish exact facts.",
        "local_ai_rag": "Use after indexed retrieval is insufficient; scope the repository.",
        "local_ai_coord": "Reuse existing tasks and findings; preserve ownership and scope.",
        "local_ai_artifact": "Slice exact evidence rather than replaying full payloads.",
        "local_ai_work": "For bounded implementation when useful; exact file scope is optional and the main agent reviews the handoff.",
    }
    cards = []
    for tool, example in examples.items():
        if not operation_enabled(features, tool):
            continue
        contract = OPERATION_CONTRACTS[tool]
        selector = contract["selector_field"]
        selected = str(example.get(selector, ""))
        enabled = operation_actions(tool, features)
        if selected not in enabled:
            continue
        action_contract = contract["actions"][selected]
        cards.append({
            "tool": tool, "selector": selector,
            "required": ([selector] if contract["selector_required"] else []) + list(dict.fromkeys(
                (*action_contract["required"], *action_contract["non_empty"])
            )),
            "required_scope": selected,
            "example": dict(example),
            "action_count": len(enabled),
            "tip": tips[tool],
        })
    return {
        "success": True, "guide_cards": cards,
        "guide_scope": "enabled_tools_and_example_action_requirements",
        "guide_tips": ["Use response_profile=compact and stable reuse_key.",
                       "Examples contain placeholders; guide calls execute none of them.",
                       "Full schemas remain authoritative for other actions and optional fields."],
        "schema_token_reduction_verified": False,
    }


def operation_actions(tool: str, features: Any = None) -> tuple[str, ...]:
    """Return selector values enabled by a feature snapshot, in stable order."""
    contract = operation_contract(tool)
    if contract is None:
        return ()
    if tool == "local_ai_status":
        return _STATUS_ACTIONS
    actions = tuple(
        action
        for action in contract["action_order"]
        if _requirements_met(features, contract["actions"][action].get("requires", ()))
    )
    if features is not None:
        gate_attributes = {
            "bounded_local_work": "bounded_work_enabled",
        }
        actions = tuple(
            action for action in actions
            if not (gate := capability_feature_gate(tool, action))
            or bool(getattr(features, gate_attributes.get(gate, gate), False))
            or (tool == "local_ai_repo" and action == "generate_tests" and getattr(features, "repo", False))
        )
        is_operation_enabled = getattr(features, "operation_enabled", None)
        if callable(is_operation_enabled):
            actions = tuple(
                action for action in actions
                if is_operation_enabled(tool, action)
                or (tool == "local_ai_repo" and action == "generate_tests" and getattr(features, "repo", False))
            )
    return actions


def operation_metadata(tool: str, features: Any = None) -> dict[str, Any]:
    """Project the same enabled actions into metadata and executable schemas.

    Omitting features returns the portable source catalog. Installed schemas
    must pass their feature snapshot so metadata cannot advertise hidden actions
    or retain wider nested input schemas from the portable catalog.
    """
    contract = operation_contract(tool)
    if contract is None or (features is not None and not operation_enabled(features, tool)):
        return {}
    raw = {
        "schema_key": contract["schema_key"],
        "feature_gate": contract["feature_gate"],
        "feature_requirements": contract["feature_requirements"],
        "selector_field": contract["selector_field"],
        "timeout": contract["timeout"],
        "projection": contract["projection"],
        "actions": {action: contract["actions"][action] for action in operation_actions(tool, features)},
    }
    # Publish effective required fields, including non-empty requirements used
    # by the generated action schema, while retaining the registry's tuples.
    result = deepcopy(raw)
    for action, action_metadata in result["actions"].items():
        action_metadata["required"] = tuple(dict.fromkeys((
            *action_metadata.get("required", ()),
            *action_metadata.get("non_empty", ()),
        )))
        if features is not None:
            action_metadata["input_schema"] = operation_input_schema(tool, action, features)
    return result


def operation_input_schema(tool: str, action: str, features: Any = None) -> dict[str, Any]:
    """Return one action's constraints, preserving conditional requirements."""
    contract = operation_contract(tool)
    if contract is None or action not in contract["actions"]:
        return {"type": "object", "properties": {}}

    schema = operation_parameters_schema(tool, features)
    selector = str(contract.get("selector_field", "action"))

    def merge_constraints(target: dict[str, Any], addition: dict[str, Any]) -> None:
        for key, value in addition.items():
            if key == "required":
                target[key] = list(dict.fromkeys([*target.get(key, []), *value]))
            elif key == "allOf":
                target.setdefault(key, []).extend(deepcopy(value))
            elif isinstance(value, dict) and isinstance(target.get(key), dict):
                merge_constraints(target[key], value)
            else:
                target[key] = deepcopy(value)

    # The selector is now fixed. Apply its branch instead of publishing every
    # other action's clauses, and retain conditions on fields such as guarded.
    for rule in schema.pop("allOf", []):
        condition = rule.get("if", {})
        selected = condition.get("properties", {}).get(selector, {})
        if not selected or set(condition) - {"properties", "required"}:
            schema.setdefault("allOf", []).append(rule)
            continue
        matches = (action == selected["const"] if "const" in selected
                   else action in selected["enum"] if "enum" in selected
                   else action not in selected["not"]["enum"]
                   if set(selected) == {"not"} and isinstance(selected["not"], dict)
                   and set(selected["not"]) == {"enum"} else None)
        if matches is None:
            schema.setdefault("allOf", []).append(rule)
            continue
        if not matches:
            merge_constraints(schema, rule.get("else", {}))
            continue
        remaining = deepcopy(condition)
        remaining["properties"].pop(selector, None)
        remaining["required"] = [field for field in remaining.get("required", []) if field != selector]
        remaining = {key: value for key, value in remaining.items() if value}
        if remaining:
            schema.setdefault("allOf", []).append({**rule, "if": remaining})
        else:
            merge_constraints(schema, rule.get("then", {}))
    properties = schema.setdefault("properties", {})
    properties[selector] = {**properties.get(selector, {}), "enum": [action]}
    for field, scoped_actions in _ACTION_SCOPED_FIELDS.get(tool, {}).items():
        if action not in scoped_actions:
            properties.pop(field, None)
    allowed = contract["actions"][action].get("allowed")
    if allowed is not None:
        common = set(_RESPONSE_BUDGET_PROPERTIES) | {"extra_fields", selector}
        schema["properties"] = {
            name: value for name, value in properties.items()
            if name in common or name in allowed
        }
    if tool == "local_ai_coord" and action == "context_compile":
        schema["properties"]["max_tokens"] = {
            "type": "integer", "minimum": 0, "maximum": 100000, "default": 4000,
        }
    if tool == "local_ai_coord" and action == "task_list":
        schema["properties"]["limit"]["default"] = 20
    if tool == "local_ai_coord" and action == "plan_list":
        schema["properties"]["limit"]["default"] = 50
    if tool == "local_ai_coord" and action in {"plan_catalog", "operations_inventory"}:
        schema["properties"]["limit"] = {
            "type": "integer", "minimum": 1,
            "maximum": 32 if action == "plan_catalog" else 100,
            "default": 32 if action == "plan_catalog" else 50,
        }
    if tool == "local_ai_coord" and action == "operations_inventory":
        schema["properties"]["kind"] = {
            "type": "string", "enum": list(REGISTERED_OPERATION_KINDS),
        }
    if tool == "local_ai_coord" and action == "plan_board_view":
        schema["properties"]["limit"] = {
            "type": "integer", "minimum": 1, "maximum": 100, "default": 50,
        }
        schema["properties"]["offset"] = {
            "type": "integer", "minimum": 0, "maximum": MAX_REGISTRY_OFFSET, "default": 0,
        }
    if tool == "local_ai_repo" and action == "knowledge_query":
        constraint = _knowledge_query_constraint()
        schema["properties"].update(constraint["properties"])
        schema["required"] = list(dict.fromkeys([*schema.get("required", []), *constraint["required"]]))
    if tool == "local_ai_repo" and action in {"dead_code", "reachability_dead_code"}:
        schema["properties"]["limit"] = {
            "type": "integer", "minimum": 1, "maximum": 200,
            "default": 50 if action == "dead_code" else 100,
        }
    if tool == "local_ai_repo" and action == "api_spec":
        merge_constraints(schema, _api_spec_page_constraint())
    if tool == "local_ai_repo" and action == "context_budget":
        schema["properties"]["max_tokens"] = {
            "type": "integer", "minimum": 1, "maximum": 100000, "default": 4000,
        }
    if tool == "local_ai_repo" and action == "patch":
        # The action branch narrows these shared nullable argument properties.
        for name in ("old_code", "new_code"):
            schema["properties"][name].pop("default", None)
    if tool == "local_ai_repo" and action == "semantic_diff":
        for name in ("old_code", "new_code"):
            schema["properties"][name] = {
                "type": "string", "maxLength": 1_048_576,
            }
    if tool == "local_ai_repo" and action == "test_matrix":
        schema["properties"]["changed_paths"] = {
            "type": "array", "maxItems": 40, "items": {"type": "string", "minLength": 1}}
    if tool == "local_ai_repo" and action == "preprocess_status":
        schema["properties"]["mode"] = {**schema["properties"]["mode"], "enum": list(PREPROCESS_STATUS_MODES)}
        schema["properties"]["limit"] = {"type": "integer", "minimum": 1, "maximum": 100, "default": 4}
    if tool == "local_ai_repo" and action == "context":
        schema["properties"]["mode"] = {
            "type": "string", "enum": ["adaptive", "fast"], "default": "adaptive",
        }
    if tool == "local_ai_repo" and action == "review_diff":
        complex_enabled = _complex_review_available(features)
        schema["properties"]["mode"] = {
            "type": "string", "enum": list(REVIEW_DIFF_MODES) if complex_enabled else ["ast"],
            **({"default": "adaptive"} if complex_enabled else {}),
        }
    if tool == "local_ai_repo" and action == "split_changes":
        schema["properties"]["mode"] = {
            "type": "string", "enum": list(SPLIT_CHANGE_MODES), "default": "summary",
        }
    action_contract = contract["actions"][action]
    required = [
        selector,
        *action_contract.get("required", ()),
        *action_contract.get("non_empty", ()),
    ]
    schema["required"] = list(dict.fromkeys([*schema.get("required", []), *required]))
    if tool == "local_ai_coord" and action not in {"plan_catalog", "operations_inventory", "plan_board_view"} and "offset" in schema["properties"]:
        schema["properties"]["offset"]["maximum"] = MAX_PAGE_WINDOW - 1
    if tool == "local_ai_coord" and action in {"operations_inventory", "plan_board_view"}:
        schema["properties"]["offset"]["maximum"] = MAX_REGISTRY_OFFSET
    if tool == "local_ai_task" and action == "review":
        schema["properties"].setdefault("code", {})["minLength"] = 1
    if tool == "local_ai_artifact" and action in {"get", "slice"}:
        schema["properties"]["max_chars"]["description"] = _ARTIFACT_SCALAR_RANGE_HINT
    return schema


def operation_action_guide(tool: str, action: str, features: Any = None) -> dict[str, Any]:
    """Return one exact action's fields; examples are data and execute nothing."""
    contract = operation_contract(tool)
    if contract is None or not isinstance(action, str) or action not in operation_actions(tool, features):
        return contract_error("unsupported or disabled guide tool/action")
    raw = operation_input_schema(tool, action, features)
    schema = {key: deepcopy(raw[key]) for key in ("type", "properties", "required", "allOf", "anyOf", "not") if key in raw}
    schema["additionalProperties"] = False

    def example_value(spec: dict[str, Any]) -> Any:
        if "const" in spec:
            return deepcopy(spec["const"])
        if spec.get("enum"):
            return next((item for item in spec["enum"] if item != ""), spec["enum"][0])
        kind = spec.get("type")
        kind = kind[0] if isinstance(kind, list) else kind
        if kind == "object":
            return {name: example_value(spec.get("properties", {}).get(name, {})) for name in spec.get("required", [])}
        if kind == "array":
            return [example_value(spec.get("items", {})) for _ in range(spec.get("minItems", 0))]
        if kind == "boolean":
            return False
        if kind in {"integer", "number"}:
            return spec.get("minimum", 0)
        return "example"

    if tool == "local_ai_task" and action == "candidate_promote":
        # The signed approval is authority, not data an example may invent.
        return {"success": True, "tool": tool, "action": action, "input_schema": schema,
                "example": None, "examples_execute": False,
                "required_live_arguments": ["candidate", "approval_receipt"],
                "validation_note": "No executable example. Supply the actual candidate ID and complete, current signed approval receipt from the authorized reviewer. Never construct or substitute a receipt from an example."}
    example_schema = deepcopy(schema)
    example = {name: example_value(example_schema["properties"][name]) for name in example_schema.get("required", [])}
    if tool == "local_ai_repo" and action == "patch":
        example.update(path="example.py", old_code="before", new_code="after")
    if tool == "local_ai_repo" and action == "batch_replace":
        example["edits"] = [{"path": "example.py", "old": "before", "new": "after"}]
        example["dry_run"] = True
    if tool == "local_ai_task" and action == "reason":
        example["problem"] = "Explain the observed failure."
    if tool == "local_ai_task" and action == "assist":
        example.setdefault("task_kind", "classify")
        example.setdefault("purpose", "summary")
        example.setdefault("text", "example input")
        if example["task_kind"] == "classify":
            example["labels"] = ["label_a", "label_b"]
        elif example["task_kind"] == "extract":
            example["fields"] = {"value": "string"}
    example[contract["selector_field"]] = action
    for name in ("root", "cwd"):
        if name in schema["properties"]:
            example[name] = str(Path.cwd().resolve())
    if tool == "local_ai_repo" and action == "skeletonize":
        example.pop("root", None)
        example["query"] = "def example():\n    return None\n"
    if tool == "local_ai_coord":
        if action == "task_list":
            example["limit"] = 50
        elif action == "task_budget_increase":
            example["budget"] = {"max_tokens": 100}
        elif action == "ask":
            example["question"] = "What should be checked?"
            example["task_id"] = "example-task"
        elif action == "negative_knowledge_preview":
            example["record"]["signature_hash"] = "0" * 64
    return {"success": True, "tool": tool, "action": action, "input_schema": schema,
            "example": example, "examples_execute": False,
            "validation_note": "Server validation also enforces ownership, feature gates and cross-field constraints."}


def operation_argument_hint(tool: str, action: str, features: Any = None) -> dict[str, Any]:
    contract = operation_contract(tool)
    if contract is None or not isinstance(action, str) or action not in contract["actions"]:
        return {}
    schema = operation_input_schema(tool, action, features)
    hint = {"allowed_arguments": sorted(schema.get("properties", {})),
            "required_arguments": schema.get("required", [])}
    if tool == "local_ai_task" and action in {"assist", "reason"} and action in operation_actions(tool, features):
        hint["suggestion"] = _ACTION_ARGUMENT_RECIPES[tool][action]
    return hint


_ACTION_ARGUMENT_RECIPES = {
    "local_ai_task": {
        "assist": ASSIST_ARGUMENT_RECIPE,
        "reason": 'reason: supply a non-blank problem, not task or prompt. Example: local_ai_task(action="reason", problem="Explain the observed failure."); optionally pass concise evidence in context.',
    },
    "local_ai_repo": {
        "preprocess_status": "preprocess_status: root for ordinary scoped status; explicit vector_coverage measures scoped vectors; all_projects omits root, uses limit 1..100 (default 4), offset+expected_revision from the returned inventory.",
        "search": "search: query, optional single path, limit, offset, include_code; search_mode=lexical|rag|hybrid (omit for automatic selection), not mode/paths/max_results.",
        "api_spec": "api_spec: query optionally selects framework; limit 1..200 (default 50). Continue with next_offset as offset and inventory_revision as expected_revision; no source rescan.",
        "structural_search": "structural_search: query, optional path and max_results (not limit).",
        "code_index": "code_index: query, limit/offset/include_code, no path.",
        "source": "source: explicit absolute root and path; query with optional max_chars selects a literal-centered first page (offset may be nonzero). Explicit line_start/line_end selects a range. Continue with line_start=requested_line_start, line_end=requested_line_end, source_offset=next_offset, expected_file_sha256=file_sha256; omit query.",
        "git_status": "git_status: optional path, no limit. Start pages with file_offset=0. Continue with next_offset as file_offset and inventory_revision as expected_revision.",
        "git_diff": "git_diff: optional single path, staged or revision fields, not paths.",
        "find_files": "find_files: pattern, limit/offset, not query. Continue with returned next_offset for the same current root/pattern; narrow the pattern if continuation_reason=page_window_limit.",
        "batch_replace": "batch_replace: edits=[{path,old,new}], dry_run=true to preview; owner and lease_id together if applicable.",
        "patch": "patch: root, path, exact non-empty old_code and explicit string new_code; an empty new_code deletes the matched text, omission is rejected.",
        "review_diff": "review_diff: root or supplied diff; mode=ast for deterministic review, adaptive model-backed review only when this profile permits.",
        "generate_tests": "generate_tests: query and optional path; template_only=true for deterministic templates, model generation only when this profile permits.",
        "dead_code": "dead_code: root, optional limit=1..200 (default 50); not max_tokens.",
        "context_budget": "context_budget: root, optional path and max_tokens; omit path for the bounded default file sample.",
        "semantic_diff": "semantic_diff: root, both old_code and new_code strings; use call_graph_diff for a repository diff.",
        "cross_project_graph": "cross_project_graph: root, optional project_roots=[absolute roots including root].",
        "cross_project_symbols": "cross_project_symbols: root, query, optional project_roots including root.",
        "cross_project_impact": "cross_project_impact: root, query, optional project_roots including root.",
    },
    "local_ai_artifact": {
        "source": "source: explicit absolute root and path, optional line_start/line_end; max_chars=512..12000. Continue with the same requested line range, offset=next_offset and expected_file_sha256=file_sha256.",
        "slice": "slice: artifact_id, offset, max_chars; no line_start/line_end. Use source for file lines.",
    },
}


def _apply_action_field_hints(
    tool: str, contract: dict[str, Any], actions: tuple[str, ...], properties: dict[str, Any], selector: str,
) -> None:
    # Codex's type renderer does not show conditional `required` clauses.
    # Repeat the registry's action-specific requirements as field descriptions.
    required_by_field: dict[str, list[str]] = {}
    for action in actions:
        for field in contract["actions"][action].get("required", ()):
            if field in properties and field != selector and not (tool == "local_ai_repo" and field == "root"):
                required_by_field.setdefault(field, []).append(action)
    for field, required_actions in required_by_field.items():
        current = properties[field].get("description", "")
        hint = "Required for actions: " + ", ".join(required_actions) + "."
        properties[field]["description"] = f"{current} {hint}".strip()
    for field, scoped_actions in _ACTION_SCOPED_FIELDS.get(tool, {}).items():
        if field not in properties:
            continue
        exposed = sorted(set(actions) & set(scoped_actions))
        if exposed:
            current = properties[field].get("description", "")
            hint = "Valid only for actions: " + ", ".join(exposed) + "."
            properties[field]["description"] = f"{current} {hint}".strip()
    recipes = _ACTION_ARGUMENT_RECIPES.get(tool, {})
    notes = [recipes[action] for action in actions if action in recipes]
    if notes and selector in properties:
        current = properties[selector].get("description", "")
        properties[selector]["description"] = " ".join((current, *notes)).strip()
    if tool in {"local_ai_repo", "local_ai_artifact"} and "source" in actions:
        properties["expected_file_sha256"]["description"] = (
            "Required with nonzero source continuation offset; pass the returned file_sha256 unchanged."
        )
        if tool == "local_ai_artifact":
            properties["root"]["description"] = (
                "For source, provide an explicit absolute authorized repository root; never the adapter cwd."
            )
    if tool == "local_ai_artifact" and "source" in actions and "max_chars" in properties:
        properties["max_chars"]["description"] = "For source use 512..12000. " + _ARTIFACT_SCALAR_RANGE_HINT


def review_diff_mode_argument_error(mode: Any, instruction: Any) -> str | None:
    if mode not in REVIEW_DIFF_MODES:
        return "review_diff mode must be adaptive or ast"
    if mode != "ast" and isinstance(instruction, str) and instruction.strip().lower() == "ast":
        return "AST task/instructions selector is retired; use mode='ast'"
    return None


def _complex_review_available(features: Any) -> bool:
    return features is None or bool(getattr(features, "complex_text_enabled", False))


def _model_test_generation_available(features: Any) -> bool:
    if features is None:
        return True
    checker = getattr(features, "operation_enabled", None)
    return bool(callable(checker) and checker("local_ai_repo", "generate_tests"))


def _absolute_repo_root_schema() -> dict[str, Any]:
    return {"type": "string", "minLength": 1, "maxLength": 4096,
            "pattern": r"^\s*(?:/|[A-Za-z]:[\\/]|\\\\)"}


def _repo_root_scope_constraint(selector: str, actions: Iterable[str]) -> dict[str, Any]:
    exceptions = sorted(set(actions) & _REPO_CONDITIONAL_ROOT_ACTIONS)
    condition: dict[str, Any] = {"required": [selector]}
    if exceptions:
        condition["properties"] = {selector: {"not": {"enum": exceptions}}}
    return {"if": condition, "then": {"required": ["root"],
                                       "properties": {"root": _absolute_repo_root_schema()}}}


def _skeletonize_scope_constraint() -> dict[str, Any]:
    return {"anyOf": [
        {"required": ["query"], "properties": {"query": {"type": "string", "pattern": r"\S"}}},
        {"required": ["path", "root"], "properties": {"path": {"type": "string", "pattern": r"\S"},
                                                      "root": _absolute_repo_root_schema()}},
    ]}


def _review_diff_constraint(complex_enabled: bool) -> dict[str, Any]:
    constraint = {
        "properties": {"mode": {"enum": list(REVIEW_DIFF_MODES) if complex_enabled else ["ast"]}},
        "anyOf": [
            {"required": ["root"], "properties": {"root": _absolute_repo_root_schema()}},
            {"required": ["diff"], "properties": {"diff": {"pattern": r"\S"}, "root": {"enum": ["", "."]}}},
        ],
    }
    if not complex_enabled:
        constraint["required"] = ["mode"]
    return constraint


def _template_only_constraint() -> dict[str, Any]:
    return {"required": ["template_only"], "properties": {"template_only": {"const": True}}}


def _knowledge_query_constraint() -> dict[str, Any]:
    # The default depends on the query: overview requests use eight, others
    # four. An optional limit therefore has no single schema default.
    return {"required": ["query"], "properties": {
        "limit": {"type": "integer", "minimum": 1, "maximum": 8},
        "query": {"type": "string", "minLength": 1, "maxLength": 2000, "pattern": r"\S"},
    }}


def _api_spec_page_constraint() -> dict[str, Any]:
    return {"properties": {"limit": {"minimum": 1, "maximum": MAX_PAGE_SIZE, "default": 50}},
            "allOf": [{"if": {"properties": {"offset": {"minimum": 1}}, "required": ["offset"]},
                       "then": {"required": ["expected_revision"],
                                "properties": {"expected_revision": {"type": "string", "pattern": "^[0-9a-f]{64}$"}}}}]}


def _source_continuation_constraint(selector: str, offset: str) -> dict[str, Any]:
    return {
        "if": {"properties": {selector: {"const": "source"}}, "required": [selector]},
        "then": {"allOf": [{
            "if": {"properties": {offset: {"minimum": 1}}, "required": [offset]},
            "then": {"required": ["expected_file_sha256"],
                     "properties": {"expected_file_sha256": {"pattern": "^[0-9a-f]{64}$"}}},
        }]},
    }


def _preprocess_status_constraint() -> dict[str, Any]:
    return {
        "properties": {"mode": {"enum": list(PREPROCESS_STATUS_MODES)},
                       "limit": {"minimum": 1, "maximum": 100, "default": 4}},
        "if": {"properties": {"mode": {"const": "all_projects"}}, "required": ["mode"]},
        "then": {
            "properties": {"root": {"enum": ["", "."]}},
            "if": {"properties": {"offset": {"minimum": 1}}, "required": ["offset"]},
            "then": {"required": ["expected_revision"],
                     "properties": {"expected_revision": {"type": "string", "pattern": "^[0-9a-f]{64}$"}}},
        },
        "else": {"required": ["root"], "properties": {
            "root": _absolute_repo_root_schema(), "limit": False, "offset": {"const": 0}, "expected_revision": False,
        }},
    }


def _preprocess_mode_scope_constraint(selector: str) -> dict[str, Any]:
    return {"if": {"properties": {"mode": {"enum": ["all_projects", "vector_coverage"]}}, "required": ["mode"]},
            "then": {"properties": {selector: {"const": "preprocess_status"}}}}


def operation_tool_input_schema(
    tool: str, features: Any = None, *, compact: bool = False,
) -> dict[str, Any]:
    """Return the feature-aware MCP schema for the client's catalog."""
    contract = operation_contract(tool)
    if contract is None:
        return {"type": "object", "properties": {}, "additionalProperties": False}

    schema = operation_parameters_schema(tool, features)
    schema["additionalProperties"] = False
    actions = operation_actions(tool, features)
    selector = str(contract.get("selector_field", "action"))
    properties = schema.setdefault("properties", {})
    if tool == "local_ai_repo":
        names = _repo_public_argument_names(actions)
        if names is not None:
            properties = {name: value for name, value in properties.items() if name in names}
            schema["properties"] = properties
        # Pipeline step fields repeat the top-level argument documentation.
        # Keep their validation rules while avoiding a second copy of the hints.
        def without_step_hints(node: Any) -> Any:
            if not isinstance(node, dict):
                return node
            result = {key: value for key, value in node.items() if key != "description"}
            if isinstance(result.get("properties"), dict):
                result["properties"] = {key: without_step_hints(value)
                                        for key, value in result["properties"].items()}
            for key in ("items", "additionalProperties", "if", "then", "else", "not"):
                if key in result:
                    result[key] = without_step_hints(result[key])
            for key in ("allOf", "anyOf", "oneOf"):
                if isinstance(result.get(key), list):
                    result[key] = [without_step_hints(value) for value in result[key]]
            return result
        if isinstance(properties.get("steps"), dict):
            steps = without_step_hints(properties["steps"])
            steps["description"] = "Independent repo steps; each uses its own request budget."
            properties["steps"] = steps
        if isinstance(properties.get("execution_budget"), dict):
            properties["execution_budget"]["description"] = (
                "Per-request inference limits shared by retries and fallbacks. "
                "Server ceilings still apply. Pipeline steps have separate budgets."
            )
        if isinstance(properties.get("search_mode"), dict):
            properties["search_mode"]["description"] = "Lexical, RAG or hybrid search; omit for automatic selection."
        if isinstance(properties.get("query"), dict):
            properties["query"]["description"] = "Query or symbol for the selected repository action."
    _apply_action_field_hints(tool, contract, actions, properties, selector)
    if tool == "local_ai_task" and "assist" in actions:
        action_schema = properties.get("action")
        if isinstance(action_schema, dict):
            description = str(action_schema.get("description", "")).strip()
            if ASSIST_ARGUMENT_RECIPE not in description:
                action_schema["description"] = f"{description} {ASSIST_ARGUMENT_RECIPE}".strip()
    ordinary_limit_default: dict[str, Any] | None = None
    if tool == "local_ai_repo" and "knowledge_query" in actions:
        limit = properties["limit"]
        default = limit.pop("default", None)
        limit["description"] = (
            limit.get("description", "") + " knowledge_query: 1–8; omit for its query-dependent default."
        ).strip()
        if default is not None:
            ordinary_limit_default = {
                "if": {"properties": {selector: {"not": {"const": "knowledge_query"}}}, "required": [selector]},
                "then": {"properties": {"limit": {"default": default}}},
            }
    if compact:
        # Keep the bounded task-kind shape for compact clients without tying
        # the schema to a model evaluation manifest.
        # Dispatch still validates action-specific arguments against the full contract.
        schema.pop("allOf", None)
        constraints: list[dict[str, Any]] = [ordinary_limit_default] if ordinary_limit_default is not None else []
        budget_actions = sorted(set(operation_actions(tool, features)) & EXECUTION_BUDGET_ACTIONS.get(tool, frozenset()))
        if budget_actions:
            constraints.append({"if": {"required": ["execution_budget"]},
                                "then": {"properties": {"action": {"enum": budget_actions}}}})
        if tool == "local_ai_task":
            if "reason" in actions:
                constraints.append({"if": {"properties": {"action": {"const": "reason"}}, "required": ["action"]},
                                    "then": {"required": ["problem"]}})
            if "assist" in actions:
                constraints.append({"if": {"properties": {"action": {"const": "assist"}}, "required": ["action"]},
                                    "then": _assist_route_constraint(features)})
            if "compress" in actions:
                constraints.append({"if": {"properties": {"action": {"const": "compress"}}, "required": ["action"]},
                                    "then": _compression_output_constraint()})
        if tool == "local_ai_repo":
            constraints.append(_repo_root_scope_constraint(selector, actions))
            if "skeletonize" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "skeletonize"}}, "required": [selector]},
                                    "then": _skeletonize_scope_constraint()})
            if "review_diff" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "review_diff"}}, "required": [selector]},
                                    "then": _review_diff_constraint(_complex_review_available(features))})
            if "generate_tests" in actions and not _model_test_generation_available(features):
                constraints.append({"if": {"properties": {selector: {"const": "generate_tests"}}, "required": [selector]},
                                    "then": _template_only_constraint()})
            if "knowledge_query" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "knowledge_query"}}, "required": [selector]},
                                    "then": _knowledge_query_constraint()})
            if "api_spec" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "api_spec"}}, "required": [selector]},
                                    "then": _api_spec_page_constraint()})
            if "preprocess_status" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "preprocess_status"}}, "required": [selector]},
                                    "then": _preprocess_status_constraint()})
                constraints.append(_preprocess_mode_scope_constraint(selector))
            relation_actions = [action for action in REPO_RELATION_ACTIONS if action in actions]
            if relation_actions:
                constraints.append({"if": {"properties": {selector: {"enum": relation_actions}}, "required": [selector]},
                                    "then": {"required": ["query"], "properties": {"query": {"minLength": 1}}}})
            if "patch" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "patch"}}, "required": [selector]},
                                    "then": _patch_code_constraint()})
            if "semantic_diff" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "semantic_diff"}}, "required": [selector]},
                                    "then": {"required": ["old_code", "new_code"],
                                             "properties": {"old_code": {"type": "string"}, "new_code": {"type": "string"}}}})
            if "context_budget" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "context_budget"}}, "required": [selector]},
                                    "then": {"properties": {"max_tokens": {"minimum": 1, "maximum": 100000, "default": 4000}}}})
            if "dead_code" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "dead_code"}}, "required": [selector]},
                                    "then": {"properties": {"limit": {"minimum": 1, "maximum": 200, "default": 50}}}})
            if "test_matrix" in actions:
                constraints.append({"if": {"properties": {selector: {"const": "test_matrix"}}, "required": [selector]},
                                    "then": {"properties": {"changed_paths": {"maxItems": 40, "items": {"minLength": 1}}}}})
            constraints.append({"if": {"properties": {"action": {"const": "search"}, "summarize_results": {"const": True}},
                                       "required": ["action", "summarize_results"]},
                                "then": {"not": {"required": ["execution_budget"]}}})
        if tool == "local_ai_coord":
            for action, maximum, default in (("plan_catalog", 32, 32), ("operations_inventory", 100, 50)):
                fields = {"limit": {"type": "integer", "minimum": 1,
                                    "maximum": maximum, "default": default}}
                if action == "operations_inventory":
                    fields["kind"] = {"enum": list(REGISTERED_OPERATION_KINDS)}
                constraints.append({
                    "if": {"properties": {"action": {"const": action}}, "required": ["action"]},
                    "then": {"properties": fields},
                })
        # Only the common primitive shapes need portable conditional checks;
        # the complete action registry remains authoritative at dispatch.
        if tool in {"local_ai_repo", "local_ai_artifact"} and "source" in actions:
            constraints.append(_source_continuation_constraint(
                selector, "source_offset" if tool == "local_ai_repo" else "offset",
            ))
        focused = {
            "local_ai_repo": ("structural_search", "batch_replace", "pipeline", "source"),
            "local_ai_artifact": ("source", "slice"),
            "local_ai_coord": ("plan_task_edit", "task_checkpoint"),
        }
        for action in focused.get(tool, ()):
            if action not in actions:
                continue
            action_contract = contract["actions"][action]
            required = [field for field in action_contract["required"] if field in properties
                        and not (tool == "local_ai_repo" and field == "root")]
            focused_then: dict[str, Any] = {"required": required}
            if tool in {"local_ai_repo", "local_ai_artifact"} and action == "source":
                focused_then["properties"] = {"path": {"minLength": 1}}
                if tool == "local_ai_artifact":
                    focused_then["properties"]["root"] = {"minLength": 1}
                    focused_then["properties"]["max_chars"] = {"minimum": 512, "maximum": 12000}
            if tool == "local_ai_repo" and action == "batch_replace":
                focused_then["properties"] = {"staged": False}
                focused_then["dependentRequired"] = {"owner": ["lease_id"], "lease_id": ["owner"]}
            if required or "properties" in focused_then:
                constraints.append({
                    "if": {"properties": {selector: {"const": action}}, "required": [selector]},
                    "then": focused_then,
                })
        if constraints:
            schema["if"], schema["then"] = {}, {"allOf": constraints}
        return schema

    if tool == "local_ai_coord" and "receipt" in properties:
        receipt = properties["receipt"]
        # Keep the evidence rule while exposing the nested object to renderers
        # that otherwise substitute its allOf for its sibling object type.
        receipt_conditions = receipt.pop("allOf", None)
        if receipt_conditions:
            receipt["if"] = {}
            receipt["then"] = {"allOf": receipt_conditions}
            receipt["properties"]["evidence_id"]["description"] = (
                "Required and non-empty when passed is true; use authentic evidence."
            )
    selector_schema = properties.setdefault(selector, {"type": "string"})
    selector_schema["enum"] = list(actions)

    conditions: list[dict[str, Any]] = [ordinary_limit_default] if ordinary_limit_default is not None else []
    for action in actions:
        action_contract = contract["actions"][action]
        allowed = action_contract.get("allowed")
        disallowed = (
            set(schema["properties"])
            - set(allowed)
            - set(_RESPONSE_BUDGET_PROPERTIES)
            - {"extra_fields", selector}
            if allowed is not None else set()
        )
        for field, scoped_actions in _ACTION_SCOPED_FIELDS.get(tool, {}).items():
            if action not in scoped_actions:
                disallowed.add(field)
        then: dict[str, Any] = {}
        if tool == "local_ai_task" and action == "review":
            then.setdefault("properties", {}).setdefault("code", {})["minLength"] = 1
        if tool == "local_ai_work" and action == "submit":
            then.setdefault("required", []).append("mode")
            then.setdefault("properties", {})["mode"] = {"type": "string", "enum": ["bounded"]}
        if tool == "local_ai_repo" and action == "knowledge_query":
            then.update(_knowledge_query_constraint())
        if tool == "local_ai_repo" and action in {"dead_code", "reachability_dead_code"}:
            then.setdefault("properties", {})["limit"] = {
                "type": "integer", "minimum": 1, "maximum": 200,
                "default": 50 if action == "dead_code" else 100,
            }
        if tool == "local_ai_repo" and action == "api_spec":
            then.update(_api_spec_page_constraint())
        if tool == "local_ai_repo" and action == "context_budget":
            then.setdefault("properties", {})["max_tokens"] = {
                "type": "integer", "minimum": 1, "maximum": 100000, "default": 4000,
            }
        if tool == "local_ai_repo" and action == "semantic_diff":
            then.setdefault("properties", {}).update({
                "old_code": {"type": "string"}, "new_code": {"type": "string"},
            })
        if tool == "local_ai_coord" and action == "task_list":
            then.setdefault("properties", {})["limit"] = {
                "type": "integer", "minimum": 1, "maximum": MAX_PAGE_SIZE, "default": 20,
            }
        if tool == "local_ai_coord" and action == "plan_board_view":
            then.setdefault("properties", {})["limit"] = {
                "type": "integer", "minimum": 1, "maximum": 100, "default": 50,
            }
            then["properties"]["offset"] = {
                "type": "integer", "minimum": 0, "maximum": MAX_REGISTRY_OFFSET, "default": 0,
            }
        if tool == "local_ai_coord" and action in {"plan_catalog", "operations_inventory"}:
            then.setdefault("properties", {})["limit"] = {
                "type": "integer", "minimum": 1,
                "maximum": 32 if action == "plan_catalog" else 100,
                "default": 32 if action == "plan_catalog" else 50,
            }
        if tool == "local_ai_coord" and action == "operations_inventory":
            then.setdefault("properties", {})["kind"] = {"enum": list(REGISTERED_OPERATION_KINDS)}
        if tool == "local_ai_artifact" and action == "list" and "artifact_id" in disallowed:
            then["not"] = {"required": ["artifact_id"]}
        if not then:
            continue
        conditions.append({
            "if": {
                "properties": {selector: {"const": action}},
                "required": [selector],
            },
            "then": then,
        })
    if tool == "local_ai_coord":
        # The same action-specific maximum applied to dozens of identical
        # conditional rules. One selector enum has exactly the same scope.
        registry_actions = {"plan_catalog", "operations_inventory", "plan_board_view"}
        bounded_actions = [action for action in actions if action not in registry_actions]
        if bounded_actions:
            conditions.append({
                "if": {"properties": {selector: {"enum": bounded_actions}}, "required": [selector]},
                "then": {"properties": {"offset": {"maximum": MAX_PAGE_WINDOW - 1}}},
            })
        explicit_registry = [action for action in actions if action in {"operations_inventory", "plan_board_view"}]
        if explicit_registry:
            conditions.append({
                "if": {"properties": {selector: {"enum": explicit_registry}}, "required": [selector]},
                "then": {"properties": {"offset": {"maximum": MAX_REGISTRY_OFFSET}}},
            })
    if tool == "local_ai_repo" and "task" in properties:
        task_actions = [
            action for action in actions
            if contract["actions"][action].get("allowed") is None
            or "task" in contract["actions"][action].get("allowed", ())
        ]
        if task_actions and len(task_actions) < len(actions):
            conditions.append({
                "if": {"required": ["task"]},
                "then": {"properties": {selector: {"enum": task_actions}}},
            })
    # The handler validates action-specific allowed fields before dispatch.
    # Duplicating every field exclusion in each MCP conditional inflated public
    # schemas by hundreds of kilobytes; keep only conditions that clients need
    # for argument construction (required fields and explicit cross-field rules).
    if tool == "local_ai_repo" and "context" in actions:
        for field in ("path_hints", "directory_hints", "exclude_paths", "force_include_paths"):
            current = properties[field].get("description", "")
            properties[field]["description"] = (
                f"{current} For context, omit mode or use adaptive mode."
            ).strip()
            conditions.append({
                "if": {
                    "properties": {
                        "action": {"const": "context"},
                        "mode": {"not": {"const": "adaptive"}},
                    },
                    "required": ["action", "mode"],
                },
                "then": {"not": {"required": [field]}},
            })
    existing_all_of = list(schema.get("allOf", []))
    combined_all_of = [*existing_all_of, *conditions]
    if combined_all_of:
        # Keep the object and its argument types visible to clients whose
        # TypeScript renderer treats a root allOf as the entire input type.
        # An always-true conditional preserves the same JSON Schema rules.
        schema["if"] = {}
        schema["then"] = {"allOf": combined_all_of}
    schema.pop("allOf", None)
    return schema


def operation_output_schema(tool: str, action: str) -> dict[str, Any]:
    """Return an action-specific result schema grounded in known payload fields."""
    contract = operation_contract(tool)
    if contract is None or action not in contract["actions"]:
        return {"type": "object", "properties": {}, "additionalProperties": True}

    properties: dict[str, Any] = {
        "success": {"type": "boolean"},
        "error": {"type": "string"},
        "terminal": {"type": "boolean"},
        "retryable": {"type": "boolean"},
        "degraded": {"type": "boolean"},
        "stale": {"type": "boolean"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "cancelled": {"type": "boolean"},
        "cancel_requested": {"type": "boolean"},
        "cancel_reason": {"type": "string"},
    }
    schema = {
        "type": "object",
        "title": f"{tool}.{action} result",
        "description": f"{contract['projection']} result for action '{action}'.",
        "properties": properties,
        "additionalProperties": True,
    }
    if tool == "local_ai_artifact":
        schema["anyOf"] = _artifact_output_variants(action)
        if action in {"get", "slice"}:
            properties.update({
                "requested_max_chars": {"type": "integer", "description": "Caller maximum when reduced by the MCP text cap."},
                "effective_max_chars": {"type": "integer", "description": "Actual backend range limit; wire may return a smaller prefix."},
            })
    elif tool == "local_ai_repo" and action == "source":
        source, _, failure = _artifact_output_variants("source")
        schema["anyOf"] = [source, failure]
    elif tool == "local_ai_repo" and action == "find_files":
        properties.update({
            "root": {"type": "string"}, "pattern": {"type": "string"},
            "files": {"type": "array", "items": {"type": "string"}},
            **{name: {"type": "integer"} for name in ("count", "total_matches", "limit", "offset")},
            "has_more": {"type": "boolean"}, "next_offset": {"type": ["integer", "null"]},
            "truncated": {"type": "boolean"}, "continuation_reason": {"enum": ["page_window_limit"]},
        })
    elif tool == "local_ai_task" and action == "automation":
        properties.update({
            "error_code": {"type": "string"}, "outcome_unknown": {"type": "boolean"},
            "network_egress_policy": {"type": "object", "properties": {
                "requested": {"type": "boolean"}, "status": {"type": "string"},
                "enforced": {"type": "boolean"},
            }, "additionalProperties": False},
            "automation": {"type": "object", "properties": {
                **{name: {"type": "string"} for name in ("session_id", "session_key", "mode", "isolation", "url", "title", "text", "tab_id", "artifact_id", "mime_type")},
                **{name: {"type": "boolean"} for name in ("closed", "fenced", "network_egress_isolated")},
                "network_egress_policy": {"type": "object", "properties": {
                    "requested": {"type": "boolean"}, "status": {"type": "string"},
                    "enforced": {"type": "boolean"},
                }, "additionalProperties": False},
                "expires_in_seconds": {"type": "number"}, "size_bytes": {"type": "integer"},
                "tabs": {"type": "array", "items": {"type": "object"}},
            }, "additionalProperties": True},
        })
    elif tool == "local_ai_status":
        status_variants = _status_output_variants(action)
        if status_variants:
            schema["anyOf"] = status_variants
    elif tool == "local_ai_rag" and action == "list":
        properties.update({
            "limit": {"type": "integer"}, "offset": {"type": "integer"}, "total": {"type": "integer"},
            "count": {"type": "integer"}, "has_more": {"type": "boolean"},
            "next_offset": {"type": ["integer", "null"]},
            "continuation_reason": {"type": "string", "enum": ["page_window_limit"]},
            "truncated": {"type": "boolean"},
            "workspaces": {
                "type": "array", "items": {"type": "object", "properties": {
                    "workspace_id": {"type": "string"}, "root": {"type": "string"},
                    "chunks": {"type": ["integer", "null"]}, "files": {"type": ["integer", "null"]},
                    "registration_status": {"type": "string", "enum": ["registered", "unregistered", "unknown"]},
                    "root_available": {"type": ["boolean", "null"]},
                }, "required": ["workspace_id", "chunks", "files", "registration_status"]},
            },
        })
    elif tool == "local_ai_rag" and action == "search":
        properties.update({
            "workspace": {"type": "string"},
            "results": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "chunk_no": {"type": "integer"},
                        "text": {"type": "string"},
                        "content_hash": {"type": "string"},
                        "score": {"type": "number"},
                    },
                    "additionalProperties": True,
                },
            },
            "fallback": {"type": "string"},
            "retrieval_mode": {"type": "string"},
            "lexical_backend": {"type": "string"},
            "reason": {"type": "string"},
            "embedding_error_code": {"type": "string"},
            "embedding_retryable": {"type": "boolean"},
            "embedding_failure_kind": {"type": "string"},
        })
    return schema


def _status_output_variants(action: str) -> list[dict[str, Any]]:
    """Describe the compact readiness response and its error envelope."""
    failure = {
        "type": "object",
        "required": ["success", "error"],
        "properties": {"success": {"const": False}, "error": {"type": "string"}},
        "additionalProperties": True,
    }
    if action != "brief":
        return []
    return [{
        "type": "object",
        "required": ["success", "version", "ollama_online", "active_model", "degraded", "hardware_profile", "capabilities"],
        "properties": {
            "success": {"type": "boolean"},
            "version": {"type": ["string", "null"]},
            "ollama_online": {"type": ["boolean", "null"]},
            "active_model": {"type": ["string", "null"]},
            "degraded": {"type": "boolean"},
            "hardware_profile": {"type": "string", "enum": list(HARDWARE_PROFILE_ORDER)},
            "capabilities": {
                "type": "object",
                "additionalProperties": {
                    "type": "object",
                    "required": ["available", "state", "operational_state"],
                    "properties": {
                        "available": {"type": "boolean"},
                        "state": {"type": "string", "enum": ["green", "amber", "red", "grey"]},
                        "operational_state": {"type": "string", "enum": [
                            "available", "profile_blocked", "feature_disabled", "runtime_not_ready",
                            "backend_unavailable", "model_unavailable",
                        ]},
                        "minimum_profile": {"type": "string", "enum": list(HARDWARE_PROFILE_ORDER)},
                        "reason": {"type": ["string", "null"]},
                        "evidence_reason": {"type": ["string", "null"]},
                        "backend": {"type": "string"},
                        "feature_gate": {"type": ["string", "null"]},
                        "provider_readiness": {"type": "string", "enum": [
                            "not_checked", "measured", "verified_loaded", "warming", "not_ready",
                            "loaded", "disabled", "unavailable",
                        ]},
                        "authority": {"type": "string"},
                        "eligible_actions": {"type": "array", "items": {"type": "string"}},
                        "eligible_kinds": {"type": "array", "items": {"type": "string"}},
                        "model_digest": {"type": ["string", "null"]},
                        "receipt_id": {"type": ["string", "null"]},
                        "host_fingerprint": {"type": ["string", "null"]},
                        "generation_id": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
            },
            "vram_pressure": {"type": "string"},
            "context_budget_factor": {"type": ["number", "null"], "minimum": 0, "maximum": 1},
            "dependency_status": {"type": "object"},
        },
        "additionalProperties": True,
    }, failure]


def _artifact_output_variants(action: str) -> list[dict[str, Any]]:
    """Return result variants from the artifact, evidence, and HTTP handlers."""
    failure = {
        "type": "object",
        "required": ["success", "error"],
        "properties": {"success": {"const": False}, "error": {"type": "string"}},
        "additionalProperties": True,
    }
    source_result = {
        "type": "object",
        "required": ["success", "action", "path", "relative_path", "file_sha256",
                     "line_start", "line_end", "requested_line_end", "total_lines",
                     "text", "truncated", "complete"],
        "properties": {
            "success": {"const": True}, "action": {"const": "source"},
            **{key: {"type": "string"} for key in ("path", "relative_path", "file_sha256", "text")},
            **{key: {"type": "integer"} for key in ("line_start", "line_end", "requested_line_start", "requested_line_end", "total_lines")},
            "truncated": {"type": "boolean"}, "complete": {"type": "boolean"},
            "query_match": {"type": "boolean", "description": "The full matched literal is visible in the returned text."},
            "query_match_span": {"type": "array", "items": {"type": "integer", "minimum": 0},
                                 "minItems": 2, "maxItems": 2,
                                 "description": "Half-open character offsets in the requested line range, present when a literal was found even if not fully displayed."},
            "offset": {"type": "integer", "minimum": 0},
            "next_offset": {"type": ["integer", "null"], "minimum": 0},
        },
        "additionalProperties": True,
    }
    batch_source_result = {
        "type": "object",
        "required": ["success", "slices", "count"],
        "properties": {
            "success": {"const": True},
            "slices": {"type": "array"},
            "count": {"type": "integer"},
        },
        "additionalProperties": True,
    }
    if action == "source":
        return [source_result, batch_source_result, failure]
    if action == "list":
        item = {
            "type": "object",
            "required": ["artifact_id", "kind", "size_bytes", "created_at", "mime_type"],
            "properties": {
                "artifact_id": {"type": "string"},
                "kind": {"type": "string"},
                "size_bytes": {"type": "integer"},
                "created_at": {"type": "number"},
                "mime_type": {"type": "string"},
            },
            "additionalProperties": True,
        }
        return [
            {
                "type": "object",
                "required": ["success", "artifacts"],
                "properties": {
                    "success": {"const": True},
                    "artifacts": {"type": "array", "items": item},
                },
                "additionalProperties": True,
            },
            failure,
        ]

    text_result = {
        "type": "object",
        "required": ["success", "artifact_id", "kind", "text", "offset", "next_offset", "total_chars", "sections"],
        "properties": {
            "success": {"const": True}, "artifact_id": {"type": "string"},
            "kind": {"type": "string"}, "text": {"type": "string"},
            "offset": {"type": "integer"}, "next_offset": {"type": ["integer", "null"]},
            "total_chars": {"type": "integer"},
            "sections": {"type": "array", "items": {"type": "string"}},
        },
        "additionalProperties": True,
    }
    evidence_result: dict[str, Any] = {
        "type": "object",
        "required": ["success", "evidence_id", "root", "path", "file_sha256", "start_line", "end_line", "text", "stale"],
        "properties": {
            "success": {"const": True}, "evidence_id": {"type": "string"},
            "root": {"type": "string"}, "path": {"type": "string"},
            "file_sha256": {"type": "string"}, "start_line": {"type": "integer"},
            "end_line": {"type": "integer"}, "text": {"type": "string"},
            "stale": {"type": "boolean"},
        },
        "additionalProperties": True,
    }
    binary_result = {
        "type": "object",
        "required": [
            "success", "artifact_id", "kind", "mime_type", "encoding", "size_bytes",
            "sha256", "identity", "binary_payload",
        ],
        "properties": {
            "success": {"const": True}, "artifact_id": {"type": "string"},
            "kind": {"type": "string"}, "mime_type": {"type": "string"},
            "encoding": {"type": "string", "const": "base64"}, "size_bytes": {"type": "integer", "minimum": 0},
            "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$", "description": "Stored checksum; metadata retrieval does not rehash binary bytes."},
            "identity": {"type": "object", "required": ["artifact_id", "kind", "mime_type", "encoding", "size_bytes", "checksum"],
                "properties": {"artifact_id": {"type": "string"}, "kind": {"type": "string"}, "mime_type": {"type": "string"},
                    "encoding": {"type": "string", "const": "base64"}, "size_bytes": {"type": "integer", "minimum": 0},
                    "checksum": {"type": "string", "pattern": "^[0-9a-f]{64}$"}}, "additionalProperties": False},
            "binary_payload": {"type": "string"},
        },
        "additionalProperties": True,
    }
    multi_slice_result: dict[str, Any] = {
        "type": "object",
        "required": ["success", "artifact_id", "kind", "slices", "total_chars", "sections", "truncated", "budget_limited"],
        "properties": {
            "success": {"const": True}, "artifact_id": {"type": "string"},
            "kind": {"type": "string"}, "total_chars": {"type": "integer"},
            "sections": {"type": "array", "items": {"type": "string"}},
            "truncated": {"type": "boolean"}, "budget_limited": {"type": "boolean"},
            "slices": {"type": "array", "maxItems": 16, "items": {
                "type": "object", "required": ["offset", "text"],
                "properties": {"offset": {"type": "integer"}, "text": {"type": "string"}},
                "additionalProperties": True,
            }},
        },
        "additionalProperties": True,
    }
    evidence_multi_slice_result = {
        "type": "object",
        "required": ["success", "evidence_id", "root", "path", "file_sha256", "start_line", "end_line", "stale", "slices", "total_chars", "truncated"],
        "properties": {
            **{key: value for key, value in evidence_result["properties"].items() if key != "text"},
            "slices": multi_slice_result["properties"]["slices"],
            "total_chars": {"type": "integer"}, "truncated": {"type": "boolean"},
        },
        "additionalProperties": True,
    }
    return [text_result, multi_slice_result, evidence_result, evidence_multi_slice_result, binary_result, source_result, batch_source_result, failure]


_OPEN_OUTPUT_OBJECT = {"type": "object", "additionalProperties": True}
_OUTPUT_ENVELOPE_PROPERTIES: dict[str, dict[str, Any]] = {
    "success": {"type": "boolean"},
    "status": {"type": "string"},
    "status_code": {"type": "integer"},
    "error": {"type": "string"},
    "warning": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    "message": {"type": "string"},
    "hub_online": {"type": "boolean"},
    "terminal": {"type": "boolean"},
    "retryable": {"type": "boolean"},
    "degraded": {"type": "boolean"},
    "stale": {"type": "boolean"},
    "fallback_used": {"type": "boolean"},
    "requires_override": {"type": "boolean"},
    "requires_approval": {"type": "boolean"},
    "decision_recorded": {"type": "boolean"},
    "decision_persisted": {"type": "boolean"},
    "task_status": {"type": "string"},
    "waiting": {"type": "boolean"},
    "context_id": {"type": "string"},
    "response_budget": _OPEN_OUTPUT_OBJECT,
    "warnings": {"type": "array", "items": {"anyOf": [{"type": "string"}, _OPEN_OUTPUT_OBJECT]}},
    "warning_ids": {"type": "array", "items": {"type": "string"}},
    "retry_after_seconds": {"type": "number"},
    "outcome_unknown": {"type": "boolean"},
    "request_not_sent": {"type": "boolean"},
    "mutation_applied": {"type": "boolean"},
    "operation_not_started": {"type": "boolean"},
    "retried": {"type": "boolean"},
    "evidence_ids": {"type": "array", "items": {"type": "string"}},
    "evidence": {"type": "array", "items": _OPEN_OUTPUT_OBJECT},
    "cancel": _OPEN_OUTPUT_OBJECT,
    "cancel_requested": {"type": "boolean"},
    "cancelled": {"type": "boolean"},
    "cancel_reason": {"type": "string"},
    "timed_out": {"type": "boolean"},
    "complete": {"type": "boolean"},
    "partial": {"type": "boolean"},
    "truncated": {"type": "boolean"},
    "budget_limited": {"type": "boolean"},
    "estimated_tokens": {"type": "integer"},
    "reuse_key": {"type": "string"},
    "reused": {"type": "boolean"},
    "unchanged": {"type": "boolean"},
    "request_id": {"type": "string"},
    "unsupported": {"type": "boolean"},
}


def _output_payload_delta(schema: dict[str, Any]) -> dict[str, Any]:
    properties = schema.get("properties", {})
    delta = {
        name: value for name, value in properties.items()
        if name not in _OUTPUT_ENVELOPE_PROPERTIES
    }
    if "anyOf" in schema:
        delta["anyOf"] = schema["anyOf"]
    return delta


def operation_tool_output_schema(tool: str, features: Any = None) -> dict[str, Any]:
    """Publish the common envelope and compact action-specific output contracts."""
    enabled_actions = operation_actions(tool, features) if operation_enabled(features, tool) else ()
    action_schemas = {
        action: delta
        for action in enabled_actions
        if (delta := _output_payload_delta(operation_output_schema(tool, action)))
    }
    properties = {key: dict(value) for key, value in _OUTPUT_ENVELOPE_PROPERTIES.items()}
    if tool == "local_ai_coord" and "wait_for_event" in enabled_actions:
        # An event message is arbitrary JSON; other actions retain their own
        # stricter runtime envelope validation below.
        properties["message"] = {}
    return {
        "type": "object",
        "properties": properties,
        "additionalProperties": True,
        "x-action-output-contracts": action_schemas,
    }


def _validate_output_schema(value: Any, schema: dict[str, Any], path: str = "result") -> str | None:
    expected = schema.get("type")
    if expected is not None and not _matches_json_type(value, expected):
        return f"{path} has the wrong JSON type"
    if "const" in schema and value != schema["const"]:
        return f"{path} must equal {schema['const']!r}"
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        return f"{path} must be one of the declared values"
    if isinstance(value, dict):
        for field in schema.get("required", ()):
            if field not in value:
                return f"{path}.{field} is required"
        properties = schema.get("properties", {})
        for field, field_schema in properties.items():
            if field in value and isinstance(field_schema, dict):
                error = _validate_output_schema(value[field], field_schema, f"{path}.{field}")
                if error:
                    return error
        additional = schema.get("additionalProperties")
        if isinstance(additional, dict):
            for field, item in value.items():
                if field not in properties:
                    error = _validate_output_schema(item, additional, f"{path}.{field}")
                    if error:
                        return error
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            error = _validate_output_schema(item, schema["items"], f"{path}[{index}]")
            if error:
                return error
    variants = schema.get("anyOf")
    if isinstance(variants, list) and variants:
        if not any(_validate_output_schema(value, branch, path) is None for branch in variants):
            return f"{path} does not match a declared output variant"
    return None


def validate_operation_output(tool: str, action: str, result: Any) -> str | None:
    """Validate shared response-envelope fields while preserving payload fields."""
    contract = operation_contract(tool)
    if contract is None or action not in contract["actions"]:
        return None
    if not isinstance(result, dict):
        return "result must be an object"
    for field in ("success", "terminal", "retryable"):
        if field in result and not isinstance(result[field], bool):
            return f"{field} must be boolean for action='{action}'"
    if "error" in result and not isinstance(result["error"], str):
        return f"error must be string for action='{action}'"
    # Validate every published envelope field before FastMCP serializes it.
    # Unknown optional booleans are not silently converted to false.
    for field, schema in _OUTPUT_ENVELOPE_PROPERTIES.items():
        if field == "message" and tool == "local_ai_coord" and action == "wait_for_event" and result.get("success") is True:
            continue
        if field in result:
            error = _validate_output_schema(result[field], schema, f"result.{field}")
            if error:
                return f"{error} for action='{action}'"
    error = _validate_output_schema(result, operation_output_schema(tool, action))
    if error:
        return f"{error} for action='{action}'"
    return None


def operation_output_contract_failure(tool: str, action: str, error: str) -> dict[str, Any]:
    """Fail closed when an already-invoked operation returns malformed output."""
    result = {
        "success": False,
        "status_code": 502 if tool == "local_ai_repo" and action == "code_index" else 500,
        "terminal": True,
        "retryable": False,
        "error": f"MCP output contract failed: {error}",
        "failure_kind": "output_contract_violation",
    }
    contract = operation_contract(tool) or {}
    action_contract = contract.get("actions", {}).get(action, {})
    if action_contract.get("side_effects") != "read_only":
        # A non-read-only operation may have committed before its response
        # became invalid. A malformed receipt cannot authorize a native replay.
        result.update(
            outcome_unknown=True,
            do_not_retry=True,
            next_action="inspect_operation_state_before_retry",
        )
    return result


def operation_enabled(features: Any, tool: str) -> bool:
    """Resolve a contract's named feature gate against a FeatureSet-like object."""
    contract = operation_contract(tool)
    if not contract:
        return False
    if tool == "local_ai_work":
        # Stored orders remain manageable after new work is disabled.
        return True
    gate = contract.get("feature_gate")
    if not gate or not _requirements_met(features, (str(gate),)):
        return False
    return _requirements_met(features, contract.get("feature_requirements", ()))


def _requirements_met(features: Any, requirements: tuple[str, ...] | list[str]) -> bool:
    if features is None:
        return True
    for requirement in requirements:
        value = getattr(features, str(requirement), False)
        if callable(value):
            value = value()
        if not value:
            return False
    return True


def _schema_cache_inputs(tool: str, features: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
    contract = operation_contract(tool)
    if contract is None:
        return (), ()

    requirements = {str(value) for value in contract.get("feature_requirements", ())}
    if tool == "local_ai_repo":
        requirements.add("search_summaries")
    requirements.update(str(value) for value in contract.get("conditional_properties", {}))
    for action in contract["actions"].values():
        requirements.update(str(value) for value in action.get("requires", ()))
    has_profile_gates = False
    for action in contract["action_order"]:
        capability_id = _CAPABILITY_BY_OPERATION.get((tool, action))
        definition = CAPABILITY_REGISTRY.get(capability_id) if capability_id else None
        gate = definition.get("feature_gate") if isinstance(definition, dict) else None
        if gate and isinstance(gate, str):
            requirements.add("bounded_work_enabled" if gate == "bounded_local_work" else gate)
        has_profile_gates = has_profile_gates or capability_minimum_profile(tool, action) != "cpu"
    enabled = {
        name for name in requirements if _requirements_met(features, (name,))
    }
    if has_profile_gates:
        enabled.add(f"__hardware_profile__:{getattr(features, 'hardware_profile', 'cpu')}")
    if tool == "local_ai_repo":
        if _complex_review_available(features):
            enabled.add("__repo_complex_review__")
        if _model_test_generation_available(features):
            enabled.add("__repo_model_test_generation__")
    if tool == "local_ai_task":
        checker = getattr(features, "async_job_action_enabled", None)
        for action in ASYNC_JOB_ACTIONS:
            if features is None or not callable(checker) or checker(action):
                enabled.add(f"__async_job_action__:{action}")
    return operation_actions(tool, features), tuple(sorted(enabled))


@lru_cache(maxsize=64)
def _cached_operation_parameters_schema(
    tool: str, available_actions: tuple[str, ...], enabled_requirements: tuple[str, ...],
) -> dict[str, Any]:
    """Build the internal read-only schema for one effective feature snapshot."""
    contract = operation_contract(tool)
    if contract is None:
        return {"type": "object", "properties": {}}

    properties = deepcopy(contract.get("properties", {}))
    if not properties:
        return {"type": "object", "properties": {}}
    selector_field = str(contract.get("selector_field", "action"))
    for field in {selector_field, "action"}:
        if field in properties:
            field_actions = list(available_actions)
            if field == "action" and field != selector_field:
                field_actions.extend(
                    action for action in properties[field].get("enum", ())
                    if action not in field_actions
                )
            properties[field]["enum"] = field_actions
    for requirements, conditional_properties in contract.get("conditional_properties", {}).items():
        if str(requirements) in enabled_requirements:
            properties.update(deepcopy(conditional_properties))

    if tool == "local_ai_task" and "job_action" in properties:
        job_actions = [value.split(":", 1)[1] for value in enabled_requirements
                       if value.startswith("__async_job_action__:")]
        if "submit" in available_actions and job_actions:
            properties["job_action"]["enum"] = job_actions
            if "reason" not in job_actions:
                properties["job_action"].pop("default", None)
        else:
            properties.pop("job_action", None)

    if tool == "local_ai_repo":
        exceptions = [note for name, note in (
            ("review_diff", "supplied-diff review_diff"), ("skeletonize", "inline query skeletonize"),
            ("preprocess_status", "all_projects preprocess_status"),
        ) if name in available_actions]
        properties["root"]["description"] = (
            "Explicit absolute authorized repository root; never the adapter cwd."
            + (" Root is optional only for " + ", ".join(exceptions) + "." if exceptions else "")
        )
        if "preprocess_status" not in available_actions:
            properties["mode"]["enum"] = [mode for mode in properties["mode"]["enum"]
                                           if mode not in {"all_projects", "vector_coverage"}]
        else:
            properties["mode"]["description"] = (
                "For preprocess_status, omit mode for scoped status, use vector_coverage explicitly or all_projects without root. "
                "All-project continuation uses offset and expected_revision=inventory_revision."
            )
        if "search_summaries" not in enabled_requirements:
            properties.pop("summarize_results", None)
        properties["phase"] = {"type": "string", "enum": list(REPO_PHASES), "default": ""}
        for field in ("max_tokens", "token_budget"):
            properties[field].update(minimum=0, maximum=100000)
        properties["steps"] = {
            "type": "array", "minItems": 1,
            "items": repo_pipeline_step_schema(properties, available_actions),
            "description": OPERATION_CONTRACTS["local_ai_repo"]["actions"]["pipeline"]["description"],
        }
    if tool == "local_ai_coord":
        if "laya_decision" in available_actions:
            properties["laya_operation"]["description"] += (
                " laya_decision supports taskless request advisory operations with repository-scoped"
                " verified evidence and server-derived baseline."
            )
        if "curate_dataset" in available_actions:
            properties["laya_operation"]["description"] += (
                " curate_dataset remains for supervised candidate lifecycle; task_id is required only"
                " where that workflow needs a real Agent OS task. Only actual runtime outcomes can"
                " create candidates, with canonical task/session identity and authorized evidence"
                " provenance; per-example consent receipts are not required. Reviewed dataset export"
                " uses an atomic write."
            )
        properties["max_tokens"].update(minimum=0, maximum=100000)
        properties["offset"] = {
            "type": "integer", "minimum": 0,
            "maximum": MAX_REGISTRY_OFFSET if tool == "local_ai_coord" else MAX_PAGE_WINDOW - 1, "default": 0,
        }
        properties["scope"]["enum"] = ["", "global", "repository", "clone", "worktree", "branch", "task", "session"]
        properties["scope"]["description"] = (
            "Canonical agent scope. Empty is only an absent filter where that action permits it."
        )
        checkpoint = properties["checkpoint"]
        checkpoint["additionalProperties"] = False
        fields = checkpoint.setdefault("properties", {})
        fields.update({
            "phase": {"type": "string", "minLength": 1},
            "next_action": {"type": "string", "minLength": 1},
            "affected_paths": {"type": "array", "items": {"type": "string"}},
            "evidence_ids": {"type": "array", "items": {"type": "string"}},
            "blockers": {"type": "array", "items": {"type": "string"}},
        })
        checkpoint["required"] = [
            "phase", "next_action", "affected_paths", "evidence_ids", "blockers", "state_data",
        ]

    parameters: dict[str, Any] = {"type": "object", "properties": properties}
    if contract.get("selector_required", True):
        parameters["required"] = [selector_field]

    action_contracts = [
        (action, contract["actions"][action])
        for action in available_actions
        if action in contract["actions"]
    ]
    if tool == "local_ai_repo":
        # Ordinary root scope is one compact inverse-selector condition, not
        # 83 duplicated action names in required/nonempty field groups.
        action_contracts = [(action, {**row,
            "required": tuple(field for field in row["required"] if field != "root"),
            "non_empty": tuple(field for field in row["non_empty"] if field != "root")})
            for action, row in action_contracts]
    required_actions = [(action, row) for action, row in action_contracts if row["required"]]
    optional_actions = [action for action, row in action_contracts if not row["required"]]
    required_sets = {tuple(row["required"]) for _, row in required_actions}
    non_empty_sets = {tuple(row.get("non_empty", ())) for _, row in required_actions}

    def non_empty_constraints(fields: Iterable[str]) -> dict[str, dict[str, Any]]:
        constraints: dict[str, dict[str, Any]] = {}
        for field in fields:
            field_schema = properties.get(field, {})
            field_type = field_schema.get("type")
            if field_type == "string" or (isinstance(field_type, list) and "string" in field_type):
                constraints[field] = {"minLength": 1}
            elif field_type == "object" or (isinstance(field_type, list) and "object" in field_type):
                constraints[field] = {"minProperties": 1}
            elif field_type == "array" or (isinstance(field_type, list) and "array" in field_type):
                constraints[field] = {"minItems": 1}
        return constraints

    if (
        required_actions
        and optional_actions
        and len(required_actions) > 1
        and len(required_sets) == 1
        and len(non_empty_sets) == 1
    ):
        required_fields = sorted(next(iter(required_sets)))
        non_empty_fields = sorted(next(iter(non_empty_sets)))
        parameters["allOf"] = [{
            "if": {
                "properties": {selector_field: {"enum": optional_actions}},
                "required": [selector_field],
            },
            "then": {},
            "else": {
                "required": required_fields,
                "properties": non_empty_constraints(non_empty_fields),
            },
        }]
    elif required_actions:
        grouped_requirements: dict[tuple[str, ...], dict[str, set[str]]] = {}
        for field in sorted({field for _, row in required_actions for field in row["required"]}):
            requirement_group = tuple(action for action, row in required_actions if field in row["required"])
            grouped_requirements.setdefault(requirement_group, {"required": set(), "non_empty": set()})["required"].add(field)
        for field in sorted({field for _, row in required_actions for field in row.get("non_empty", ())}):
            requirement_group = tuple(action for action, row in required_actions if field in row.get("non_empty", ()))
            grouped_requirements.setdefault(requirement_group, {"required": set(), "non_empty": set()})["non_empty"].add(field)
        parameters["allOf"] = []
        for requirement_group, fields in grouped_requirements.items():
            group_then: dict[str, Any] = {}
            if fields["required"]:
                group_then["required"] = sorted(fields["required"])
            constraints = non_empty_constraints(sorted(fields["non_empty"]))
            if constraints:
                group_then["properties"] = constraints
            parameters["allOf"].append({
                "if": {
                    "properties": {selector_field: {"enum": list(requirement_group)}},
                    "required": [selector_field],
                },
                "then": group_then,
            })
    if tool == "local_ai_repo" and "call_graph" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {"properties": {selector_field: {"const": "call_graph"}}, "required": [selector_field]},
            "then": {"properties": {"depth": {"maximum": _CALL_GRAPH_MAX_DEPTH}}},
        })
    if tool == "local_ai_work" and "submit" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {
                "properties": {selector_field: {"const": "submit"}},
                "required": [selector_field],
            },
            "then": {
                "required": ["mode"],
                "properties": {"mode": {"type": "string", "const": "bounded"}},
            },
        })
    if tool == "local_ai_coord" and "task_create" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {
                "properties": {selector_field: {"const": "task_create"}},
                "required": [selector_field],
            },
            "then": {
                "properties": {"contract": {
                    "type": "object",
                    "required": ["goal"],
                    "properties": {
                        "goal": {"type": "string", "minLength": 1},
                        "acceptance_criteria": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 1},
                        },
                        "scope": {"type": "string", "enum": ["global", "repository", "clone", "worktree", "branch", "task", "session"]},
                        "non_goals": {"type": "array", "items": {"type": "string"}},
                        "constraints": {"type": "array", "items": {"type": "string"}},
                        "risk_profile": {"type": "string"},
                        "slo_profile": {"type": "object"},
                        "description": {"type": "string"},
                    },
                }},
            },
        })
    if tool == "local_ai_coord":
        if "task_rollback" in available_actions:
            parameters.setdefault("allOf", []).append({
                "if": {"properties": {selector_field: {"const": "task_rollback"}}, "required": [selector_field]},
                "then": {"properties": {"reason": {
                    "type": "string", "minLength": 1, "pattern": r"\S", "default": "manual rollback",
                    "description": "Optional rollback reason. Omission uses manual rollback; an explicitly supplied reason must contain non-whitespace text.",
                }}},
            })
        private_memory_scopes = ["global", "clone", "worktree", "branch", "task", "session"]
        for memory_action in ("memory_record", "memory_delete", "memory_promote"):
            if memory_action not in available_actions:
                continue
            scoped_properties: dict[str, Any] = {
                "scope": {"type": "string", "enum": private_memory_scopes},
            }
            if memory_action == "memory_promote":
                scoped_properties["target_scope"] = {
                    "type": "string", "enum": private_memory_scopes,
                }
            parameters.setdefault("allOf", []).append({
                "if": {
                    "properties": {selector_field: {"const": memory_action}},
                    "required": [selector_field],
                },
                "then": {"properties": scoped_properties},
            })
        available_memory_actions = [action for action in _MEMORY_ACTIONS if action in available_actions]
        if available_memory_actions:
            for scope_name in ("global", "repository", *_MEMORY_SCOPE_IDENTITIES):
                identity_field = _MEMORY_SCOPE_IDENTITIES.get(scope_name)
                identity_properties: dict[str, Any] = {
                    field: False for field in _MEMORY_SCOPE_IDENTITIES.values()
                    if field != identity_field
                }
                identity_requirements: dict[str, Any] = {"properties": identity_properties}
                if identity_field:
                    identity_properties[identity_field] = {"type": "string", "minLength": 1}
                    identity_requirements["required"] = [identity_field]
                parameters.setdefault("allOf", []).append({
                    "if": {
                        "properties": {
                            selector_field: {"enum": available_memory_actions}, "scope": {"const": scope_name},
                        },
                        "required": [selector_field, "scope"],
                    },
                    "then": identity_requirements,
                })
        if "memory_promote" in available_actions:
            for target_scope in _MEMORY_SCOPE_IDENTITIES:
                parameters.setdefault("allOf", []).append({
                    "if": {
                        "properties": {
                            selector_field: {"const": "memory_promote"},
                            "target_scope": {"const": target_scope},
                            "scope": {"not": {"const": target_scope}},
                        },
                        "required": [selector_field, "target_scope", "scope"],
                    },
                    "then": {
                        "required": ["target_scope_id"],
                        "properties": {"target_scope_id": {"type": "string", "minLength": 1}},
                    },
                })
            parameters.setdefault("allOf", []).append({
                "if": {
                    "properties": {
                        selector_field: {"const": "memory_promote"}, "target_scope": {"const": "global"},
                    },
                    "required": [selector_field, "target_scope"],
                },
                "then": {"properties": {"target_scope_id": {"const": ""}}},
            })
    if tool == "local_ai_repo":
        parameters.setdefault("allOf", []).append(_repo_root_scope_constraint(selector_field, available_actions))
        if "skeletonize" in available_actions:
            parameters["allOf"].append({
                "if": {"properties": {selector_field: {"const": "skeletonize"}}, "required": [selector_field]},
                "then": _skeletonize_scope_constraint(),
            })
    if tool == "local_ai_repo" and "review_diff" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {"properties": {selector_field: {"const": "review_diff"}}, "required": [selector_field]},
            "then": _review_diff_constraint("__repo_complex_review__" in enabled_requirements),
        })
    if tool == "local_ai_repo" and "generate_tests" in available_actions and "__repo_model_test_generation__" not in enabled_requirements:
        parameters.setdefault("allOf", []).append({
            "if": {"properties": {selector_field: {"const": "generate_tests"}}, "required": [selector_field]},
            "then": _template_only_constraint(),
        })
    if tool == "local_ai_repo" and "test_matrix" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {"properties": {selector_field: {"const": "test_matrix"}}, "required": [selector_field]},
            "then": {"properties": {"changed_paths": {"maxItems": 40, "items": {"minLength": 1}}}},
        })
    if tool == "local_ai_repo" and "preprocess_status" in available_actions:
        parameters.setdefault("allOf", []).extend((
            {"if": {"properties": {selector_field: {"const": "preprocess_status"}}, "required": [selector_field]},
             "then": _preprocess_status_constraint()},
            _preprocess_mode_scope_constraint(selector_field),
        ))
    if tool == "local_ai_repo" and "batch_replace" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {"properties": {selector_field: {"const": "batch_replace"}}, "required": [selector_field]},
            "then": {"properties": {"staged": False},
                     "dependentRequired": {"owner": ["lease_id"], "lease_id": ["owner"]}},
        })
    if tool == "local_ai_repo" and "hotspots" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {
                "properties": {selector_field: {"const": "hotspots"}},
                "required": [selector_field],
            },
            "then": {
                "properties": {
                    "days": {"type": "integer", "minimum": 1, "maximum": 3650, "default": 30},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
                },
            },
        })
    if tool == "local_ai_repo":
        parameters.setdefault("allOf", []).extend((
            {
                "if": {
                    "properties": {selector_field: {"const": "context"}, "guarded": {"const": True}},
                    "required": [selector_field, "guarded"],
                },
                "then": {"required": ["task_id"], "properties": {"task_id": {"minLength": 1}}},
            },
            {
                "if": {"properties": {selector_field: {"const": "context"}}, "required": [selector_field]},
                "then": {"properties": {"mode": {"enum": ["adaptive", "fast"], "default": "adaptive"}}},
            },
            {
                "if": {"properties": {selector_field: {"const": "split_changes"}}, "required": [selector_field]},
                "then": {"properties": {"mode": {"enum": list(SPLIT_CHANGE_MODES), "default": "summary"}}},
            },
        ))
    if tool in {"local_ai_repo", "local_ai_artifact"} and "source" in available_actions:
        parameters.setdefault("allOf", []).append(_source_continuation_constraint(
            selector_field, "source_offset" if tool == "local_ai_repo" else "offset",
        ))
    if tool == "local_ai_artifact":
        parameters.setdefault("allOf", []).append({
            "if": {
                "properties": {selector_field: {"const": "source"}},
                "required": [selector_field],
            },
            "then": {
                "properties": {"max_chars": {"minimum": 512, "maximum": 12000}},
            },
        })
    if tool == "local_ai_coord" and "task_sync" in available_actions:
        parameters.setdefault("allOf", []).extend((
            {
                "if": {
                    "properties": {
                        selector_field: {"const": "task_sync"},
                        "sync_action": {"const": "import"},
                    },
                    "required": [selector_field, "sync_action"],
                },
                "then": {"required": ["events"]},
            },
            {
                "if": {
                    "properties": {selector_field: {"const": "task_sync"}},
                    "required": [selector_field],
                },
                "then": {"allOf": [{
                    "if": {
                        "properties": {"sync_action": {"const": "import"}},
                        "required": ["sync_action"],
                    },
                    "then": {},
                    "else": {"not": {"required": ["events"]}},
                }]},
            },
            {
                "if": {
                    "properties": {
                        selector_field: {"const": "task_sync"},
                        "sync_action": {"const": "import"},
                    },
                    "required": [selector_field, "sync_action"],
                },
                "then": {"not": {"anyOf": [
                    {"required": ["stream_id"]},
                    {"required": ["after_seq"]},
                    {"required": ["limit"]},
                ]}},
            },
        ))
    if tool == "local_ai_coord" and "context_compile" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {
                "properties": {selector_field: {"const": "context_compile"}},
                "required": [selector_field],
            },
            "then": {"properties": {"max_tokens": {"default": 4000}}},
        })
    if tool == "local_ai_coord" and "negative_knowledge_find" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {
                "properties": {selector_field: {"const": "negative_knowledge_find"}},
                "required": [selector_field],
            },
            "then": {
                "properties": {
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 100},
                },
            },
        })
    if tool == "local_ai_coord" and "negative_knowledge_preview" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {
                "properties": {selector_field: {"const": "negative_knowledge_preview"}},
                "required": [selector_field],
            },
            "then": {"properties": {"record": deepcopy(_INCIDENT_RECORD_SCHEMA)}},
        })
    if tool == "local_ai_coord" and "negative_knowledge_record" in available_actions:
        parameters.setdefault("allOf", []).append({
            "if": {
                "properties": {selector_field: {"const": "negative_knowledge_record"}},
                "required": [selector_field],
            },
            "then": {"properties": {"record": deepcopy(_NEGATIVE_KNOWLEDGE_RECORD_SCHEMA)}},
        })
    return parameters


def operation_parameters_schema(tool: str, features: Any = None) -> dict[str, Any]:
    """Build a feature-filtered JSON Schema parameter object from the registry."""
    available_actions, enabled_requirements = _schema_cache_inputs(tool, features)
    schema = deepcopy(_cached_operation_parameters_schema(tool, available_actions, enabled_requirements))
    budget_actions = sorted(set(available_actions) & EXECUTION_BUDGET_ACTIONS.get(tool, frozenset()))
    if "execution_budget" in schema.get("properties", {}):
        if budget_actions:
            schema.setdefault("allOf", []).append({
                "if": {"required": ["execution_budget"]},
                "then": {"properties": {"action": {"enum": budget_actions}}},
            })
        else:
            schema["properties"].pop("execution_budget")
    if tool == "local_ai_repo" and "patch" in available_actions:
        schema.setdefault("allOf", []).append({
            "if": {"properties": {"action": {"const": "patch"}}, "required": ["action"]},
            "then": _patch_code_constraint(),
        })
    if tool == "local_ai_repo" and "search" in available_actions:
        schema.setdefault("allOf", []).append({
            "if": {"properties": {"action": {"const": "search"}, "summarize_results": {"const": True}},
                   "required": ["action", "summarize_results"]},
            "then": {"not": {"required": ["execution_budget"]}},
        })
    if tool == "local_ai_repo":
        schema.setdefault("allOf", []).append({
            "if": {"properties": {"mode": {"const": "ast"}}, "required": ["mode"]},
            "then": {"properties": {"action": {"const": "review_diff"}}},
        })
    if tool == "local_ai_task":
        properties = schema["properties"]
        limits = ["Omit or use 0 for the action default."]
        if "compress" in available_actions:
            limits.append("Explicit compress targets are >=128.")
        if "assist" in available_actions:
            limits.append("Explicit nonzero assist limits are 64..512.")
        limits.append("Model operations use their runtime budget.")
        properties["max_tokens"].update({"minimum": 0, "description": " ".join(limits)})
        if "compress" in available_actions:
            schema.setdefault("allOf", []).append({
                "if": {"properties": {"action": {"const": "compress"}}, "required": ["action"]},
                "then": _compression_output_constraint(),
            })
        if "assist" in available_actions:
            properties["purpose"].update({
                "pattern": ASSIST_PURPOSE_PATTERN,
                "minLength": ASSIST_PURPOSE_MIN_LENGTH,
                "maxLength": ASSIST_PURPOSE_MAX_LENGTH,
                "description": f"{ASSIST_PURPOSE_DESCRIPTION} {ASSIST_PURPOSE_HINT}",
            })
            properties["delivery"]["description"] = "Only for delivery-capable actions; for assist, omit delivery (always synchronous)."
            # These inputs are shared by other actions (compression, scaffold,
            # generation). Assist bounds apply only inside its selector branch.
            properties["text"]["description"] = "For assist, supply 1..8192 characters."
            properties["language"]["description"] = "For assist, use a lowercase language code, auto, or *."
            properties["model"]["description"] = "Use an optional configured model tag; for assist, at most 128 characters."
            schema.setdefault("allOf", []).append({
                "if": {"properties": {"action": {"const": "assist"}}, "required": ["action"]},
                "then": _assist_route_constraint(features),
            })
    return schema


def validate_operation_call(
    tool: str,
    arguments: dict[str, Any],
    features: Any = None,
) -> tuple[int, str] | None:
    """Validate a registered MCP call before its handler is dispatched."""
    contract = operation_contract(tool)
    if contract is None:
        return None
    if not isinstance(arguments, dict):
        return 400, "arguments must be an object"
    if not operation_enabled(features, tool):
        return 403, f"{tool} is disabled in configuration"

    selector = str(contract.get("selector_field", "action"))
    if selector not in arguments:
        selector_schema = operation_parameters_schema(tool, features).get("properties", {}).get(selector, {})
        selector_value = selector_schema.get("default")
    else:
        selector_value = arguments[selector]
    error = validate_operation_arguments(
        tool,
        selector_value,
        arguments,
        features=features,
    )
    if error is not None:
        return 400, error
    if tool == "local_ai_repo" and selector_value == "review_diff" and arguments.get("mode", "adaptive") != "ast":
        if not _complex_review_available(features):
            return 403, "Model-backed review_diff is disabled for this profile; use mode='ast' or native review"
    if tool == "local_ai_repo" and selector_value == "generate_tests" and arguments.get("template_only") is not True:
        if not _model_test_generation_available(features):
            return 403, "Model-backed test generation is disabled; use template_only=true or native tests"
    return None


def _matches_json_type(value: Any, expected: Any) -> bool:
    expected_types = expected if isinstance(expected, list) else [expected]
    recognized = False
    for expected_type in expected_types:
        if expected_type not in {"string", "integer", "number", "boolean", "object", "array", "null"}:
            continue
        recognized = True
        if expected_type == "string" and isinstance(value, str):
            return True
        if expected_type == "integer" and type(value) is int:
            return True
        if expected_type == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                if math.isfinite(value):
                    return True
            except OverflowError:
                pass
        if expected_type == "boolean" and type(value) is bool:
            return True
        if expected_type == "object" and isinstance(value, dict):
            return True
        if expected_type == "array" and isinstance(value, list):
            return True
        if expected_type == "null" and value is None:
            return True
    return not recognized


def _non_finite_number_path(value: Any, path: str) -> str | None:
    pending = [(value, path)]
    while pending:
        current, current_path = pending.pop()
        if isinstance(current, float) and not math.isfinite(current):
            return current_path
        if isinstance(current, dict):
            pending.extend((item, f"{current_path}.{key}") for key, item in current.items())
        elif isinstance(current, list):
            pending.extend((item, f"{current_path}[{index}]") for index, item in enumerate(current))
    return None


def _validate_nested_schema(value: Any, schema: dict[str, Any], path: str, action: str) -> str | None:
    """Validate declared constraints recursively for nested registry values."""
    expected = schema.get("type")
    if expected is not None and not _matches_json_type(value, expected):
        expected_types = expected if isinstance(expected, list) else [expected]
        expected_label = " or ".join(str(item) for item in expected_types)
        return f"{path} must be {expected_label} for action='{action}'"

    allowed_values = schema.get("enum")
    if "const" in schema and value != schema["const"]:
        return f"{path} must equal {schema['const']!r} for action='{action}'"
    if allowed_values is not None and value not in allowed_values:
        values = ", ".join(str(item) for item in allowed_values)
        return f"{path} must be one of {values} for action='{action}'"
    if isinstance(value, str):
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            return f"{path} must match its declared pattern for action='{action}'"
        if "minLength" in schema and len(value) < int(schema["minLength"]):
            return f"{path} must have at least {schema['minLength']} characters for action='{action}'"
        if "maxLength" in schema and len(value) > int(schema["maxLength"]):
            return f"{path} must have at most {schema['maxLength']} characters for action='{action}'"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            return f"{path} must be finite for action='{action}'"
        if "minimum" in schema and value < schema["minimum"]:
            return f"{path} must be >= {schema['minimum']} for action='{action}'"
        if "maximum" in schema and value > schema["maximum"]:
            return f"{path} must be <= {schema['maximum']} for action='{action}'"
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            return f"{path} must be > {schema['exclusiveMinimum']} for action='{action}'"
    if isinstance(value, list):
        if "minItems" in schema and len(value) < int(schema["minItems"]):
            return f"{path} must have at least {schema['minItems']} items for action='{action}'"
        if "maxItems" in schema and len(value) > int(schema["maxItems"]):
            return f"{path} must have at most {schema['maxItems']} items for action='{action}'"
        if schema.get("uniqueItems") and len({
            json.dumps(item, sort_keys=True, separators=(",", ":")) for item in value
        }) != len(value):
            return f"{path} items must be unique for action='{action}'"
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                error = _validate_nested_schema(item, item_schema, f"{path}[{index}]", action)
                if error:
                    return error
    if isinstance(value, dict):
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            return f"{path} must contain at least {schema['minProperties']} fields for action='{action}'"
        if "maxProperties" in schema and len(value) > schema["maxProperties"]:
            return f"{path} must contain at most {schema['maxProperties']} fields for action='{action}'"
        for field in schema.get("required", ()):
            if field not in value:
                return f"{path}.{field} is required for action='{action}'"
        if schema.get("additionalProperties") is False:
            unknown = sorted(set(value) - set(schema.get("properties", {})))
            if unknown:
                return f"{path} contains unsupported fields: {', '.join(unknown)}"
        for field, item in value.items():
            if isinstance(schema.get("propertyNames"), dict):
                error = _validate_nested_schema(field, schema["propertyNames"], f"{path} field name", action)
                if error:
                    return error
            extra_schema = schema.get("additionalProperties")
            if field not in schema.get("properties", {}) and isinstance(extra_schema, dict):
                error = _validate_nested_schema(item, extra_schema, f"{path}.{field}", action)
                if error:
                    return error
        for field, field_schema in schema.get("properties", {}).items():
            if field in value and isinstance(field_schema, dict):
                error = _validate_nested_schema(value[field], field_schema, f"{path}.{field}", action)
                if error:
                    return error
    return None


def _explicit_repository_root(root: Any) -> bool:
    return isinstance(root, str) and bool(root.strip()) and "\x00" not in root and (
        Path(root).is_absolute() or PureWindowsPath(root).is_absolute())


def _preprocess_status_argument_error(arguments: dict[str, Any]) -> str | None:
    mode = arguments.get("mode", "adaptive")
    root = arguments.get("root", "")
    if mode not in PREPROCESS_STATUS_MODES:
        return "preprocess_status mode must be adaptive, all_projects or vector_coverage"
    if mode == "all_projects":
        if root not in ("", "."):
            return "all_projects does not accept a project root"
        limit, offset = arguments.get("limit", 4), arguments.get("offset", 0)
        revision = arguments.get("expected_revision")
        if type(limit) is not int or not 1 <= limit <= 100:
            return "all_projects limit must be an integer from 1 to 100"
        if type(offset) is not int or not 0 <= offset < MAX_PAGE_WINDOW:
            return "all_projects offset must be within the bounded MCP page window"
        if offset and revision is None:
            return "expected_revision=inventory_revision is required for a nonzero all_projects offset"
        if revision is not None and (not isinstance(revision, str) or re.fullmatch(r"[0-9a-f]{64}", revision) is None):
            return "expected_revision must be a lowercase inventory SHA-256 digest"
    else:
        if not _explicit_repository_root(root):
            return "preprocess_status requires an explicit absolute project root outside all_projects mode"
        if "limit" in arguments or arguments.get("offset", 0) != 0 or "expected_revision" in arguments:
            return "limit, offset and expected_revision are only valid for all_projects mode"
    return None


def batch_replace_argument_error(edits: Any) -> str | None:
    """Canonical edit shape, checked before any repository or HTTP work."""
    if not isinstance(edits, list) or not edits:
        return "edits must be a non-empty list of replacement operations"
    canonical = {"path", "old", "new", "expected_sha256"}
    retired = {"file", "target", "target_content", "replacement", "replacement_content",
               "expected_sha", "old_text", "new_text"}
    for index, edit in enumerate(edits):
        field = f"edits[{index}]"
        if not isinstance(edit, dict):
            return f"{field} must be an object with path, old and new"
        legacy = sorted(retired.intersection(edit))
        if legacy:
            return f"{field} uses retired fields ({', '.join(legacy)}); update to path, old, new, optional expected_sha256"
        if set(edit) - canonical:
            return f"{field} accepts only path, old, new and optional expected_sha256"
        path, old, new = edit.get("path"), edit.get("old"), edit.get("new")
        if not isinstance(path, str) or not path or "\x00" in path:
            return f"{field}.path must be a non-empty path string"
        if not isinstance(old, str) or not old:
            return f"{field}.old must be non-empty exact existing text"
        if not isinstance(new, str):
            return f"{field}.new must be replacement text; empty string deletes"
        if "expected_sha256" in edit:
            digest = edit["expected_sha256"]
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                return f"{field}.expected_sha256 must be a 64-digit hexadecimal digest"
    return None


def batch_replace_request_error(arguments: dict[str, Any]) -> str | None:
    if "staged" in arguments:
        return "staged is retired for batch_replace; use dry_run=true to preview"
    if "dry_run" in arguments and type(arguments["dry_run"]) is not bool:
        return "dry_run must be boolean"
    owner, lease_id = arguments.get("owner"), arguments.get("lease_id")
    if ("owner" in arguments) != ("lease_id" in arguments):
        return "owner and lease_id must be supplied together"
    if "owner" in arguments and any(
        not isinstance(value, str) or not value or value != value.strip() or "\x00" in value
        for value in (owner, lease_id)
    ):
        return "owner and lease_id must be non-empty canonical strings"
    return batch_replace_argument_error(arguments.get("edits"))


def validate_operation_arguments(
    tool: str,
    action: Any,
    arguments: dict[str, Any],
    *,
    features: Any = None,
) -> str | None:
    """Validate supported action, per-action required fields, and declared JSON types."""
    contract = operation_contract(tool)
    if contract is None:
        return f"no operation contract is registered for {tool!r}"
    available_actions, enabled_requirements = _schema_cache_inputs(tool, features)
    if not isinstance(action, str) or action not in available_actions:
        supported = ", ".join(available_actions)
        return f"invalid action for {tool}: expected one of {supported}"
    response_limit = arguments.get("max_response_tokens")
    if type(response_limit) is int and response_limit < 128:
        return f"max_response_tokens must be >= 128 for action='{action}'"
    if tool == "local_ai_work" and action == "submit" and arguments.get("mode", "bounded") != "bounded":
        return "local_ai_work submit requires mode='bounded'"
    if tool == "local_ai_repo" and arguments.get("mode") == "ast" and action != "review_diff":
        return "mode='ast' requires action='review_diff'"
    # MCP adapters may materialize optional Python signature defaults even
    # when the caller omitted them. Treat None as absence; a supplied budget
    # object remains action-scoped and is rejected where unsupported.
    if arguments.get("execution_budget") is not None:
        error = execution_budget_argument_error(tool, action, arguments["execution_budget"])
        if error:
            return error
        if tool == "local_ai_repo" and action == "search" and arguments.get("summarize_results"):
            return "execution_budget cannot cover client-side search plus summary; request each server operation separately"

    if tool == "local_ai_task" and action == "hardware_benchmark" and arguments.get("context_tokens") is not None:
        context = arguments["context_tokens"]
        if type(context) is not int or not (4096 <= context <= 32768 or context in (65536, 131072, 262144)):
            return "hardware_benchmark context_tokens must be 4096..32768 or an exact native 65536/131072/262144"

    if tool == "local_ai_repo" and action == "preprocess_status":
        error = _preprocess_status_argument_error(arguments)
        if error:
            return error
    if tool == "local_ai_repo" and action in (*PREPROCESS_LIFECYCLE_ACTIONS, *REPO_COHORT_ROOT_ACTIONS, "pipeline") and not _explicit_repository_root(arguments.get("root")):
        return f"{action} requires an explicit absolute project root"
    if tool == "local_ai_repo" and action == "test_matrix" and "changed_paths" in arguments:
        paths = arguments["changed_paths"]
        if not isinstance(paths, list) or len(paths) > 40 or any(
            not isinstance(path, str) or not path.strip() or "\x00" in path for path in paths
        ):
            return "test_matrix changed_paths must contain at most 40 non-empty paths"
    if tool == "local_ai_repo" and action != "preprocess_status" and arguments.get("mode") in ("all_projects", "vector_coverage"):
        return "all_projects and vector_coverage modes require preprocess_status"
    if tool == "local_ai_repo" and action == "dead_code" and "max_tokens" in arguments:
        return "dead_code max_tokens selector is retired; use limit=1..200"
    if tool == "local_ai_repo" and action == "context_budget":
        if "query" in arguments:
            return "context_budget query selector is retired; use path"
        if "max_tokens" in arguments and (
            type(arguments["max_tokens"]) is not int or not 1 <= arguments["max_tokens"] <= 100000
        ):
            return "context_budget max_tokens must be an integer from 1 to 100000"
    if tool == "local_ai_repo" and action == "patch":
        error = patch_code_argument_error(arguments.get("old_code"), arguments.get("new_code"))
        if error:
            return error
    if tool == "local_ai_repo" and action == "semantic_diff":
        if "diff" in arguments:
            return "semantic_diff diff selector is retired; use call_graph_diff for a repository diff"
        if not isinstance(arguments.get("old_code"), str) or not isinstance(arguments.get("new_code"), str):
            return "semantic_diff requires both old_code and new_code strings"
    if tool == "local_ai_repo" and action in REPO_CROSS_PROJECT_ACTIONS and "project_roots" in arguments:
        roots = arguments["project_roots"]
        if (not isinstance(roots, list) or not 1 <= len(roots) <= 128
                or any(not _explicit_repository_root(item) for item in roots)
                or len(set(roots)) != len(roots)):
            return "project_roots must contain 1..128 unique absolute project paths including root"
    if tool == "local_ai_repo" and action == "review_diff":
        error = review_diff_mode_argument_error(arguments.get("mode", "adaptive"), arguments.get("task"))
        if error:
            return error
        root, diff = arguments.get("root", ""), arguments.get("diff")
        if not _explicit_repository_root(root) and not (
            root in ("", ".") and isinstance(diff, str) and diff.strip()
        ):
            return "review_diff requires an explicit absolute project root or supplied diff"

    scoped_fields = _ACTION_SCOPED_FIELDS.get(tool, {})
    properties = _cached_operation_parameters_schema(
        tool, available_actions, enabled_requirements,
    ).get("properties", {})

    if isinstance(properties, dict):
        unknown = sorted(set(arguments) - set(properties))
        if unknown:
            if tool == "local_ai_task" and action == "compress" and unknown[0] == "input":
                return "unexpected argument for local_ai_task: input; use text for source and task for instructions"
            return f"unexpected argument for {tool}: {unknown[0]}"

    action_contract = contract["actions"][action]
    if tool == "local_ai_repo" and action == "batch_replace":
        error = batch_replace_request_error(arguments)
        if error:
            return error
    allowed = action_contract.get("allowed")
    if allowed is not None:
        common = set(_RESPONSE_BUDGET_PROPERTIES) | {"extra_fields", contract["selector_field"]}
        unexpected = sorted(set(arguments) - set(allowed) - common)
        if unexpected:
            field = unexpected[0]
            scoped_for_field = scoped_fields.get(field)
            detail = ""
            if scoped_for_field is not None:
                scoped_names = sorted(set(available_actions) & set(scoped_for_field))
                if scoped_names:
                    detail = f" (omit {field} for action='{action}'; valid only for: {', '.join(scoped_names)})"
            if not detail:
                allowed_list = ", ".join(sorted(set(allowed) | common))
                detail = f" (omit {field}; allowed for action='{action}': {allowed_list})"
            return f"{field} is not valid for action='{action}'{detail}"
    for field, scoped_actions in scoped_fields.items():
        if field in arguments and action not in scoped_actions:
            scoped_names = sorted(scoped_actions)
            if len(scoped_names) == 1:
                return f"{field} is only valid for action='{scoped_names[0]}'"
            return f"{field} is only valid for actions {scoped_names}"
    language_pattern = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")
    reserved_languages = {"*", "auto", "default", "unknown", "unspecified", "none"}
    if "language" in arguments:
        value = arguments["language"]
        # These operations infer a language when the caller omits it.
        automatic_language = (tool == "local_ai_repo" and action in {"resolve_imports", "circular_dependencies"}
                              and value == "auto")
        assist_any_language = (tool == "local_ai_task" and action == "assist"
                               and isinstance(value, str) and value in {"auto", "*"})
        if not (assist_any_language or automatic_language) and (not isinstance(value, str) or not language_pattern.fullmatch(value)
                                        or value.casefold() in reserved_languages):
            return "language must be an explicit language identifier"
    if "document_languages" in arguments:
        values = arguments["document_languages"]
        if not isinstance(values, dict) or len(values) > 4096:
            return "document_languages must be a mapping with at most 4096 paths"
        for path, value in values.items():
            if not isinstance(path, str) or not path.strip() or len(path) > 4096:
                return "document_languages keys must be non-empty paths of at most 4096 characters"
            if value is not None and (
                not isinstance(value, str) or not language_pattern.fullmatch(value)
                or value.casefold() in reserved_languages
            ):
                return "document_languages values must be explicit language identifiers or null"
    if tool == "local_ai_repo" and "evidence_gaps" in arguments:
        from .task_products import normalize_named_gaps
        try:
            normalize_named_gaps(arguments["evidence_gaps"], max_count=8)
        except ValueError as exc:
            return str(exc)
    if tool == "local_ai_coord" and action in {"memory_record", "memory_delete", "memory_promote"}:
        root = arguments.get("root")
        if not isinstance(root, str) or not root.strip():
            return f"root is required for action='{action}'"
        # A Windows client may supply a rooted drive or UNC path even when
        # contracts are inspected on Linux/macOS. Do not accept drive-relative
        # Windows paths such as C:work, which resolve against ambient cwd.
        if not (
            Path(root).expanduser().is_absolute()
            or PureWindowsPath(root).is_absolute()
        ):
            return f"root must be an absolute path for action='{action}'"
        scope = arguments.get("scope")
        if not isinstance(scope, str) or not scope:
            return f"scope is required for action='{action}'"
        if scope not in {"global", "repository", "clone", "worktree", "branch", "task", "session"}:
            return f"scope must use a canonical AgentScope value for action='{action}'"
        if scope == "repository":
            return (
                "repository memory must be published through /api/repo/knowledge/manage"
                if action == "memory_record"
                else "repository memory must be changed through /api/repo/knowledge/manage"
            )
        if action in {"memory_delete", "memory_promote"}:
            record_id = arguments.get("record_id")
            if not isinstance(record_id, str) or not record_id.strip():
                return f"record_id is required for action='{action}'"
        if action == "memory_promote":
            target_scope = arguments.get("target_scope")
            if not isinstance(target_scope, str) or target_scope not in {"global", "repository", "clone", "worktree", "branch", "task", "session"}:
                return "target_scope must use a canonical AgentScope value for action='memory_promote'"
            if target_scope == "repository":
                return "repository memory must be published through /api/repo/knowledge/manage"
    if tool == "local_ai_coord" and action == "memory_record":
        key = arguments.get("key")
        if not isinstance(key, str) or not key.strip():
            return "key must be a non-empty string for action='memory_record'"
        if not isinstance(arguments.get("value"), str):
            return "value must be a string for action='memory_record'"
    if tool == "local_ai_coord" and action in _MEMORY_ACTIONS:
        scope = arguments.get("scope")
        if scope not in (None, "", "global", "repository", *_MEMORY_SCOPE_IDENTITIES):
            return f"scope must use a canonical AgentScope value for action='{action}'"
        identity_field = _MEMORY_SCOPE_IDENTITIES.get(scope) if isinstance(scope, str) else None
        if scope in (None, ""):
            if any(field in arguments for field in _MEMORY_SCOPE_IDENTITIES.values()):
                return f"scope is required with memory identity fields for action='{action}'"
        else:
            for field in _MEMORY_SCOPE_IDENTITIES.values():
                if field != identity_field and field in arguments:
                    return f"{field} is not valid for scope='{scope}'"
            if identity_field:
                identity = arguments.get(identity_field)
                if (not isinstance(identity, str) or not identity or identity != identity.strip()
                        or "\x00" in identity):
                    return f"{identity_field} must be a non-empty canonical string for scope='{scope}'"
        if action == "memory_promote":
            target_scope = arguments.get("target_scope")
            target_id = arguments.get("target_scope_id")
            if "target_scope_id" in arguments and (
                not isinstance(target_id, str) or target_id != target_id.strip() or "\x00" in target_id
            ):
                return "target_scope_id must be a canonical string for action='memory_promote'"
            if target_scope in _MEMORY_SCOPE_IDENTITIES:
                if target_scope != scope and not target_id:
                    return "target_scope_id is required when changing to a named memory scope"
                if (target_scope == scope and "target_scope_id" in arguments
                        and target_id != arguments.get(identity_field or "")):
                    return "target_scope_id must match the current identity for same-scope confirmation"
            elif target_scope == "global" and target_id:
                return "global memory scope cannot have target_scope_id"
    if tool == "local_ai_repo" and action == "knowledge_query":
        query = arguments.get("query")
        limit = arguments.get("limit", 4)
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            return "knowledge_query requires nonempty query of at most 2000 characters"
        if type(limit) is not int or not 1 <= limit <= 8:
            return "knowledge_query limit must be between 1 and 8"
    if tool == "local_ai_repo" and action == "split_changes":
        error = split_changes_argument_error(arguments)
        if error:
            return error
    if tool == "local_ai_repo" and action == "structural_search":
        revision = arguments.get("expected_revision")
        if revision is not None and (
            not isinstance(revision, str) or len(revision) != 64
            or any(char not in "0123456789abcdef" for char in revision)
        ):
            return "expected_revision must be a lowercase 64-character SHA-256 digest"
    if tool == "local_ai_repo" and action == "context":
        if arguments.get("guarded") is True:
            task_id = arguments.get("task_id")
            if not isinstance(task_id, str) or not task_id.strip():
                return "guarded context requires a non-empty task_id"
        mode = arguments.get("mode", properties.get("mode", {}).get("default", "adaptive"))
        if mode != "adaptive":
            for field in ("path_hints", "directory_hints", "exclude_paths", "force_include_paths"):
                if field in arguments:
                    return f"{field} requires mode='adaptive' for action='context'"
    if tool == "local_ai_repo" and action == "api_spec":
        from .api_spec_page import api_spec_paging_error
        error = api_spec_paging_error(arguments.get("limit", 50), arguments.get("offset", 0),
                                      arguments.get("expected_revision"))
        if error:
            return error
    if tool == "local_ai_repo" and action in {"search", "code_index", "callers", "callees", "implementations"}:
        bounds_error = pagination_bounds_error(
            arguments.get("limit", properties.get("limit", {}).get("default", 24)),
            arguments.get("offset", properties.get("offset", {}).get("default", 0)),
        )
        if bounds_error:
            return bounds_error
    if tool == "local_ai_coord" and "attempt_fence" in arguments:
        error = _validate_nested_schema(
            arguments["attempt_fence"], properties["attempt_fence"], "attempt_fence", action,
        )
        if error:
            return error
    if tool == "local_ai_task" and action == "candidate_promote" and "approval_receipt" in arguments:
        receipt = arguments["approval_receipt"]
        receipt_schema = properties["approval_receipt"]
        error = _validate_nested_schema(receipt, receipt_schema, "approval_receipt", action)
        if error:
            return error
        for field, field_schema in receipt_schema["properties"].items():
            if "const" in field_schema and receipt[field] != field_schema["const"]:
                return f"approval_receipt.{field} must equal {field_schema['const']!r}"
            if "pattern" in field_schema and re.fullmatch(field_schema["pattern"], receipt[field]) is None:
                return f"approval_receipt.{field} must match its canonical format"
    if tool == "local_ai_coord" and action == "task_list":
        bounds_error = pagination_bounds_error(
            arguments.get("limit", 20),
            arguments.get("offset", 0),
        )
        if bounds_error:
            return bounds_error
    if tool == "local_ai_repo" and action == "hotspots":
        days = arguments.get("days", 30)
        limit = arguments.get("limit", 20)
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
            return "days must be an integer from 1 to 3650 for action='hotspots'"
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
            return "limit must be an integer from 1 to 50 for action='hotspots'"
    if tool == "local_ai_coord" and action.startswith("plan_"):
        from .repository_scope import canonical_repository_root
        if action != "plan_catalog":
            try:
                canonical_repository_root(arguments.get("root"))
            except ValueError as exc:
                return str(exc)
        if action == "plan_catalog":
            offset = arguments.get("offset", 0)
            limit = arguments.get("limit")
            if limit is not None and (type(limit) is not int or not 1 <= limit <= 32):
                return "Plan catalog limit must be an integer in 1..32"
            revision = arguments.get("state_revision", "")
            plan_offset = arguments.get("plan_offset", 0)
            plan_revision = arguments.get("plan_revision")
            if (type(plan_offset) is not int or not 0 <= plan_offset <= MAX_REGISTRY_OFFSET
                    or (plan_revision is not None and (not isinstance(plan_revision, str)
                        or len(plan_revision) != 64 or any(c not in "0123456789abcdef" for c in plan_revision)))
                    or bool(plan_offset) != bool(plan_revision) or (plan_offset and not revision)):
                return "A valid plan directory revision is required for catalog continuation"
            if type(offset) is not int or not 0 <= offset <= MAX_REGISTRY_OFFSET:
                return "Invalid registered plan catalog offset"
            if (not isinstance(revision, str) or (revision and
                    (len(revision) != 64 or any(c not in "0123456789abcdef" for c in revision)))
                    or (offset and not revision)):
                return "A valid registry revision is required for catalog continuation"
        if action == "plan_list":
            limit = arguments.get("limit", 50)
            if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
                return "limit must be an integer from 1 to 1000 for plan_list"
        if "expected_revision" in arguments:
            revision = arguments["expected_revision"]
            if not isinstance(revision, str) or not revision or revision != revision.strip():
                return "expected_revision must be a nonempty content revision string"
            if action == "task_checkpoint" and (
                len(revision) != 64 or any(char not in "0123456789abcdef" for char in revision)
            ):
                return "expected_revision must be a lowercase 64-character SHA-256 checkpoint digest"
    if tool == "local_ai_coord" and action == "operations_inventory":
        offset, limit = arguments.get("offset", 0), arguments.get("limit", 50)
        scope_offset, scope_end = arguments.get("scope_offset", 0), arguments.get("scope_end")
        registry_revision = arguments.get("registry_revision")
        if (type(scope_offset) is not int or not 0 <= scope_offset <= MAX_REGISTRY_OFFSET
                or scope_end is not None and (type(scope_end) is not int or not scope_offset < scope_end <= MAX_REGISTRY_OFFSET)
                or registry_revision is not None and (not isinstance(registry_revision, str) or len(registry_revision) != 64
                    or any(c not in "0123456789abcdef" for c in registry_revision))
                or (scope_offset or scope_end is not None) and not registry_revision):
            return "Invalid registered operation scope continuation"
        revision = arguments.get("state_revision")
        if revision is not None and (not isinstance(revision, str) or len(revision) != 64
                                     or any(c not in "0123456789abcdef" for c in revision)):
            return "Invalid registered operation scope revision"
        if not isinstance(arguments.get("kind"), str) or arguments["kind"] not in REGISTERED_OPERATION_KINDS:
            return "Invalid registered operation kind"
        if type(offset) is not int or not 0 <= offset <= MAX_REGISTRY_OFFSET or type(limit) is not int or not 1 <= limit <= 100:
            return "Invalid registered operation pagination"
        if "inventory_filters" in arguments:
            from .registered_operation_inventory import inventory_filter_query
            try:
                inventory_filter_query(arguments["kind"], arguments["inventory_filters"])
            except ValueError:
                return "Invalid registered operation filters"
    if tool == "local_ai_coord" and action == "task_sync":
        sync_action = arguments.get("sync_action", "export")
        if not isinstance(sync_action, str) or sync_action not in {"export", "import"}:
            return "sync_action must be 'export' or 'import' for action='task_sync'"
        if sync_action == "export" and "events" in arguments:
            return "events is only valid for sync_action='import'"
        if sync_action == "import":
            if "events" not in arguments:
                return "events is required for sync_action='import'"
            irrelevant = {"stream_id", "after_seq", "limit"} & set(arguments)
            if irrelevant:
                return f"{sorted(irrelevant)[0]} is not valid for sync_action='import'"
        limit = arguments.get("limit", 1000)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            return "limit must be an integer from 1 to 1000 for action='task_sync'"
    if tool == "local_ai_coord" and action == "negative_knowledge_find":
        for field in ("root", "query"):
            value = arguments.get(field, properties.get(field, {}).get("default"))
            if (
                not isinstance(value, str)
                or not value
                or value != value.strip()
                or "\x00" in value
            ):
                return f"{field} must be a canonical non-empty string for action='negative_knowledge_find'"
        limit = arguments.get("limit", 100)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            return "limit must be an integer from 1 to 100 for action='negative_knowledge_find'"
    if tool == "local_ai_coord" and action in {
        "negative_knowledge_preview", "negative_knowledge_record", "incident_decision",
    }:
        field = "fingerprint" if action == "incident_decision" else "record"
        if field in arguments:
            nested_schema = (
                _INCIDENT_RECORD_SCHEMA if action == "negative_knowledge_preview"
                else _NEGATIVE_KNOWLEDGE_RECORD_SCHEMA if action == "negative_knowledge_record"
                else properties[field]
            )
            nested_error = _validate_nested_schema(arguments[field], nested_schema, field, action)
            if nested_error:
                return nested_error
    if tool in {"local_ai_repo", "local_ai_artifact"} and action == "source":
        offset = arguments.get("source_offset" if tool == "local_ai_repo" else "offset", 0)
        if type(offset) is int and offset > 0:
            digest = arguments.get("expected_file_sha256")
            if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                return "expected_file_sha256 must be the returned file_sha256 for a source continuation"
    if tool == "local_ai_artifact" and action == "source" and "max_chars" in arguments:
        max_chars = arguments["max_chars"]
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 512 <= max_chars <= 12000:
            return "max_chars must be between 512 and 12000 for action='source'"
    if tool == "local_ai_coord" and action == "task_create":
        task_contract = arguments.get("contract")
        if not isinstance(task_contract, dict) or not isinstance(task_contract.get("goal"), str) or not task_contract["goal"].strip():
            return "task_create requires a contract with a non-empty goal"
        criteria = task_contract.get("acceptance_criteria")
        if "acceptance_criteria" in task_contract and (
            not isinstance(criteria, list)
            or any(not isinstance(item, str) or not item.strip() for item in criteria)
        ):
            return "acceptance_criteria must contain non-empty strings"
        from .agent_task_models import GoalContract

        try:
            GoalContract.from_dict(task_contract)
        except (TypeError, ValueError) as exc:
            return str(exc)
    for field in action_contract["required"]:
        if field not in arguments or (
            field in action_contract["non_empty"]
            and (
                not arguments[field]
                or isinstance(arguments[field], str) and not arguments[field].strip()
            )
        ):
            return f"{field} is required for action='{action}'"

    if tool == "local_ai_repo" and action not in _REPO_CONDITIONAL_ROOT_ACTIONS:
        raw_root = arguments.get("root")
        if not isinstance(raw_root, str) or not _explicit_repository_root(raw_root.strip()) or len(raw_root.strip()) > 4096:
            return f"{action} requires an explicit absolute repository root"
    if tool == "local_ai_repo" and action == "skeletonize":
        query, path = arguments.get("query"), arguments.get("path")
        if not isinstance(query, str) or not query.strip():
            if not isinstance(path, str) or not path.strip():
                return "skeletonize requires query code or a path"
            raw_root = arguments.get("root")
            if not isinstance(raw_root, str) or not _explicit_repository_root(raw_root.strip()) or len(raw_root.strip()) > 4096:
                return "indexed skeleton requires an explicit absolute project root"

    for field, value in arguments.items():
        non_finite_path = _non_finite_number_path(value, field)
        if non_finite_path is not None:
            return f"{non_finite_path} must be finite for action='{action}'"
        schema = properties.get(field) if isinstance(properties, dict) else None
        if not isinstance(schema, dict):
            continue
        if tool == "local_ai_repo" and action == "call_graph" and field == "depth":
            schema = {**schema, "maximum": _CALL_GRAPH_MAX_DEPTH}
        if tool == "local_ai_task" and action == "assist" and field == "purpose":
            purpose_error = assist_purpose_error(value)
            if purpose_error:
                return purpose_error
        expected = schema.get("type")
        if not _matches_json_type(value, expected):
            expected_types = expected if isinstance(expected, list) else [expected]
            expected_label = " or ".join(str(item) for item in expected_types)
            return f"{field} must be {expected_label} for action='{action}'"
        items_schema = schema.get("items")
        if isinstance(value, list) and isinstance(items_schema, dict):
            item_type = items_schema.get("type")
            if any(not _matches_json_type(item, item_type) for item in value):
                return f"{field} items must be {item_type} for action='{action}'"
        allowed_values = schema.get("enum")
        if allowed_values is not None and field != contract.get("selector_field"):
            if value not in allowed_values:
                values = ", ".join(str(item) for item in allowed_values)
                return f"{field} must be one of {values} for action='{action}'"
        if isinstance(value, str) and "minLength" in schema and len(value) < int(schema["minLength"]):
            return f"{field} must have at least {schema['minLength']} characters for action='{action}'"
        if isinstance(value, str) and "maxLength" in schema and len(value) > int(schema["maxLength"]):
            return f"{field} must have at most {schema['maxLength']} characters for action='{action}'"
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in schema and value < schema["minimum"]:
                return f"{field} must be >= {schema['minimum']} for action='{action}'"
            if "maximum" in schema and value > schema["maximum"]:
                return f"{field} must be <= {schema['maximum']} for action='{action}'"
        if isinstance(value, list):
            if "minItems" in schema and len(value) < int(schema["minItems"]):
                return f"{field} must have at least {schema['minItems']} items for action='{action}'"
            if "maxItems" in schema and len(value) > int(schema["maxItems"]):
                return f"{field} must have at most {schema['maxItems']} items for action='{action}'"
    if tool == "local_ai_repo" and "path_hints" in arguments:
        error = _validate_nested_schema(
            arguments["path_hints"], properties["path_hints"], "path_hints", action
        )
        if error:
            return error
    if tool == "local_ai_status":
        adoption_signal = arguments.get("adoption_signal", "")
        target_tool = arguments.get("target_tool", "")
        target_action = arguments.get("target_action", "")
        if adoption_signal == "bypassed":
            if not target_tool or not target_action:
                return "bypass report requires supported target_tool and safe target_action"
            if target_action not in operation_actions(target_tool):
                return f"target_action is not supported for target_tool='{target_tool}'"
        elif target_tool or target_action:
            return "target_tool requires adoption_signal='bypassed'"
    if tool == "local_ai_coord" and action == "task_rollback" and "reason" in arguments:
        if not isinstance(arguments["reason"], str) or not arguments["reason"].strip():
            return "reason must be nonempty text for action='task_rollback'"
    if tool == "local_ai_coord" and action == "ask":
        question_id = arguments.get("question_id", "")
        question = arguments.get("question", "")
        if not question_id.strip() and not question.strip():
            return "question or question_id is required for action='ask'"
        if arguments.get("task_id") and "session_id" in arguments:
            return "task-scoped questions must not include session_id"
        if not arguments.get("task_id") and not arguments.get("session_id"):
            return "task_id or session_id is required for action='ask'"
    if tool == "local_ai_coord" and action == "verify_receipt":
        receipt = arguments.get("receipt")
        if not isinstance(receipt, dict):
            return "receipt must be an object for action='verify_receipt'"
        receipt_schema = contract.get("properties", {}).get("receipt", {})
        error = _validate_nested_schema(receipt, receipt_schema, "receipt", action)
        if error:
            return error
        for field in ("task_id", "criterion"):
            if not receipt[field].strip():
                return f"receipt.{field} is required for action='verify_receipt'"
        if receipt["passed"]:
            evidence_id = receipt.get("evidence_id")
            if not isinstance(evidence_id, str) or not evidence_id.strip():
                return "receipt.evidence_id is required for passed verification receipts"
    if tool == "local_ai_task" and action == "assist":
        return _assist_argument_error(arguments, features)
    return None


for _tool_name, _tool in OPERATION_CONTRACTS.items():
    for _action_name, _action in _tool["actions"].items():
        _action["input_schema"] = operation_input_schema(_tool_name, _action_name)
        _action["output_schema"] = operation_output_schema(_tool_name, _action_name)
