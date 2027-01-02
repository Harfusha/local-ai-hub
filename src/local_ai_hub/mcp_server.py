from __future__ import annotations

if __name__ == "__main__":
    # Tool handlers import the canonical module to share one set of runtime services.
    from local_ai_hub.mcp_server import main as _main

    _main()
    raise SystemExit(0)

from .mcp_context_guard import _guarded_context_input, _guarded_field_is_safe  # noqa: F401

import atexit
import asyncio
import copy
import contextvars
import functools
import hashlib  # noqa: F401
import inspect
import json  # noqa: F401
import logging
import math
import ntpath
import os
import queue  # noqa: F401
import re
import threading
from concurrent.futures import ThreadPoolExecutor as ThreadPoolExecutor
import time  # noqa: F401
import uuid  # noqa: F401
from collections import OrderedDict
from collections.abc import Mapping  # noqa: F401
from pathlib import Path, PureWindowsPath  # noqa: F401
from typing import Any, Callable, Literal, Sequence, TYPE_CHECKING, TypeAlias
from urllib.parse import quote as quote

from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT, HubClient
from local_ai_hub.repository_scope import (
    RepositoryScopeError as RepositoryScopeError,
    canonical_repository_root as canonical_repository_root,
    reject_retired_tenancy_fields as reject_retired_tenancy_fields,
)
from local_ai_hub.compact import compact_result  # noqa: F401
from local_ai_hub.agent_diagnostics import (  # noqa: F401
    agent_response_budget_enabled,
    agent_diagnostics_enabled,
    detailed_diagnostics_enabled,
    project_agent_response,
    project_pubsub_poll_response,
    project_wait_event_response,
    project_status_response,
)
from local_ai_hub.agent_surface import diagnostic_mcp_operation, diagnostics_disabled_response  # noqa: F401
from local_ai_hub.response_budget import (
    LIFECYCLE_PROTECTED_KEYS,
    _CONTEXT_PROTECTED_KEYS,  # noqa: F401
    _budget_rejection,  # noqa: F401
    _reconcile_existing_budget,  # noqa: F401
    budget_response,  # noqa: F401
    delta_response,  # noqa: F401
    result_id,  # noqa: F401
)
from local_ai_hub.context_ledger import ContextLedger
from local_ai_hub.budget import RootFamilyBudget
from local_ai_hub.projection import AgentProjector
from local_ai_hub.config import load_config as load_config, load_mcp_config as _load_mcp_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import (
    HARDWARE_PROFILE_ORDER as HARDWARE_PROFILE_ORDER,
    MAX_EVENT_SEQUENCE as MAX_EVENT_SEQUENCE,
    MAX_REPO_PIPELINE_PARALLEL_STEPS as MAX_REPO_PIPELINE_PARALLEL_STEPS,
    REPO_PHASES as REPO_PHASES,
    REPO_PIPELINE_MUTATING_ACTIONS as REPO_PIPELINE_MUTATING_ACTIONS,
    contract_error,
    repo_pipeline_step_schema,
    validate_repo_pipeline_step as validate_repo_pipeline_step,
)
from local_ai_hub.ollama_subagents import OllamaSubagentCatalog
from local_ai_hub.process_utils import canonical_root, canonical_workspace_id as canonical_workspace_id, is_rooted_path
from local_ai_hub.token_accounting import account_projection, attach_accounting, context_digest, finalize_tool_accounting, json_tokens, pop_accounting, tool_request_tokens  # noqa: F401
from local_ai_hub.trace_context import efficiency_metadata, reset_metadata, set_metadata  # noqa: F401
from local_ai_hub.search_pagination import MAX_PAGE_SIZE, pagination_bounds_error as pagination_bounds_error  # noqa: F401
from local_ai_hub.search_modes import default_agent_search_mode as default_agent_search_mode
from local_ai_hub.adoption_metrics import AdoptionMetricsStore, AdoptionMetricsReporter
from local_ai_hub.endpoint_stats import BUCKET_INTERVALS, EndpointStatsStore
from local_ai_hub.state_lifecycle import ensure_state_version
from local_ai_hub.task_memory_wire import (
    restore_checkpoint_projection_fields as _restore_checkpoint_projection_fields,
    mcp_wire_tokens as _task_memory_mcp_wire_tokens,  # noqa: F401
    normalize_task_memory_response as _normalize_task_memory_response,  # noqa: F401
    task_memory_essential_response as _task_memory_essential_response,  # noqa: F401
    task_memory_original_tokens as _task_memory_original_tokens,  # noqa: F401
    task_memory_projection as _task_memory_projection,  # noqa: F401
    task_private_state_projection as _task_private_state_projection,  # noqa: F401
)
from local_ai_hub.routing import semantic_handoff_hint, targeted_semantic_handoff  # noqa: F401
from local_ai_hub import mcp_lifecycle_contracts
from local_ai_hub.mcp_tool_descriptions import (
    describe_artifact,
    describe_coord,
    describe_rag,
    describe_repo,
    describe_status,
    describe_task,
    describe_work,
)
from local_ai_hub.mcp_wire import (
    _build_mcp_budget_payload,
    _compact_mcp_call_tool,
    _mcp_bounded_error,
    _mcp_budget_payload,
    _mcp_task_memory_wire,
    _mcp_wire_view,
)
from local_ai_hub.json_utils import dumps as json_dumps
from local_ai_hub.mcp_normalization import _normalize_deterministic  # noqa: F401
from local_ai_hub.operation_contracts import (
    ASYNC_JOB_ACTIONS,
    _complex_review_available, _model_test_generation_available,
    _review_diff_constraint, _template_only_constraint,
    operation_contract,
    operation_actions,
    mcp_accounting_labels,
    operation_enabled as operation_enabled,
    operation_parameters_schema,
    operation_tool_output_schema,
    operation_tool_input_schema,
    validate_operation_arguments,  # noqa: F401
    validate_operation_call,  # noqa: F401
    validate_operation_output,  # noqa: F401
)
from local_ai_hub.state_paths import configured_state_dir
from local_ai_hub.semantic_quality import assess_semantic_result, constrain_semantic_quality  # noqa: F401
from local_ai_hub.evidence_contract import evidence_meta as evidence_meta
from local_ai_hub.telemetry import _safe_error_metadata  # noqa: F401
from local_ai_hub.operational_mode import (
    OperationalModeSnapshot,
    load_operational_mode,
    operational_mode_gate_error,
)

# Preserve the public configuration helper for callers of this module.
load_mcp_config = _load_mcp_config

try:
    from mcp.server.fastmcp import FastMCP
    import mcp.types as mcp_types
except ImportError:
    FastMCP = None  # type: ignore[assignment,misc]
    mcp_types = None  # type: ignore[assignment]

class _MissingMCP:
    """Import-safe stand-in used only when the optional MCP SDK is unavailable.

    Keeping module import side-effect free lets diagnostics, tests, and packaging
    tooling inspect the MCP surface without requiring the transport dependency.
    Actual server execution still fails fast with an actionable dependency error.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        self.tools: list[Any] = []

    def tool(self) -> Callable[[Any], Any]:
        def decorator(fn: Any) -> Any:
            self.tools.append(fn)
            return fn

        return decorator

    def run(self) -> None:
        raise SystemExit("Missing MCP dependency. Re-run setup or install requirements-core.txt")

# Module-level initialisation: FastMCP requires tool decorators at import
# time, so HubClient, config and projectors must be created here. Any failure
# produces a clear SystemExit instead of a confusing AttributeError later.
from .mcp_transport_identity import shared_http_bootstrap_active, shared_http_bootstrap_config

_SHARED_HTTP_TRANSPORT = shared_http_bootstrap_active()
_STATIC_SURFACE_ATTEMPTED = False
_STATIC_SURFACE_RECEIPT: dict[str, Any] | None = None
_STATIC_SURFACE_FEATURES: FeatureSet | None = None
_STATIC_SURFACE_LOCK = threading.Lock()
_STATIC_SURFACE_TASK: asyncio.Task[bool] | None = None
# A distinct active backend config cannot be adopted into a long-lived client.
# Retain only proven revocations; a reconnect owns new positive capability.
_STATIC_RECONNECT_REVISION: str | None = None
_STATIC_RECONNECT_OBSERVATION: dict[str, Any] | None = None
_STATIC_REVOKED_ACTIONS: dict[str, tuple[str, ...]] = {}
_STATIC_REVOKED_FIELDS: dict[str, tuple[str, ...]] = {}
_STATIC_REVOKED_JOBS: tuple[str, ...] = ()
_STATIC_REVOKED_REPO_VARIANTS: tuple[str, ...] = ()
_CATALOG_SCHEMA_RECEIPT: dict[str, Any] | None = None
_CATALOG_ACCOUNTING_ESTIMATE = 0
AGENT_NAME = "agent" if _SHARED_HTTP_TRANSPORT else os.environ.get("LOCAL_AI_AGENT", "agent")
_workspace = canonical_root(Path.cwd())
if "LOCAL_AI_TENANT" in os.environ:
    raise SystemExit("LOCAL_AI_TENANT is retired; this installation has one local owner")
CONFIG_PATH = os.environ.get("LOCAL_AI_CONFIG")
_CURRENT_OPERATIONAL_CONTEXT: contextvars.ContextVar[tuple[str, bool]] = contextvars.ContextVar(
    "mcp_operational_context", default=("", True)
)






from .mcp_client_adapter import (
    _MCPHubClientAdapter as _MCPHubClientAdapter,
    _MCPHubClientPostProxy as _MCPHubClientPostProxy,
)

from local_ai_hub.mcp_response_budget import (
    _batch_items_retained as _batch_items_retained,  # noqa: F401
    _bound_context_json as _bound_context_json,  # noqa: F401
    _code_index_page_with_prefix as _code_index_page_with_prefix,  # noqa: F401
    _code_index_prefix_fitting as _code_index_prefix_fitting,  # noqa: F401
    _context_delta_budget_error as _context_delta_budget_error,  # noqa: F401
    _context_input_error as _context_input_error,  # noqa: F401
    _explicit_budget_rejection as _explicit_budget_rejection,  # noqa: F401
    _relation_page_with_prefix as _relation_page_with_prefix,  # noqa: F401
    _relation_prefix_fitting as _relation_prefix_fitting,  # noqa: F401
    _response_budget as _response_budget,  # noqa: F401
    _reuse_state as _reuse_state,  # noqa: F401
    _search_page_with_prefix as _search_page_with_prefix,  # noqa: F401
    _search_prefix_fitting as _search_prefix_fitting,  # noqa: F401
    _subminimum_budget_rejection as _subminimum_budget_rejection,  # noqa: F401
    _validate_context_pack_inputs as _validate_context_pack_inputs,  # noqa: F401
)

def _build_mcp_client(config_path: str | None, *, loaded_config: dict[str, Any] | None = None) -> _MCPHubClientAdapter:
    client = HubClient(config_path=config_path, auto_start=True, _loaded_config=loaded_config)
    if _SHARED_HTTP_TRANSPORT:
        client.agent = "generic_mcp"
    return _MCPHubClientAdapter(client)


def _classify_mcp_operation(tool_name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
    from .search_modes import is_lexical_repository_search
    if tool_name == "local_ai_status":
        action = arguments.get("detail", "brief")
    else:
        action = arguments.get("action", tool_name)
    if not isinstance(action, str):
        action = ""
    if tool_name == "local_ai_task" and action in {"status", "wait", "result", "cancel"}:
        return f"async_job_{action}", False
    if tool_name == "local_ai_task" and action in {"route", "compress"}:
        # Optional model calls are gated by the service after deterministic work.
        return action, False
    if ((tool_name == "local_ai_work" and action == "get")
            or (tool_name == "local_ai_task" and action == "prompt_eval")):
        # Match the HTTP gateway's restricted-mode reads. A retained work
        # receipt and pure template substitution do not admit model work.
        return action, False
    if tool_name == "local_ai_coord" and action == "plan_board_view":
        from .operational_mode import scoped_plan_board_read
        return action, not scoped_plan_board_read(arguments)
    if tool_name == "local_ai_coord" and action == "plan_validate":
        from .operational_mode import scoped_plan_execution_read
        return action, not scoped_plan_execution_read(arguments)
    if tool_name == "local_ai_repo" and action == "preprocess_status":
        # Vector coverage explicitly scans stored embeddings. Ordinary status
        # and the paged project inventory do not.
        return action, arguments.get("mode") not in (None, "adaptive", "all_projects")
    if tool_name == "local_ai_repo" and action == "generate_tests" and arguments.get("template_only") is True:
        return action, False
    if tool_name == "local_ai_repo" and action == "review_diff" and arguments.get("mode") == "ast":
        # The explicit AST route does not dispatch a text model.
        return action, False
    lightweight_read = (
        tool_name == "local_ai_artifact"
        or (tool_name == "local_ai_coord" and action in {"plan_catalog", "operations_inventory"})
        or (tool_name == "local_ai_status" and action == "brief")
        or (tool_name == "local_ai_repo" and (
            # Source is the same authorized, bounded, local file read as the
            # artifact source action; neither form can dispatch a model.
            action in {"map", "code_index", "git_status", "source"} or
            (action == "search" and is_lexical_repository_search(arguments))
        ))
    )
    return action, not lightweight_read


def _operational_mode_rejection(
    action: str, *, requires_heavy_work: bool = True,
) -> dict[str, Any] | None:
    try:
        snapshot = load_operational_mode(configured_state_dir(CFG, create=False))
    except Exception:
        snapshot = OperationalModeSnapshot(
            "maintenance", 0, None, degraded=True,
            error="operational mode state is unavailable",
        )
    if (
        snapshot.mode == "gaming"
        and not snapshot.degraded
        and bool(getattr(FEATURES, "speculative_lint", False))
        and action == "speculative_lint"
    ):
        return None
    rejected = operational_mode_gate_error(
        snapshot, action, requires_heavy_work=requires_heavy_work,
    )
    return None if rejected is None else {**rejected, "operation_not_started": True, "outcome_unknown": False}


ADOPTION_METRICS: AdoptionMetricsStore | None
ENDPOINT_STATS: EndpointStatsStore | None

try:
    owned_config = shared_http_bootstrap_config()
    if owned_config is not None:
        owner_path = owned_config.get("_config_path")
        if not isinstance(owner_path, str) or not owner_path:
            raise RuntimeError("HTTP MCP owner configuration differs")
        # Supervisor selection is authoritative, not an ambient stdio
        # environment variable that may name another installation.
        CONFIG_PATH = owner_path
        CLIENT = _build_mcp_client(CONFIG_PATH, loaded_config=owned_config)
    else:
        CLIENT = _build_mcp_client(CONFIG_PATH)
    # HubClient already resolved the selected configuration once. For stdio
    # it is intentionally deferred, including auto; the actual running Hub
    # owns physical profile selection. Shared HTTP adopts its supervisor's
    # effective snapshot without another read or probe.
    CFG = dict(CLIENT.config)
    atexit.register(CLIENT.close)
    FEATURES = FeatureSet.from_config(CFG)
    MCP_CFG = CFG.get("mcp", {})
    PROJECTOR = AgentProjector(CFG)
    PROFILE_CATALOG = OllamaSubagentCatalog(CFG)
    MAX_TEXT = int(MCP_CFG.get("compact_max_text_chars", 6000))
    MAX_EVIDENCE = int(MCP_CFG.get("compact_max_evidence", 16))
    LEAN_SCHEMAS = bool(MCP_CFG.get("lean_schemas", True))
    RESPONSE_BUDGET_CFG = MCP_CFG.get("response_budget", {}) if isinstance(MCP_CFG.get("response_budget", {}), dict) else {}
    RESPONSE_BUDGET_ENABLED = bool(RESPONSE_BUDGET_CFG.get("enabled", True))
    RESPONSE_DEFAULT_TOKENS = max(128, int(RESPONSE_BUDGET_CFG.get("default_tokens", 8192)))
    RESPONSE_TOOL_TOKENS = RESPONSE_BUDGET_CFG.get("tool_tokens", {}) if isinstance(RESPONSE_BUDGET_CFG.get("tool_tokens", {}), dict) else {}
    RESPONSE_REUSE_LIMIT = max(16, int(RESPONSE_BUDGET_CFG.get("reuse_cache_size", 256)))
    CONTEXT_LEDGER = ContextLedger(max_entries=int(RESPONSE_BUDGET_CFG.get("ledger_size", 512)))
    ROOT_FAMILY_BUDGET = RootFamilyBudget(
        default_limit=int(CFG.get("workflow", {}).get("root_family_token_budget", 0) or 0),
        max_active_scopes=int(CFG.get("workflow", {}).get("root_family_max_active_scopes", 1) or 1),
    )
    _mcp_state_dir = configured_state_dir(CFG)
    ensure_state_version(_mcp_state_dir)
    # These stores are observability only. Storage failures must not stop tools
    # or turn a completed request into a failed MCP response.
    try:
        ADOPTION_METRICS = AdoptionMetricsStore(_mcp_state_dir)
    except Exception as metrics_exc:
        logging.getLogger("local_ai_hub.mcp_server").warning(
            "adoption metrics unavailable: %s", metrics_exc,
        )
        ADOPTION_METRICS = None
    try:
        ENDPOINT_STATS = EndpointStatsStore(_mcp_state_dir)
    except Exception as stats_exc:
        logging.getLogger("local_ai_hub.mcp_server").warning(
            "endpoint statistics unavailable: %s", stats_exc,
        )
        ENDPOINT_STATS = None
except Exception as _init_exc:  # pragma: no cover
    import logging
    import sys
    logging.getLogger("local_ai_hub.mcp_server").critical("MCP server init failed: %s", _init_exc, exc_info=True)
    sys.stderr.write(f"[local-ai-hub] MCP server init failed: {_init_exc}\n")
    raise SystemExit(1) from _init_exc


def _close_endpoint_stats() -> None:
    """Close the MCP process-owned endpoint writer before interpreter teardown."""
    store = ENDPOINT_STATS
    close = getattr(store, "close", None)
    if callable(close):
        close()


atexit.register(_close_endpoint_stats)

_ADOPTION_REPORTER = AdoptionMetricsReporter(
    lambda store: ADOPTION_METRICS is store and detailed_diagnostics_enabled(CFG),
)
atexit.register(_ADOPTION_REPORTER.close)


def _timeout(kind: str) -> float:
    defaults = {"quick": 180.0, "job_control": 15.0, "state_control": 15.0, "job_submit": 30.0, "context": 600.0, "model": 600.0, "long": 600.0}
    return max(1.0, float(MCP_CFG.get(f"{kind}_timeout_seconds", defaults[kind])))


def _client_root(r: str = "") -> str:
    # Only an intentionally omitted/relative root follows the existing adapter
    # workspace policy. A failed explicit resolution never substitutes cwd.
    if r is not None and not isinstance(r, (str, Path)):
        raise ClientRootResolutionError("repository root must be a path string")
    cleaned = str(r or "").strip()
    if not cleaned or cleaned == ".":
        return _workspace
    if "\x00" in cleaned or len(cleaned) > 4096:
        raise ClientRootResolutionError("repository root is invalid")
    try:
        p = Path(cleaned)
        if not is_rooted_path(cleaned):
            return canonical_root(Path(_workspace) / p)
        # Preserve *absolute* foreign-platform roots without rebasing them on
        # local cwd. A drive-relative or root-only Windows spelling is not an
        # absolute repository root and must not be reinterpreted.
        if not p.is_absolute():
            if not PureWindowsPath(cleaned).is_absolute():
                raise ClientRootResolutionError("repository root must be absolute")
            return cleaned.replace("\\", "/")
        return canonical_root(p)
    except ClientRootResolutionError:
        raise
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise ClientRootResolutionError("repository root cannot be resolved") from exc








if FastMCP is not None:
    class _LocalMCP(FastMCP):
        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            # Preserve the caller's fields before MCP materializes signature defaults.
            token = _CURRENT_MCP_CALL_ARGUMENTS.set((name, dict(arguments)))
            try:
                return await super().call_tool(name, arguments)
            finally:
                _CURRENT_MCP_CALL_ARGUMENTS.reset(token)

    mcp: Any = _LocalMCP("Local AI Hub (compact)")
else:
    mcp = _MissingMCP("Local AI Hub (compact)")


# ---------------------------------------------------------------------------
# Dynamic tool description builders — read FEATURES (from config) at import
# time so tool schemas reflect only the active backends.
# ---------------------------------------------------------------------------

from local_ai_hub.mcp_repo_input import (
    _bounded_search_summary_input as _bounded_search_summary_input,  # noqa: F401
    _normalize_repo_search_path_hints as _normalize_repo_search_path_hints,  # noqa: F401
    _repository_search_assist_input as _repository_search_assist_input,  # noqa: F401
    _validate_search_summary_citations as _validate_search_summary_citations,  # noqa: F401
)

def _actions_note(actions: Sequence[str]) -> str:
    """Expose the action surface supported by this installation's feature gates."""
    return f" Supported actions: {', '.join(actions)}." if actions else " No actions are enabled."


def _plan_coord_note() -> str:
    """Explain the plan workflow only when its actions are exposed by this installation."""
    supported = set(FEATURES.supported_coord_actions())
    plan_actions = {"plan_list", "plan_get", "plan_board_view", "plan_task_edit"}
    if plan_actions.issubset(supported):
        return (
            " For existing project plans, use plan_list, plan_get, and plan_board_view; "
            "edit a task with plan_task_edit and the current expected_revision."
        )
    return ""


def _specialized_note(tool_name: str) -> str:
    """Expose enabled feature-specific triggers alongside compact tool names."""
    notes = [line[2:] for line in FEATURES.specialized_trigger_lines() if f"`{tool_name}" in line]
    return f" Specialized triggers: {'; '.join(notes)}." if notes else ""


def _desc_status() -> str:
    return describe_status(_specialized_note)



def _desc_task(features: FeatureSet | None = None) -> str:
    snapshot = FEATURES if features is None else features
    return describe_task(
        snapshot,
        LEAN_SCHEMAS,
        _actions_note,
        mcp_lifecycle_contracts.semantic_handoff_contract,
        _specialized_note,
    )


def _current_catalog_actions(tool_name: str, features: FeatureSet) -> tuple[str, ...]:
    revoked = _STATIC_REVOKED_ACTIONS.get(tool_name, ())
    actions = tuple(action for action in operation_actions(tool_name, features) if action not in revoked)
    if tool_name == "local_ai_task" and _STATIC_REVOKED_JOBS and "submit" in actions:
        if not any(features.async_job_action_enabled(job) and job not in _STATIC_REVOKED_JOBS
                   for job in ASYNC_JOB_ACTIONS):
            actions = tuple(action for action in actions if action != "submit")
    return actions


def _repo_variant_revoked(arguments: dict[str, Any]) -> bool:
    action = arguments.get("action")
    return (
        action == "review_diff" and action in _STATIC_REVOKED_REPO_VARIANTS and arguments.get("mode", "adaptive") != "ast"
        or action == "generate_tests" and action in _STATIC_REVOKED_REPO_VARIANTS and arguments.get("template_only") is not True
    )


def _catalog_reconnect_error(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
    revoked = _STATIC_REVOKED_ACTIONS.get(tool_name, ())
    fields = _STATIC_REVOKED_FIELDS.get(tool_name, ())
    if not (revoked or fields or tool_name == "local_ai_task" and _STATIC_REVOKED_JOBS
            or tool_name == "local_ai_repo" and _STATIC_REVOKED_REPO_VARIANTS):
        return None
    contract = operation_contract(tool_name)
    if contract is None:
        return None
    selector = contract["selector_field"]
    default = contract["properties"].get(selector, {}).get("default", contract.get("default_action"))
    action = arguments.get(selector, default)
    blocked = (isinstance(action, str) and action in revoked) or any(field in arguments for field in fields)
    if not blocked and tool_name == "local_ai_task" and action == "submit":
        job = arguments.get("job_action", "reason")
        blocked = isinstance(job, str) and job in _STATIC_REVOKED_JOBS
    if not blocked and tool_name == "local_ai_repo":
        blocked = _repo_variant_revoked(arguments)
        if not blocked and action == "pipeline":
            steps = arguments.get("steps")
            blocked = isinstance(steps, list) and any(
                isinstance(step, dict) and (step.get("action") in revoked
                    or any(field in step for field in fields) or _repo_variant_revoked(step))
                for step in steps
            )
    if not blocked:
        return None
    return {"success": False, "status_code": 409, "terminal": True, "retryable": False,
            "error_code": "capability_reconnect_required", "operation_not_started": True,
            "outcome_unknown": False,
            "error": "The active Hub configuration disabled this action; reconnect the MCP session to refresh capabilities."}


def _catalog_condition(schema: dict[str, Any], action: str, constraint: dict[str, Any], *, compact: bool = False) -> None:
    rule = {"if": {"properties": {"action": {"const": action}}, "required": ["action"]}, "then": constraint}
    target = schema if not compact else schema.setdefault("then", {})
    if compact:
        schema.setdefault("if", {})
    target.setdefault("allOf", []).append(rule)


def _narrow_repo_pipeline_schema(step_schema: dict[str, Any], features: FeatureSet) -> dict[str, Any]:
    properties = step_schema.get("properties", {})
    for field in _STATIC_REVOKED_FIELDS.get("local_ai_repo", ()):
        properties.pop(field, None)
    selector = properties.get("action")
    if isinstance(selector, dict):
        allowed = _current_catalog_actions("local_ai_repo", features)
        selector["enum"] = [action for action in selector.get("enum", ()) if action in allowed]
    for variant, constraint in (
        ("review_diff", {"required": ["mode"], "properties": {"mode": {"enum": ["ast"]}}}),
        ("generate_tests", _template_only_constraint()),
    ):
        if variant in _STATIC_REVOKED_REPO_VARIANTS:
            _catalog_condition(step_schema, variant, constraint)
    return step_schema


def _live_input_schema(tool_name: str, features: FeatureSet) -> dict[str, Any]:
    schema = operation_tool_input_schema(
        tool_name, features, compact=_client_adapter.capabilities.compact_mcp_schemas,
    )
    actions = _current_catalog_actions(tool_name, features)
    for field in _STATIC_REVOKED_FIELDS.get(tool_name, ()):
        schema["properties"].pop(field, None)
    compact = _client_adapter.capabilities.compact_mcp_schemas
    if tool_name in _STATIC_REVOKED_ACTIONS or tool_name == "local_ai_task" and _STATIC_REVOKED_JOBS:
        selector = operation_contract(tool_name)["selector_field"]
        schema["properties"][selector]["enum"] = list(actions)
    if tool_name == "local_ai_repo":
        for variant, constraint in (
            ("review_diff", _review_diff_constraint(False)),
            ("generate_tests", _template_only_constraint()),
        ):
            if variant in _STATIC_REVOKED_REPO_VARIANTS and variant in actions:
                _catalog_condition(schema, variant, constraint, compact=compact)
        steps = schema.get("properties", {}).get("steps", {}).get("items")
        if isinstance(steps, dict) and (_STATIC_REVOKED_ACTIONS.get(tool_name)
                or _STATIC_REVOKED_FIELDS.get(tool_name) or _STATIC_REVOKED_REPO_VARIANTS):
            _narrow_repo_pipeline_schema(steps, features)
    if tool_name == "local_ai_task":
        jobs = schema.get("properties", {}).get("job_action")
        if _STATIC_REVOKED_JOBS and isinstance(jobs, dict):
            if "submit" not in actions:
                schema["properties"].pop("job_action", None)
            else:
                jobs["enum"] = [job for job in jobs.get("enum", ()) if job not in _STATIC_REVOKED_JOBS]
                if "reason" in _STATIC_REVOKED_JOBS:
                    jobs.pop("default", None)
                    _catalog_condition(schema, "submit", {"required": ["job_action"]}, compact=compact)
        schema.setdefault("properties", {})["request_id"] = {
            "type": "string", "default": "",
            "description": "Stable async-job idempotency key and request correlation ID.",
        }
        non_async_actions = sorted(
            set(_current_catalog_actions(tool_name, features)) - {"submit", "status", "wait", "result", "cancel"}
        )
        if non_async_actions:
            schema.setdefault("if", {})
            schema.setdefault("then", {}).setdefault("allOf", []).append({
                "if": {"properties": {"action": {"enum": non_async_actions}}, "required": ["action"]},
                "then": {"not": {"required": ["request_id"]}},
            })
    return schema


def _remember_catalog_schemas(fresh: FeatureSet, registered_tools: dict[str, Any],
                              actions: dict[str, tuple[str, ...]], schemas: dict[str, Any]) -> None:
    """One detached comparison receipt; never alias FastMCP's mutable parameters."""
    global _CATALOG_SCHEMA_RECEIPT
    try:
        _CATALOG_SCHEMA_RECEIPT = {
            "features": copy.deepcopy(vars(fresh)),
            "adapter": _client_adapter,
            "compact": _client_adapter.capabilities.compact_mcp_schemas,
            "lean": LEAN_SCHEMAS,
            "registered": dict(registered_tools),
            "actions": dict(actions),
            "schemas": copy.deepcopy(schemas),
            "reconnect": _STATIC_RECONNECT_REVISION,
            "revoked_fields": dict(_STATIC_REVOKED_FIELDS),
            "revoked_jobs": _STATIC_REVOKED_JOBS,
            "revoked_variants": _STATIC_REVOKED_REPO_VARIANTS,
        }
    except Exception:
        # Comparison reuse is optional, not part of feature authority.
        _CATALOG_SCHEMA_RECEIPT = None


def _publish_catalog_accounting_estimate(descriptions: dict[str, str]) -> None:
    """Publish a whole-generation estimate only after its catalog is installed."""
    global _CATALOG_ACCOUNTING_ESTIMATE
    from .mcp_accounting import tool_catalog_schema_tokens
    # Reuse the raw descriptions already rendered for this catalog generation.
    # Maintain the descriptor estimator and canonical tool order, not a claim
    # about the host's actual prompt cache or repeated schema injection.
    builders = {
        name: (lambda description=descriptions[name]: description)
        for name in _all_desc_map if name in descriptions
    }
    _CATALOG_ACCOUNTING_ESTIMATE = tool_catalog_schema_tokens(builders, fn_lookup=globals())


def _reconcile_feature_catalog(fresh: FeatureSet) -> bool:
    """Replace the published feature-aware schemas, including work and aux tools."""
    global FEATURES, _CATALOG_SCHEMA_RECEIPT
    previous = FEATURES
    old_manifest = getattr(previous, "assist_manifest", None)
    new_manifest = getattr(fresh, "assist_manifest", None)
    if not isinstance(old_manifest, dict) or not isinstance(new_manifest, dict):
        return False

    registered_tools = _ALL_REGISTERED_TOOLS
    actions = {name: _current_catalog_actions(name, fresh) for name in registered_tools}
    enabled = {name for name in registered_tools if operation_enabled(fresh, name) and actions[name]}
    schema_names = {name for name in enabled if hasattr(registered_tools[name], "parameters")}
    manager = getattr(getattr(mcp, "_tool_manager", None), "_tools", None)
    membership_changed = isinstance(manager, dict) and any(
        manager.get(name) is not registered_tools[name] if name in enabled else name in manager
        for name in registered_tools
    )
    receipt = _CATALOG_SCHEMA_RECEIPT
    if (receipt is not None and isinstance(manager, dict) and not membership_changed
            and receipt["adapter"] is _client_adapter
            and receipt["compact"] == _client_adapter.capabilities.compact_mcp_schemas
            and receipt["lean"] == LEAN_SCHEMAS
            and receipt.get("reconnect") == _STATIC_RECONNECT_REVISION
            and receipt.get("revoked_fields", {}) == _STATIC_REVOKED_FIELDS
            and receipt.get("revoked_jobs", ()) == _STATIC_REVOKED_JOBS
            and receipt.get("revoked_variants", ()) == _STATIC_REVOKED_REPO_VARIANTS
            and receipt["registered"].keys() == registered_tools.keys()
            and all(receipt["registered"][name] is registered for name, registered in registered_tools.items())
            and receipt["features"] == vars(fresh)
            and receipt["actions"] == actions and receipt["schemas"].keys() == schema_names
            and all(getattr(registered_tools[name], "parameters", None) == schema
                    for name, schema in receipt["schemas"].items())):
        # A fresh FeatureSet and any verified static receipt still determine
        # discovery; reuse only the identical, untouched published schemas.
        FEATURES = fresh
        return False

    _CATALOG_SCHEMA_RECEIPT = None
    schemas = {
        name: _live_input_schema(name, fresh)
        for name in schema_names
    }
    actions_changed = any(
        operation_enabled(previous, name) != operation_enabled(fresh, name)
        or operation_actions(name, previous) != actions[name]
        for name in registered_tools
    )
    schemas_changed = any(registered_tools[name].parameters != schema for name, schema in schemas.items())
    generation_changed = old_manifest.get("generation_id") != new_manifest.get("generation_id")
    reconnect_changed = (receipt.get("reconnect") if receipt is not None else None) != _STATIC_RECONNECT_REVISION
    FEATURES = fresh
    if not (membership_changed or actions_changed or schemas_changed or generation_changed or reconnect_changed):
        _remember_catalog_schemas(fresh, registered_tools, actions, schemas)
        return False

    # Build every outgoing contract before mutating FastMCP's registry.
    # This runs on the MCP event loop, not the passive-read worker.
    try:
        raw_descriptions = {name: _all_desc_map[name]() for name in schemas}
        if _STATIC_RECONNECT_REVISION is not None:
            if "local_ai_status" in raw_descriptions:
                raw_descriptions["local_ai_status"] = (
                    "Active Hub capability identity differs; reconnect MCP to refresh the configured catalog. "
                    "Only verified removed actions are hidden; this is not an operating-mode pause. "
                    + raw_descriptions["local_ai_status"]
                )
            for name in schemas:
                if name in _STATIC_REVOKED_ACTIONS:
                    raw_descriptions[name] = (
                        "Active Hub disabled these actions until MCP reconnect: "
                        + ", ".join(_STATIC_REVOKED_ACTIONS[name]) + ". " + raw_descriptions[name]
                    )
                if name in _STATIC_REVOKED_FIELDS:
                    raw_descriptions[name] = (
                        "Active Hub disabled these arguments until MCP reconnect: "
                        + ", ".join(_STATIC_REVOKED_FIELDS[name]) + ". " + raw_descriptions[name]
                    )
            if "local_ai_task" in raw_descriptions and _STATIC_REVOKED_JOBS:
                raw_descriptions["local_ai_task"] = (
                    "Active Hub disabled these asynchronous job kinds: " + ", ".join(_STATIC_REVOKED_JOBS)
                    + ". Reconnect MCP. " + raw_descriptions["local_ai_task"]
                )
            if "local_ai_repo" in raw_descriptions and _STATIC_REVOKED_REPO_VARIANTS:
                raw_descriptions["local_ai_repo"] = (
                    "Active Hub disabled model-backed variants of " + ", ".join(_STATIC_REVOKED_REPO_VARIANTS)
                    + "; use ordinary search, AST review or deterministic templates where available. Reconnect MCP. "
                    + raw_descriptions["local_ai_repo"]
                )
        details = {
            name: (
                operation_tool_output_schema(name, fresh),
                _client_adapter.mutate_tool_description(name, raw_descriptions[name]),
            )
            for name in schemas
        }
    except Exception:
        FEATURES = previous
        raise

    for name, registered in registered_tools.items():
        if isinstance(manager, dict):
            if name not in enabled:
                manager.pop(name, None)
                continue
            manager[name] = registered
        if name not in enabled or name not in schemas:
            continue
        if name == "local_ai_repo":
            _project_repo_batch_schema(None, local_ai_repo)
        registered.parameters = schemas[name]
        output_schema, description = details[name]
        metadata = getattr(registered, "fn_metadata", None)
        if hasattr(metadata, "output_schema"):
            setattr(metadata, "output_schema", output_schema)
            getattr(registered, "__dict__", {}).pop("output_schema", None)
        registered.description = description
    _remember_catalog_schemas(fresh, registered_tools, actions, schemas)
    _publish_catalog_accounting_estimate(raw_descriptions)
    return True


def _validated_static_surface_active() -> bool:
    return (
        _STATIC_RECONNECT_REVISION is None
        and _STATIC_SURFACE_RECEIPT is not None and FEATURES is _STATIC_SURFACE_FEATURES
        and _STATIC_SURFACE_RECEIPT.get("config_revision") == CFG.get("_static_capability_config_revision")
    )


def _read_static_surface_once() -> dict[str, Any] | None:
    """One bounded passive observation for this stdio process, never per call."""
    global _STATIC_SURFACE_ATTEMPTED
    with _STATIC_SURFACE_LOCK:
        if _STATIC_SURFACE_ATTEMPTED or _SHARED_HTTP_TRANSPORT:
            return None
        _STATIC_SURFACE_ATTEMPTED = True
        inventory = CFG.get("_hardware", {})
        revision = CFG.get("_static_capability_config_revision")
        if (not isinstance(inventory, dict) or inventory.get("inventory_deferred") is not True
                or not isinstance(revision, str) or len(revision) != 64
                or any(ch not in "0123456789abcdef" for ch in revision)):
            return None
        reader = getattr(CLIENT, "read_static_capability_surface", None)
        if not callable(reader):
            return None
        try:
            result = reader()
            return result if isinstance(result, dict) else None
        except Exception:
            return None


def _observe_static_surface(refresh: bool) -> tuple[Any, FeatureSet | None, Any]:
    """Read a bounded passive receipt; parse local declarations only on drift."""
    original_revision = CFG.get("_static_capability_config_revision")
    if refresh:
        reader = getattr(CLIENT, "read_static_capability_surface", None)
        try:
            response = reader() if callable(reader) and not _SHARED_HTTP_TRANSPORT else None
        except Exception:
            response = None
    else:
        response = _read_static_surface_once()
    from .static_capability_surface import observed_static_config_revision, apply_static_capability_surface

    revision = observed_static_config_revision(response)
    if revision is None or revision == original_revision or response == _STATIC_RECONNECT_OBSERVATION:
        return response, None, original_revision
    try:
        from .config import load_config

        path = CFG.get("_config_path")
        if not isinstance(path, str) or not path:
            return response, None, original_revision
        current = load_config(path, probe_hardware=False, include_capability_evidence=False)
        # Never retarget the running client or validate against another owner.
        for field in ("_config_path", "_defaults_path", "_runtime_override_path", "server"):
            if current.get(field) != CFG.get(field):
                return response, None, original_revision
        projected = apply_static_capability_surface(current, FeatureSet(current), response)
        return response, projected, original_revision
    except Exception:
        return response, None, original_revision


def _adopt_static_surface(response: Any, current_features: FeatureSet | None = None, *,
                          observed_local_revision: Any = None) -> bool:
    """Validate and reconcile on the MCP event loop after the passive read."""
    global _STATIC_SURFACE_RECEIPT, _STATIC_SURFACE_FEATURES
    global _STATIC_RECONNECT_REVISION, _STATIC_RECONNECT_OBSERVATION, _STATIC_REVOKED_ACTIONS
    global _STATIC_REVOKED_FIELDS, _STATIC_REVOKED_JOBS, _STATIC_REVOKED_REPO_VARIANTS
    if _SHARED_HTTP_TRANSPORT or response is None:
        return False
    try:
        from .static_capability_surface import apply_static_capability_surface, observed_static_config_revision
        revision = observed_static_config_revision(response)
        local_revision = CFG.get("_static_capability_config_revision")
        if revision is None:
            return False
        if revision != local_revision:
            # Cross-revision identities are never positive authorization. Only
            # an independently matching current local config can prove removal.
            if current_features is not None and observed_local_revision == local_revision:
                revoked = {name: set(values) for name, values in _STATIC_REVOKED_ACTIONS.items()}
                fields = {name: set(values) for name, values in _STATIC_REVOKED_FIELDS.items()}
                compact = _client_adapter.capabilities.compact_mcp_schemas
                for name in _ALL_REGISTERED_TOOLS:
                    active = (set(operation_actions(name, current_features))
                              if operation_enabled(current_features, name) else set())
                    local_actions = set(operation_actions(name, FEATURES)) if operation_enabled(FEATURES, name) else set()
                    removed = local_actions - active
                    if removed:
                        revoked.setdefault(name, set()).update(removed)
                    if active & local_actions:
                        # Only negative field membership, from the two existing
                        # canonical schemas. No new fields or positive routes.
                        local_properties = operation_tool_input_schema(name, FEATURES, compact=compact).get("properties", {})
                        current_properties = operation_tool_input_schema(name, current_features, compact=compact).get("properties", {})
                        removed_fields = set(local_properties) - set(current_properties)
                        if removed_fields:
                            fields.setdefault(name, set()).update(removed_fields)
                _STATIC_REVOKED_ACTIONS = {name: tuple(sorted(values)) for name, values in revoked.items()}
                _STATIC_REVOKED_FIELDS = {name: tuple(sorted(values)) for name, values in fields.items()}
                if "submit" in operation_actions("local_ai_task", FEATURES):
                    _STATIC_REVOKED_JOBS = tuple(sorted(set(_STATIC_REVOKED_JOBS) | {
                        job for job in ASYNC_JOB_ACTIONS if FEATURES.async_job_action_enabled(job)
                        and not current_features.async_job_action_enabled(job)
                    }))
                variants = set(_STATIC_REVOKED_REPO_VARIANTS)
                if operation_enabled(FEATURES, "local_ai_repo"):
                    if _complex_review_available(FEATURES) and not _complex_review_available(current_features):
                        variants.add("review_diff")
                    if _model_test_generation_available(FEATURES) and not _model_test_generation_available(current_features):
                        variants.add("generate_tests")
                _STATIC_REVOKED_REPO_VARIANTS = tuple(sorted(variants))
            _STATIC_RECONNECT_REVISION = revision
            if current_features is not None and observed_local_revision == local_revision:
                _STATIC_RECONNECT_OBSERVATION = copy.deepcopy(response)
            # Keep the older configured projection only as a conservative local
            # snapshot; its positive static-authority flag is now false.
            return _reconcile_feature_catalog(FEATURES)
        projected = apply_static_capability_surface(CFG, FeatureSet(CFG), response)
        if projected is None:
            return False
        # A current receipt on the original local config is the only positive
        # proof that clears revocations without replacing this MCP process.
        _STATIC_RECONNECT_REVISION = None
        _STATIC_RECONNECT_OBSERVATION = None
        _STATIC_REVOKED_ACTIONS = {}
        _STATIC_REVOKED_FIELDS = {}
        _STATIC_REVOKED_JOBS = ()
        _STATIC_REVOKED_REPO_VARIANTS = ()
        changed = _reconcile_feature_catalog(projected)
        _STATIC_SURFACE_RECEIPT = copy.deepcopy(response)
        _STATIC_SURFACE_FEATURES = projected
        return changed
    except Exception:
        # Optional configured discovery cannot obstruct inexpensive tools
        # or trigger another connection attempt after an uncertain result.
        _STATIC_SURFACE_RECEIPT = None
        _STATIC_SURFACE_FEATURES = None
        return False


async def _bootstrap_static_surface(refresh: bool = False) -> bool:
    """Own an explicit list's passive read and adoption on the event loop."""
    try:
        response, current, local_revision = await asyncio.to_thread(_observe_static_surface, refresh)
        return _adopt_static_surface(response, current, observed_local_revision=local_revision)
    except Exception:
        return False


async def _await_static_surface() -> bool:
    """Join one bounded observation per explicit list generation, never per call."""
    global _STATIC_SURFACE_TASK
    if _SHARED_HTTP_TRANSPORT:
        return False
    task = _STATIC_SURFACE_TASK
    if task is None:
        refresh = _STATIC_SURFACE_ATTEMPTED
        if refresh and _STATIC_SURFACE_RECEIPT is None and _STATIC_RECONNECT_REVISION is None:
            return False  # Initial unavailable/unsupported observation remains one-shot.
        task = asyncio.create_task(_bootstrap_static_surface(refresh))
        _STATIC_SURFACE_TASK = task
    if task.cancelled():
        if _STATIC_SURFACE_TASK is task:
            _STATIC_SURFACE_TASK = None
        return False
    # A stdio server has one event loop. Never start a second passive read
    # or await a foreign pending loop task if embedded by an external caller.
    if not task.done() and task.get_loop() is not asyncio.get_running_loop():
        return False
    changed = await asyncio.shield(task)
    if _STATIC_SURFACE_TASK is task:
        # Exactly one surviving caller owns the tool-list-change notification.
        # A cancelled waiter leaves the task/result for another caller.
        _STATIC_SURFACE_TASK = None
        return changed
    return False


def _refresh_assist_capability_projection(*, probe_host: bool = False, refresh_evidence: bool = True) -> bool:
    """Refresh historical evidence without changing the configured live surface."""
    global _STATIC_SURFACE_RECEIPT, _STATIC_SURFACE_FEATURES
    refreshed_host = False
    if probe_host:
        from .config import refresh_mcp_host_snapshot

        refreshed_host = refresh_mcp_host_snapshot(CFG)
    if refresh_evidence and CFG.get("_assist_evidence_path") and not refreshed_host:
        from .model_capability_matrix import load_capability_projections

        CFG["_execution_manifest"], CFG["_assist_manifest"] = load_capability_projections(CFG)
    fresh = FeatureSet.from_config(CFG) if refresh_evidence else FeatureSet(CFG)
    if _STATIC_SURFACE_RECEIPT is not None:
        from .static_capability_surface import apply_static_capability_surface
        projected = apply_static_capability_surface(CFG, fresh, _STATIC_SURFACE_RECEIPT)
        if projected is None:
            _STATIC_SURFACE_RECEIPT = None  # stale identity: conservative until a new session
            _STATIC_SURFACE_FEATURES = None
        else:
            fresh = projected
    changed = _reconcile_feature_catalog(fresh)
    if _STATIC_SURFACE_RECEIPT is not None:
        _STATIC_SURFACE_FEATURES = fresh
    return changed


def _tier_repo_description(description: str) -> str:
    repo_actions = set(FEATURES.supported_repo_actions())
    task_actions = set(FEATURES.supported_task_actions())
    if "solve" not in repo_actions:
        for phrase in (
            "`solve` preserves one bounded local pass for explicit semantic requests even when exact evidence is strong. ",
            " For implementation, diagnosis, refactoring or complex review, call `solve` after evidence and before native edits.",
            " context and solve for bounded evidence and implementation support.",
        ):
            description = description.replace(phrase, "")
        description = description.replace("context/solve", "context")
    if "review_diff" not in repo_actions:
        description = description.replace("`review_diff` and `security_audit`", "`security_audit`")
        description = description.replace("`review_diff`, `security_audit`", "`security_audit`")
    if not (task_actions & {"delegate", "explore", "reason", "review", "second_opinion", "continue", "batch"}):
        for phrase in (
            "use `local_ai_task` for semantic generation, reasoning, review, independent second opinions and compression. ",
            " After any needed indexed evidence, use `local_ai_task` for semantic generation, reasoning, review, independent second opinions and compression. `solve` preserves one bounded local pass for explicit semantic requests even when exact evidence is strong.",
            " Semantic generation, reasoning, review, independent second opinions and compression use `local_ai_task` after evidence;",
        ):
            description = description.replace(phrase, "")
    description = description.replace(
        "Actions: search, code_index, context, solve, review_diff, callers, dead_code, preprocess (idempotent registration of a stable repository root; do not force-refresh or poll). Cross-project actions accept project_roots with explicit absolute roots including root.",
        "The current MCP schema action enum lists available actions.",
    )
    return description + " The current MCP schema action enum is authoritative."


def _desc_repo(features: FeatureSet | None = None) -> str:
    snapshot = FEATURES if features is None else features
    return describe_repo(
        snapshot,
        LEAN_SCHEMAS,
        _tier_repo_description,
        _actions_note,
        mcp_lifecycle_contracts.semantic_handoff_contract,
        _specialized_note,
    )

def _desc_rag() -> str:
    return describe_rag(FEATURES, LEAN_SCHEMAS, _actions_note, _specialized_note)

def _desc_coord() -> str:
    return describe_coord(
        FEATURES,
        LEAN_SCHEMAS,
        _actions_note,
        _plan_coord_note,
        _specialized_note,
    )


def _desc_work() -> str:
    return describe_work(FEATURES, LEAN_SCHEMAS, operation_actions, _specialized_note)


def _desc_artifact() -> str:
    return describe_artifact(LEAN_SCHEMAS, operation_actions, _specialized_note)


def _desc_recipe_candidates() -> str:
    return "Plan recipe discovery and exact baseline-first experiment identities; list candidate versions; record or read attempts; inspect task qualification proof. Experiment plans are read-only and require explicit authorization; no action executes experiments or activates recipes."


if TYPE_CHECKING:
    TaskAction: TypeAlias = str
else:
    TaskAction = Literal.__getitem__(operation_actions("local_ai_task", None))


_REPO_ACTIONS = (
    "profile", "search", "map", "code_index", "semantic", "intelligence",
    "deterministic", "context", "route", "delegate", "solve", "review_diff", "impact",
    "refactor_impact", "resolve_imports", "generate_tests", "validate_patch",
    "audit_dependencies", "ast_outline", "test_matrix", "security_audit", "git_status", "repo_state",
    "verify", "preprocess", "preprocess_status", "preprocess_refresh", "preprocess_business_logic_refresh",
    "preprocess_pause", "preprocess_resume", "preprocess_cancel", "preprocess_unregister",
    "context_compile", "verify_receipt", "verify_completion",
    "cross_project_graph", "cross_project_symbols", "cross_project_impact",
    "call_graph_diff", "semantic_diff",
    "affected_tests", "topology", "ast_refactor",
    "generate_mocks", "split_changes", "synthesize_rules",
    "code_invariants", "profile_digest",
    "callers", "callees", "implementations", "declaration", "dead_code", "secret_scan", "schema_inspect", "explain_query", "env_compat",
    "circular_dependencies", "generate_types", "complexity", "api_spec", "dependency_slice", "migration_drift", "package_audit",
    "structural_search", "context_budget",
    "git_diff", "git_history_search", "hotspots", "generate_tests_for_diff", "cross_repo_contract",
    "investigate",
    "diagnose", "briefing", "pipeline", "definition", "references", "find_references", "find_symbol",
)


def _repo_action_type(features: Any) -> Any:
    return Literal.__getitem__(operation_actions("local_ai_repo", features))


if TYPE_CHECKING:
    RepoAction: TypeAlias = str
    RagAction: TypeAlias = str
    CoordAction: TypeAlias = str
    StatusDetail: TypeAlias = str
    RepoPhase: TypeAlias = str
    WorkAction: TypeAlias = str
    ArtifactAction: TypeAlias = str
else:
    RepoAction: TypeAlias = _repo_action_type(None)
    RagAction: TypeAlias = Literal.__getitem__(operation_actions("local_ai_rag"))
    CoordAction: TypeAlias = Literal.__getitem__(operation_actions("local_ai_coord", None))
    StatusDetail: TypeAlias = Literal.__getitem__(operation_actions("local_ai_status"))
    RepoPhase: TypeAlias = Literal.__getitem__(REPO_PHASES)
    WorkAction: TypeAlias = Literal.__getitem__(operation_actions("local_ai_work"))
    ArtifactAction: TypeAlias = Literal[*operation_actions("local_ai_artifact")]
STATUS_DETAILS = operation_actions("local_ai_status")
StatusScope: TypeAlias = Literal["process", "window"]


def _invalid_action(tool: str, action: str, valid: tuple[str, ...], guidance: str) -> dict[str, Any]:
    if tool == "local_ai_task":
        return contract_error(
            f"Unknown {tool} action '{action}'. Use the action enum advertised by the MCP schema. {guidance}"
        )
    return contract_error(
        f"Unknown {tool} action '{action}'. Valid actions: {', '.join(valid)}. {guidance}"
    )


def _release_root_family_reservation() -> None:
    reservation = _CURRENT_ROOT_FAMILY_RESERVATION.get()
    if not reservation:
        return
    ROOT_FAMILY_BUDGET.release(
        str(reservation.get("reservation_id", "")),
        owner=str(reservation.get("owner", "")),
    )


def _release_root_family_on_exit(fn: Any) -> Any:
    @functools.wraps(fn)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        reservation_token = _CURRENT_ROOT_FAMILY_RESERVATION.set(None)
        try:
            return fn(*args, **kwargs)
        finally:
            _release_root_family_reservation()
            _CURRENT_ROOT_FAMILY_RESERVATION.reset(reservation_token)

    return wrapped



_CURRENT_EXTRA_FIELDS: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("_CURRENT_EXTRA_FIELDS", default=None)
_CURRENT_RESPONSE_OPTIONS: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar("_CURRENT_RESPONSE_OPTIONS", default={})
_CURRENT_MCP_CALL_ARGUMENTS: contextvars.ContextVar[tuple[str, dict[str, Any]] | None] = contextvars.ContextVar(
    "_CURRENT_MCP_CALL_ARGUMENTS", default=None
)
_CURRENT_OPENCODE_SESSION_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "_CURRENT_OPENCODE_SESSION_ID", default=""
)
_CURRENT_OPENCODE_CLIENT_INSTANCE_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "_CURRENT_OPENCODE_CLIENT_INSTANCE_ID", default=""
)
_OPENCODE_TASK_ATTEMPT_FENCES: dict[tuple[str, str], dict[str, Any]] = {}
_OPENCODE_TASK_ATTEMPT_FENCES_LOCK = threading.RLock()
_PENDING_MCP_ACCOUNTING: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar("_PENDING_MCP_ACCOUNTING", default=None)
_CURRENT_ROOT_FAMILY_RESERVATION: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "_CURRENT_ROOT_FAMILY_RESERVATION", default=None
)
_STATUS_PROTECTED_KEYS = (
    "guide_cards", "guide_scope", "guide_tips", "schema_token_reduction_verified",
    "success", "status_code", "error", "warning", "version", "hub_online", "ollama_online",
    "hardware_profile", "capabilities", "mcp_catalog_reconnect_required", "mcp_capability_observation",
    "active_model", "active_model_source", "active_model_is_residency_proof",
    "queued", "inflight", "cache_hits", "coalesced_waiters",
    "net_cloud_token_delta_est", "vram_pressure", "context_budget_factor",
    "gpu_admission_state", "gpu_admission_scope", "capacity_sharing_active", "gpu_capacity_hint",
    "vram_telemetry", "endpoint_stats", "mcp_accounting",
    "summary", "window", "queue", "hotspots", "by_operation", "error_fingerprints",
    "job_id", "trace_id", "task_id", "state", "artifact_id", "cancel_requested",
    "expires_at", "wait_timeout_seconds", "outcome_unknown", "coalesced", "idempotent_replay",
    "admission_state", "terminal", "retryable", "in_progress",
    "mutation_applied", "operation_not_started", "dependency_status",
    "worktree_id", "worktree_path", "lease_id", "branch",
    "enabled", "active_tasks", "tasks_count", "incidents_count", "candidates_count", "status",
)
_HARDWARE_BENCHMARK_PROTECTED_KEYS = (
    "preparation_failure",
    "vram_admission", "vram_admission_phase", "vram_estimate_source",
    "vram_required_bytes", "vram_incremental_required_bytes",
    "vram_available_bytes", "vram_admission_budget_bytes",
    "model", "model_digest", "model_digest_status",
    "loaded_model_vram_bytes", "loaded_model_vram_status",
    "tokens_generated", "token_count_estimated", "token_count_method",
    "ttft_ms", "call_latency_ms", "latency_basis", "tokens_per_second",
    "hardware_score", "generation_duration_ms", "load_duration_ms",
    "requested_context_tokens",
    "loaded_model_context_tokens", "context_qualified", "context_qualification_status",
    "prompt_eval_count", "prompt_eval_count_method", "prompt_eval_duration_ms",
    "prefill_tokens_per_second",
    "queue_wait_ms", "peak_vram_bytes", "peak_vram_scope",
    "initial_vram", "final_vram", "measurement_warning",
)
_SECURITY_PROTECTED_KEYS = (
    "clean", "leak_count", "test_findings_count",
    "scanned_git_history", "git_history_status", "coverage",
    "is_clean", "findings_present", "release_blocking_findings", "triage_complete",
    "scan_complete", "limit_reached", "findings_count", "scanned_files", "eligible_files",
    "eligible_files_total", "skipped_files", "unsupported_files", "unsupported_file_types",
    "ignored_files", "ignored_directories", "out_of_scope_files", "excluded_link_paths", "scan_error_count",
    "ignored_audit_files", "failed_files", "unscanned_eligible_files", "inventory_complete",
    "scanned_bytes", "coverage_scope", "stop_reason", "scan_errors", "inventory_incomplete_reasons",
    "inventory_examples_truncated",
    "findings_returned", "findings_truncated",
)

_RELIABILITY_PROTECTED_KEYS = (
    *LIFECYCLE_PROTECTED_KEYS,
    "request_id", "context_id",
    "success", "terminal", "retryable", "unsupported", "degraded", "stale", "unchanged", "freshness",
    "fallback_used", "evidence", "evidence_ids", "cancelled", "cancel_requested", "cancel_reason",
    "mutation_applied", "operation_not_started",
    "retry_after_seconds",
    "semantic_quality", "review_consistency", "review_status", "advisory_only", "quality_warning", "bypass_reason",
    "review_scope_complete", "untracked_inventory_complete", "untracked_files_excluded", "review_source_sha256",
)
_COORD_PROTECTED_KEYS = (
    "tasks", "task", "records", "matches", "items", "negative_knowledge", "attempt_fence",
    "receipts", "missing_criteria", "unverified_criteria", "total_count",
    "active_count", "offset", "limit", "has_more", "next_offset",
    "board", "columns", "summary", "checkpoint_sync",
    "plan", "plans", "plan_summary", "file_revision", "plan_id", "rel_path", "git_branch", "git_head",
    "project_root", "counts", "total_items", "plan_filter", "plan_task_id",
    "reason_code", "reaped",
    "client_id", "display_name", "hook_support", "hook_events", "instruction_targets",
    "has_token_tracking", "has_reasoning_tokens", "has_shadow_events",
    "has_goal_system", "prompt_cache_shield", "tool_filter", "mcp_surface", "adapter_version",
)
_REPO_PROTECTED_KEYS = (
    "symbols", "files", "results", "evidence", "findings", "issues", "diff",
)
_VERIFY_PROTECTED_KEYS = ("missing_criteria", "unverified_criteria", "receipts", "completion")
_TOPOLOGY_PROTECTED_KEYS = (
    "coverage", "architecture_pattern_hypothesis", "architecture_pattern_verified",
    "heuristic_layers", "module_graph", "import_scope",
)
_COMPLEXITY_PROTECTED_KEYS = (
    "complete", "scope", "coverage", "limits", "files_analyzed", "eligible_files",
    "skipped_files", "skipped_directories", "parse_error_count", "read_error_count",
    "total_functions", "high_risk_count", "include_tests",
)
_REUSE_DIGESTS: OrderedDict[str, str] = OrderedDict()
_REUSE_VALUES: OrderedDict[str, Any] = OrderedDict()
















_CONTEXT_DELTA_BUDGET_ERROR = "Context delta exceeds response budget; request compact context or increase max_response_tokens"

















from .mcp_response_compact import _compact as _compact


_TELEMETRY_DETAIL_LABELS = {
    "status": frozenset({"complete", "incomplete"}),
    "omitted_sections": frozenset({
        "decision_grade_lists", "pending_events", "writer_failures",
        "writer_activity_unobserved", "writer_accounting_unbalanced", "cached_summary_data",
    }),
}
_TELEMETRY_HOTSPOT_LABELS = {
    "type": frozenset({"reliability", "latency", "efficiency", "quality", "observability"}),
    "signal": frozenset({
        "inference_failure_rate", "queue_wait", "low_cache_hit_rate",
        "frequent_model_fallbacks", "frequent_ollama_retries", "telemetry_queue_drops",
    }),
}
_TELEMETRY_SENSITIVE_TEXT_FIELD_RE = re.compile(
    r"(?i)(error|message|exception|reason|prompt|source|body|payload|content|token|secret|password|authorization|note|raw)"
)












_SEMANTIC_PATH_RE = re.compile(r"(?<![\w./-])[A-Za-z0-9_.-]+(?:[\\/][A-Za-z0-9_.-]+)+(?:\.[A-Za-z0-9_-]+)(?::\d+)?")




from .mcp_accounting import _ProtocolAccountingReporter as _ProtocolAccountingReporter


_ACCOUNTING_REPORTER = _ProtocolAccountingReporter()
atexit.register(_ACCOUNTING_REPORTER.close)












from local_ai_hub.mcp_instrumentation import (
    ClientRootResolutionError,
    _agent_output as _agent_output,  # noqa: F401
    _instrumented_tool as _instrumented_tool,  # noqa: F401
    _operation_outcome,
    _preserve_contract_state as _preserve_contract_state,  # noqa: F401
    _record_tool_accounting as _record_tool_accounting,  # noqa: F401
    _sanitize_telemetry_payload as _sanitize_telemetry_payload,  # noqa: F401
    _schema_descriptor as _schema_descriptor,  # noqa: F401
    _telemetry_failure as _telemetry_failure,  # noqa: F401
    _telemetry_status_projection as _telemetry_status_projection,  # noqa: F401
    _tool_catalog_schema_tokens as _tool_catalog_schema_tokens,  # noqa: F401
)

from local_ai_hub.mcp_task_context import (
    _attach_task_context_receipt as _attach_task_context_receipt,  # noqa: F401
    _load_task_context as _load_task_context,  # noqa: F401
    _quality_check_semantic_result as _quality_check_semantic_result,  # noqa: F401
)

def _adoption_reason(value: Any) -> str:
    text = str(value or "").lower()
    if "timeout" in text: return "timeout"
    if "unsupported" in text or "disabled" in text: return "unsupported"
    if "policy" in text or "forbidden" in text or "denied" in text: return "policy"
    if "validation" in text or "invalid" in text or "required" in text: return "validation"
    if "unavailable" in text or "connection" in text: return "unavailable"
    return "other"


_ADOPTION_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_ADOPTION_TOOLS = {"local_ai_status", "local_ai_task", "local_ai_repo", "local_ai_rag", "local_ai_coord", "local_ai_work", "local_ai_artifact", "local_ai_recipe_candidates"}
_ADOPTION_ACTIONS = {
    "local_ai_status": set(operation_actions("local_ai_status")),
    "local_ai_task": set(operation_actions("local_ai_task")),
    "local_ai_repo": set(operation_actions("local_ai_repo")),
    "local_ai_rag": set(operation_actions("local_ai_rag")),
    "local_ai_coord": set(operation_actions("local_ai_coord")),
    "local_ai_work": set(operation_actions("local_ai_work")),
    "local_ai_artifact": set(operation_actions("local_ai_artifact")),
    "local_ai_recipe_candidates": set(operation_actions("local_ai_recipe_candidates")),
}


def _adoption_target(arguments: dict[str, Any]) -> tuple[str, str] | None:
    if arguments.get("adoption_signal") != "bypassed":
        return None
    tool = str(arguments.get("target_tool") or "").strip().lower()
    action = str(arguments.get("target_action") or "").strip().lower()
    if tool not in _ADOPTION_TOOLS or not _ADOPTION_IDENTIFIER.fullmatch(action) or action not in _ADOPTION_ACTIONS[tool]:
        return None
    return tool, action


def _adoption_client_identity() -> str:
    """Observe a protocol-declared identity, never authorize from it.

    The shared HTTP transport has a generic process adapter. The MCP SDK
    owns each initialized session; the Codex client declares the exact
    implementation name "codex-mcp-client". Retain only the fixed,
    explicitly unverified category, never the supplied name or version.
    Named process adapters and stdio behavior remain unchanged.
    """
    adapter = getattr(_client_adapter, "client_id", "unknown")
    if adapter != "generic_mcp":
        return adapter
    try:
        from starlette.requests import Request

        context = mcp._mcp_server.request_context
        request = context.request
        if not isinstance(request, Request) or request.method != "POST" or request.scope.get("path") != "/mcp":
            return adapter
        params = context.session.client_params
        name = params.clientInfo.name if params is not None else None
        if type(name) is str and name == "codex-mcp-client":
            return "http_declared_codex"
    except (LookupError, AttributeError, TypeError):
        pass
    return adapter


def _record_adoption(tool: str, arguments: dict[str, Any], result: Any, duration_ms: float, *, failed: bool = False, recommended: bool = False, event_id: str = "", attempts: int = 0, retries: int = 0, failure_reason: str | None = None) -> None:
    """Best-effort aggregate telemetry; never retain request/response values."""
    try:
        if not detailed_diagnostics_enabled(CFG):
            return
        # A rejected action may contain arbitrary user input. Never persist it.
        tool, action = mcp_accounting_labels(tool, arguments.get("action"))
        called_tool, called_action = tool, action
        target = _adoption_target(arguments)
        if target is not None:
            tool, action = target
        intent = {"local_ai_repo": "repository", "local_ai_coord": "coordination"}.get(tool, "hub")
        payload = result if isinstance(result, dict) else {}
        outcome = "failed" if failed else _operation_outcome(payload)
        succeeded = outcome in {"used", "fallback_used"}
        reason: str | None
        if target is not None:
            outcome, reason = "bypassed", "explicit_client_signal"
        elif failed:
            outcome = "failed"
            reason = (
                "timeout" if isinstance(result, TimeoutError)
                else "unavailable" if isinstance(result, ConnectionError)
                else "policy" if isinstance(result, PermissionError)
                else "other"
            )
        elif outcome in {"failed", "blocked"} and failure_reason in {"timeout", "unsupported", "policy", "validation", "unavailable", "other"}:
            reason = failure_reason
        else:
            reason = None if outcome in {"used", "outcome_unknown", "in_progress"} else _adoption_reason(payload.get("error"))
        # Do not serialize payloads merely to measure them: they can contain source,
        # prompts, paths, or secrets.  A bounded structural estimate is enough for a
        # coarse output-size bucket and never reads any value.
        output_size = min(4096, len(payload) * 64)
        if ADOPTION_METRICS is not None:
            try:
                _ADOPTION_REPORTER.submit(ADOPTION_METRICS, tool, action, intent, outcome, fallback_reason=reason,
                                          duration_ms=duration_ms, output_size=output_size,
                                          attempts=attempts, retries=retries,
                                          client=_adoption_client_identity(),
                                          profile=getattr(FEATURES, "hardware_profile", "unknown"))
                if recommended:
                    _ADOPTION_REPORTER.submit(ADOPTION_METRICS, tool, action, intent, "recommended",
                                              duration_ms=duration_ms, output_size=output_size)
            except Exception as metrics_exc:
                logging.getLogger("local_ai_hub.mcp_server").debug(
                    "adoption metrics write failed: %s", metrics_exc,
                )
        if ENDPOINT_STATS is not None:
            mcp_name = f"{called_tool}:{called_action}" if called_action and called_action != "default" else called_tool
            raw_root = arguments.get("root", "")
            mcp_root = raw_root if isinstance(raw_root, str) and (os.path.isabs(raw_root) or ntpath.isabs(raw_root)) else ""
            ENDPOINT_STATS.record_call(
                item_type="mcp",
                item_name=mcp_name,
                duration_ms=duration_ms,
                success=None if outcome in {"in_progress", "outcome_unknown"} else succeeded,
                root=mcp_root,
                **({"event_id": event_id} if event_id else {}),
            )
    except Exception:
        pass


def _compact_endpoint_stats(value: Any) -> dict[str, Any]:
    """Project stored ``endpoint`` rows as the public MCP ``http`` kind."""
    if not isinstance(value, dict) or value.get("success") is not True:
        return {"available": False, "error": "endpoint_stats_unavailable", "items": []}
    raw_items = value.get("items")
    if not isinstance(raw_items, list):
        return {"available": False, "error": "endpoint_stats_unavailable", "items": []}

    items: list[dict[str, Any]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        kind = raw.get("type")
        if kind == "endpoint":
            kind = "http"
        name = raw.get("name")
        calls = raw.get("calls")
        if (not isinstance(kind, str) or kind not in {"http", "mcp"} or not isinstance(name, str)
                or isinstance(calls, bool) or not isinstance(calls, int) or calls <= 0):
            continue
        item: dict[str, Any] = {"type": kind, "name": name[:160], "calls": calls}
        for key in ("success_rate", "p50_ms", "p95_ms", "p99_ms"):
            metric = raw.get(key)
            if metric is None and key == "success_rate":
                item[key] = None
            elif isinstance(metric, (int, float)) and not isinstance(metric, bool) and math.isfinite(metric):
                item[key] = round(float(metric), 1)
        last_used = raw.get("last_used")
        if isinstance(last_used, (int, float)) and not isinstance(last_used, bool) and math.isfinite(last_used):
            item["last_used"] = round(float(last_used), 3)
        status = raw.get("status")
        item["status"] = status if isinstance(status, str) and status in {"failing", "slow", "active"} else "unknown"
        raw_issues = raw.get("issues")
        if isinstance(raw_issues, (list, tuple)):
            item["issues"] = list(dict.fromkeys(issue for issue in raw_issues if issue in {"failing", "slow"}))
        else:
            item["issues"] = [item["status"]] if item["status"] in {"failing", "slow"} else []
        items.append(item)

    priority = {"failing": 0, "slow": 1, "active": 2, "unknown": 3}
    items.sort(key=lambda item: (
        priority[item["status"]],
        -(p95 if isinstance((p95 := item.get("p95_ms")), (int, float)) else 0.0),
    ))
    return {
        "available": True,
        "window": "stored_since_reset",
        "latency_method": "fixed_histogram_bucket_estimate",
        "histogram_bucket_ceiling_ms": int(BUCKET_INTERVALS[-1][1]),
        "histogram_top_bucket_open_ended": True,
        "last_used_unit": "unix_seconds",
        "items": items[:8],
        "truncated": len(items) > 8,
    }


def _compact_scheduler_status(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not any(
        key in value for key in ("background_allowed", "gpu_admission_state", "queued", "foreground_queued")
    ):
        return {"available": False, "error": "scheduler_status_unavailable"}
    result: dict[str, Any] = {"available": True}
    for key in ("background_allowed", "switching", "capacity_sharing_active"):
        if type(value.get(key)) is bool:
            result[key] = value[key]
    for key in (
        "active_parallel_limit", "global_parallel_limit", "inflight",
        "inflight_background", "foreground_inflight", "queued",
        "background_queued", "foreground_queued", "last_foreground_activity_ms",
    ):
        item = value.get(key)
        if type(item) is int and item >= 0:
            result[key] = item
    admission = value.get("gpu_admission_state")
    result["gpu_admission_state"] = (
        admission if isinstance(admission, str) and admission in {
            "available", "external_reservation", "background_lease",
            "preparing_model", "inference_active", "outcome_unknown",
        } else "unknown"
    )
    blockers = []
    if result.get("capacity_sharing_active") is True:
        blockers.append("capacity_sharing_or_unknown")
    if result["gpu_admission_state"] == "external_reservation":
        blockers.append("external_reservation")
    if result["gpu_admission_state"] == "background_lease":
        blockers.append("background_lease")
    if result["gpu_admission_state"] == "preparing_model":
        blockers.append("preparing_model")
    if result["gpu_admission_state"] == "outcome_unknown":
        blockers.append("gpu_outcome_unknown")
    if result.get("switching") is True:
        blockers.append("model_switch")
    if result.get("foreground_inflight", 0) > 0:
        blockers.append("foreground_inflight")
    if result.get("foreground_queued", 0) > 0:
        blockers.append("foreground_queued")
    result["visible_background_blockers"] = blockers
    if result.get("background_allowed") is False and not blockers:
        result["background_block_reason_incomplete"] = True
    return result


def _effective_mcp_capabilities(
    backend: dict[str, Any], adapter: dict[str, Any],
) -> dict[str, Any]:
    """Report backend capabilities only when the current MCP adapter exposes them."""
    effective = copy.deepcopy(backend)
    for name, local in adapter.items():
        remote = effective.get(name)
        if (isinstance(local, dict) and local.get("available") is False
                and isinstance(remote, dict) and remote.get("available") is True):
            remote.update(available=False, operational_state="feature_disabled",
                          reason="disabled_in_mcp_adapter")
            for key in ("eligible_actions", "eligible_kinds"):
                if key in remote:
                    remote[key] = []
    return effective


from .mcp_tools_status import local_ai_status as _local_ai_status
local_ai_status = _instrumented_tool()(_local_ai_status)
local_ai_status = mcp.tool()(local_ai_status)




from .mcp_tools_task import local_ai_task as _local_ai_task
local_ai_task = _release_root_family_on_exit(_local_ai_task)
local_ai_task = _instrumented_tool()(local_ai_task)
local_ai_task = mcp.tool()(local_ai_task)








from .mcp_context_projection import _context_pack_projection as _context_pack_projection


def _repo_pipeline_step_contract() -> dict[str, Any]:
    tool_manager = getattr(mcp, "_tool_manager", None)
    tools = getattr(tool_manager, "_tools", {}) if tool_manager is not None else {}
    repo_tool = tools.get("local_ai_repo") if isinstance(tools, dict) else None
    parameters = getattr(repo_tool, "parameters", {}) if repo_tool is not None else {}
    properties = parameters.get("properties", {}) if isinstance(parameters, dict) else {}
    schema = repo_pipeline_step_schema(properties, _current_catalog_actions("local_ai_repo", FEATURES))
    return _narrow_repo_pipeline_schema(schema, FEATURES)


def _repo_validation_arguments(action: str, candidates: dict[str, Any]) -> dict[str, Any]:
    """Keep action-required canonical inputs in every scoped validation call."""
    contract = operation_contract("local_ai_repo")
    action_contract = contract.get("actions", {}).get(action) if contract else None
    if not isinstance(action_contract, dict):
        return candidates
    allowed = action_contract.get("allowed")
    scoped_names = {"max_commits", "author", "since", "until", "days", "limit"}
    required_names = tuple(action_contract.get("required", ()))
    if allowed is None:
        relevant_names = set(required_names) | scoped_names
        return {
            name: value for name, value in candidates.items()
            if name in relevant_names and value is not None
        }
    allowed_names = set(allowed)
    selected = {
        name: candidates[name]
        for name in required_names
        if name in candidates and name in allowed_names
    }
    selected.update({
        name: value for name, value in candidates.items()
        if (name in allowed_names or name in scoped_names) and value is not None
    })
    return selected


from .mcp_tools_repo import _local_ai_repo_impl


from .mcp_tools_repo import local_ai_repo
local_ai_repo = mcp.tool()(_instrumented_tool()(local_ai_repo))


local_ai_repo.__doc__ = _local_ai_repo_impl.__doc__


def _project_repo_batch_schema(mcp_runtime: Any, tool: Any) -> None:
    """Keep rollout-only fields and action typing aligned with the public schema."""
    if hasattr(mcp_runtime, "_tool_manager") and hasattr(mcp_runtime._tool_manager, "_tools"):
        repo_tool = mcp_runtime._tool_manager._tools.get("local_ai_repo")
        if repo_tool is not None:
            properties = repo_tool.parameters.get("properties", {})
            schema = operation_tool_input_schema("local_ai_repo", FEATURES)
            repo_tool.parameters.clear()
            repo_tool.parameters.update(schema)
            properties = repo_tool.parameters.get("properties", {})
            if not FEATURES.batch_replacement:
                properties.pop("edits", None)
                properties.pop("dry_run", None)
    action_type = _repo_action_type(FEATURES)
    annotations = getattr(tool, "__annotations__", None)
    if isinstance(annotations, dict):
        # functools.wraps shares the source function's annotations.
        tool.__annotations__ = {**annotations, "action": action_type}
    parameters = []
    # Rebuild from the original callable, never from the previously filtered
    # public signature. Otherwise a disabled rollout permanently loses fields
    # when the same catalog later enables batch replacement again.
    for parameter in inspect.signature(inspect.unwrap(tool)).parameters.values():
        if not FEATURES.batch_replacement and parameter.name in {"edits", "dry_run"}:
            continue
        if parameter.name == "action":
            parameter = parameter.replace(annotation=action_type)
        parameters.append(parameter)
    tool.__signature__ = inspect.Signature(parameters)


# Keep one public MCP tool while exposing rollout fields only in enabled schemas.
# FastMCP builds its schema at decoration time, so both feature states need a
# runtime-schema and introspection-signature projection after registration.
_project_repo_batch_schema(mcp, local_ai_repo)


from .mcp_tools_rag import local_ai_rag
local_ai_rag = mcp.tool()(_instrumented_tool()(local_ai_rag))





from .mcp_tools_coord import local_ai_coord
local_ai_coord = mcp.tool()(_instrumented_tool()(local_ai_coord))




from local_ai_hub.mcp_tools_work import local_ai_work as _local_ai_work
local_ai_work = mcp.tool()(_instrumented_tool()(_local_ai_work))

from .mcp_tools_artifact import local_ai_artifact as _local_ai_artifact
local_ai_artifact = _instrumented_tool()(_local_ai_artifact)
local_ai_artifact = mcp.tool()(local_ai_artifact)

from .mcp_tools_recipe_candidates import local_ai_recipe_candidates as _local_ai_recipe_candidates
local_ai_recipe_candidates = _instrumented_tool()(_local_ai_recipe_candidates)
local_ai_recipe_candidates = mcp.tool()(local_ai_recipe_candidates)


# Unregister tools that are disabled in current configuration so MCP clients do not receive them
_ALL_REGISTERED_TOOLS: dict[str, Any] = (
    dict(mcp._tool_manager._tools)
    if hasattr(mcp, "_tool_manager") and hasattr(mcp._tool_manager, "_tools")
    else {}
)
from local_ai_hub.client_adapters.registry import (
    ClientRegistry,
)
_client_adapter = (
    ClientRegistry.get(client_id="generic_mcp")
    if _SHARED_HTTP_TRANSPORT
    else ClientRegistry.get(agent_header=os.environ.get("LOCAL_AI_AGENT"))
)
_client_filtered = set(_client_adapter.filter_tools(list(_ALL_REGISTERED_TOOLS.keys())))
_adapter_disabled = set(_ALL_REGISTERED_TOOLS.keys()) - _client_filtered


for _disabled in set(FEATURES.disabled_tools) | _adapter_disabled:
    if hasattr(mcp, "_tool_manager") and hasattr(mcp._tool_manager, "_tools"):
        mcp._tool_manager._tools.pop(_disabled, None)
    if hasattr(mcp, "tools") and isinstance(mcp.tools, list):
        mcp.tools = [t for t in mcp.tools if getattr(t, "__name__", "") != _disabled]
    _ALL_REGISTERED_TOOLS.pop(_disabled, None)


# Ensure tool descriptions registered in FastMCP carry the complete dynamic guidance
_all_desc_map = {
    "local_ai_status": _desc_status,
    "local_ai_task": _desc_task,
    "local_ai_repo": _desc_repo,
    "local_ai_rag": _desc_rag,
    "local_ai_coord": _desc_coord,
    "local_ai_artifact": _desc_artifact,
    "local_ai_recipe_candidates": _desc_recipe_candidates,
    "local_ai_work": _desc_work,
}
_initial_catalog_descriptions: dict[str, str] = {}
if hasattr(mcp, "_tool_manager") and hasattr(mcp._tool_manager, "_tools"):
    def _async_mcp_adapter(sync_fn: Any) -> Any:
        @functools.wraps(sync_fn)
        async def _call(*args: Any, **kwargs: Any) -> Any:
            cancel_event = threading.Event()
            token = CURRENT_REQUEST_CANCEL_EVENT.set(cancel_event)
            try:
                return await asyncio.to_thread(sync_fn, *args, **kwargs)
            finally:
                cancel_event.set()
                CURRENT_REQUEST_CANCEL_EVENT.reset(token)

        return _call

    # FastMCP invokes sync callables on its event loop. Keep direct Python
    # functions synchronous, but offload registered MCP callables so one
    # blocking tool cannot stall other requests on the same server.
    for _registered_tool in _ALL_REGISTERED_TOOLS.values():
        if not _registered_tool.is_async:
            _registered_tool.fn = _async_mcp_adapter(_registered_tool.fn)
            _registered_tool.is_async = True

    for _tool_name, _desc_fn in _all_desc_map.items():
        if _tool_name in _ALL_REGISTERED_TOOLS:
            description = _desc_fn()
            _initial_catalog_descriptions[_tool_name] = description
            description = _client_adapter.mutate_tool_description(_tool_name, description)
            _ALL_REGISTERED_TOOLS[_tool_name].description = description
else:
    # The import-safe missing-SDK path has no live catalog; preserve optional
    # direct-Python accounting without making description failures fatal.
    try:
        _initial_enabled_tools = set(_client_adapter.filter_tools(FEATURES.enabled_tools))
        _initial_catalog_descriptions = {
            name: builder() for name, builder in _all_desc_map.items()
            if name in _initial_enabled_tools
        }
    except Exception:
        _initial_catalog_descriptions = {}
_publish_catalog_accounting_estimate(_initial_catalog_descriptions)
del _initial_catalog_descriptions

if hasattr(mcp, "_tool_manager") and hasattr(mcp, "_mcp_server") and mcp_types is not None:
    # FastMCP 1.x reads `parameters` and `fn_metadata.output_schema` when listing
    # tools. Publish the feature-aware conditional input schema and shared output
    # envelope while keeping per-action output contracts in operation metadata.
    for _tool_name in _all_desc_map:
        _registered_tool = _ALL_REGISTERED_TOOLS.get(_tool_name)
        _actions = operation_actions(_tool_name, FEATURES)
        if _registered_tool is None or not _actions:
            continue
        if hasattr(_registered_tool, "parameters"):
            _registered_tool.parameters = _live_input_schema(_tool_name, FEATURES)
        _output_schema = operation_tool_output_schema(_tool_name, FEATURES)
        _fn_metadata = getattr(_registered_tool, "fn_metadata", None)
        if hasattr(_fn_metadata, "output_schema"):
            setattr(_fn_metadata, "output_schema", _output_schema)
            getattr(_registered_tool, "__dict__", {}).pop("output_schema", None)







    setattr(mcp, "call_tool", _compact_mcp_call_tool)
    mcp._mcp_server.call_tool(validate_input=False)(_compact_mcp_call_tool)

    # Reconcile configured actions before serializing schemas. Historical
    # evaluation evidence is not needed to list available operations.
    _list_tools_handler = mcp._mcp_server.request_handlers.get(mcp_types.ListToolsRequest)
    if _list_tools_handler is not None and not getattr(_list_tools_handler, "_assist_refresh_wrapped", False):
        def _refresh_before_tools_list(handler: Any) -> Any:
            @functools.wraps(handler)
            async def _wrapped(request: Any) -> Any:
                # The SDK also calls this handler with None on a tool-cache
                # miss during call_tool. That is not explicit discovery and
                # must never trigger a passive read or configuration refresh.
                if request is None:
                    return await handler(request)
                # Concurrent initial lists share the single passive observation;
                # a cancelled request cannot discard it for the surviving session.
                changed = await _await_static_surface()
                if not changed:
                    changed = _refresh_assist_capability_projection(refresh_evidence=False)
                if changed:
                    try:
                        session = mcp._mcp_server.request_context.session
                        notify = getattr(session, "send_tool_list_changed", None)
                        if callable(notify):
                            await notify()
                    except Exception:
                        # Direct callers may not have an MCP session.
                        pass
                return await handler(request)
            setattr(_wrapped, "_assist_refresh_wrapped", True)
            return _wrapped

        mcp._mcp_server.request_handlers[mcp_types.ListToolsRequest] = _refresh_before_tools_list(_list_tools_handler)

    # FastMCP's default stdio/http startup advertises listChanged=False. Preserve
    # caller options while enabling the notification needed for runtime schemas.
    _create_initialization_options = mcp._mcp_server.create_initialization_options
    if not getattr(_create_initialization_options, "_assist_tools_changed_enabled", False):
        def _with_tools_changed_capability(notification_options: Any = None, experimental_capabilities: Any = None) -> Any:
            from mcp.server.lowlevel.server import NotificationOptions

            options = notification_options or NotificationOptions()
            enabled = NotificationOptions(
                prompts_changed=bool(getattr(options, "prompts_changed", False)),
                resources_changed=bool(getattr(options, "resources_changed", False)),
                tools_changed=True,
            )
            return _create_initialization_options(enabled, experimental_capabilities)

        setattr(_with_tools_changed_capability, "_assist_tools_changed_enabled", True)
        setattr(mcp._mcp_server, "create_initialization_options", _with_tools_changed_capability)


def prepare_shared_http_transport(owned_config: dict[str, Any] | None = None) -> None:
    """Bind the shared listener without relabeling provider-filtered tools.

    Supervisor bootstrap normally supplied the effective config at import.
    A generic preloaded module may adopt that same owner once, but a named
    stdio adapter or a different loaded configuration must never be reused.
    """
    global _SHARED_HTTP_TRANSPORT, AGENT_NAME, CFG, PROFILE_CATALOG, PROJECTOR
    global _STATIC_SURFACE_RECEIPT, _STATIC_SURFACE_FEATURES, _STATIC_SURFACE_ATTEMPTED, _STATIC_SURFACE_TASK
    global _STATIC_RECONNECT_REVISION, _STATIC_RECONNECT_OBSERVATION, _STATIC_REVOKED_ACTIONS
    global _STATIC_REVOKED_FIELDS, _STATIC_REVOKED_JOBS, _STATIC_REVOKED_REPO_VARIANTS
    if getattr(_client_adapter, "client_id", None) != "generic_mcp":
        raise RuntimeError("shared HTTP MCP cannot reuse a provider-specific stdio adapter")
    if owned_config is not None:
        owner_path = owned_config.get("_config_path")
        current_path = CFG.get("_config_path")
        revision = owned_config.get("_static_capability_config_revision")
        client_config = CLIENT.config
        client_path = client_config.get("_config_path") if isinstance(client_config, dict) else None
        if (not owner_path or not current_path or not client_path
                or Path(owner_path).resolve() != Path(current_path).resolve()
                or Path(owner_path).resolve() != Path(client_path).resolve()
                or not revision or CFG.get("_static_capability_config_revision") != revision
                or client_config.get("_static_capability_config_revision") != revision):
            raise RuntimeError("HTTP MCP owner configuration differs")
        if CFG != owned_config or _STATIC_SURFACE_RECEIPT is not None or _STATIC_RECONNECT_REVISION is not None:
            # Same raw owner and endpoint identity; only the full effective
            # hardware overlay replaces the deferred generic snapshot.
            CFG = copy.deepcopy(owned_config)
            CLIENT.config = copy.deepcopy(owned_config)
            PROFILE_CATALOG = OllamaSubagentCatalog(CFG)
            PROJECTOR = AgentProjector(CFG)
            _STATIC_SURFACE_RECEIPT = None
            _STATIC_SURFACE_FEATURES = None
            _STATIC_RECONNECT_REVISION = None
            _STATIC_RECONNECT_OBSERVATION = None
            _STATIC_REVOKED_ACTIONS = {}
            _STATIC_REVOKED_FIELDS = {}
            _STATIC_REVOKED_JOBS = ()
            _STATIC_REVOKED_REPO_VARIANTS = ()
            _reconcile_feature_catalog(FeatureSet(CFG))
    elif not _SHARED_HTTP_TRANSPORT and (_STATIC_SURFACE_RECEIPT is not None or _STATIC_RECONNECT_REVISION is not None):
        # Standalone embedding without a supervisor-owned effective snapshot
        # must not inherit a previous stdio session's remote observation.
        _STATIC_SURFACE_RECEIPT = None
        _STATIC_SURFACE_FEATURES = None
        _STATIC_RECONNECT_REVISION = None
        _STATIC_RECONNECT_OBSERVATION = None
        _STATIC_REVOKED_ACTIONS = {}
        _STATIC_REVOKED_FIELDS = {}
        _STATIC_REVOKED_JOBS = ()
        _STATIC_REVOKED_REPO_VARIANTS = ()
        _reconcile_feature_catalog(FeatureSet(CFG))
    _STATIC_SURFACE_ATTEMPTED = True
    _SHARED_HTTP_TRANSPORT = True
    _STATIC_SURFACE_TASK = None  # Any in-flight stdio result is rejected by _adopt_static_surface.
    AGENT_NAME = "agent"
    CLIENT.agent = "generic_mcp"


def main() -> None:
    """Run MCP stdio; HubClient starts the HTTP daemon when a tool needs it."""
    mcp.run()


__all__ = [
    "_restore_checkpoint_projection_fields",
    'AGENT_NAME',
    'AdoptionMetricsStore',
    'AgentProjector',
    'Any',
    'BUCKET_INTERVALS',
    'CONFIG_PATH',
    'CURRENT_REQUEST_CANCEL_EVENT',
    'ClientRegistry',
    'ContextLedger',
    'EndpointStatsStore',
    'FeatureSet',
    'HARDWARE_PROFILE_ORDER',
    'HubClient',
    'LIFECYCLE_PROTECTED_KEYS',
    'Literal',
    'MAX_EVENT_SEQUENCE',
    'MAX_PAGE_SIZE',
    'MAX_REPO_PIPELINE_PARALLEL_STEPS',
    'Mapping',
    'OllamaSubagentCatalog',
    'OperationalModeSnapshot',
    'OrderedDict',
    'Path',
    'PureWindowsPath',
    'REPO_PHASES',
    'REPO_PIPELINE_MUTATING_ACTIONS',
    'RepositoryScopeError',
    'RootFamilyBudget',
    'STATUS_DETAILS',
    'ThreadPoolExecutor',
    'TypeAlias',
    '_ACCOUNTING_REPORTER',
    '_ADOPTION_ACTIONS',
    '_ADOPTION_IDENTIFIER',
    '_ADOPTION_TOOLS',
    '_COMPLEXITY_PROTECTED_KEYS',
    '_CONTEXT_DELTA_BUDGET_ERROR',
    '_CONTEXT_PROTECTED_KEYS',
    '_COORD_PROTECTED_KEYS',
    '_HARDWARE_BENCHMARK_PROTECTED_KEYS',
    '_MCPHubClientAdapter',
    '_MCPHubClientPostProxy',
    '_MissingMCP',
    '_ProtocolAccountingReporter',
    '_RELIABILITY_PROTECTED_KEYS',
    '_REPO_ACTIONS',
    '_REPO_PROTECTED_KEYS',
    '_SECURITY_PROTECTED_KEYS',
    '_SEMANTIC_PATH_RE',
    '_STATUS_PROTECTED_KEYS',
    '_TELEMETRY_DETAIL_LABELS',
    '_TELEMETRY_HOTSPOT_LABELS',
    '_TELEMETRY_SENSITIVE_TEXT_FIELD_RE',
    '_TOPOLOGY_PROTECTED_KEYS',
    '_VERIFY_PROTECTED_KEYS',
    '_actions_note',
    '_adapter_disabled',
    '_adoption_reason',
    '_adoption_target',
    '_agent_output',
    '_all_desc_map',
    '_attach_task_context_receipt',
    '_batch_items_retained',
    '_bound_context_json',
    '_bounded_search_summary_input',
    '_repository_search_assist_input',
    '_budget_rejection',
    '_build_mcp_budget_payload',
    '_build_mcp_client',
    '_classify_mcp_operation',
    '_client_adapter',
    '_client_filtered',
    '_client_root',
    '_code_index_page_with_prefix',
    '_code_index_prefix_fitting',
    '_compact',
    '_compact_endpoint_stats',
    '_compact_mcp_call_tool',
    '_compact_scheduler_status',
    '_context_delta_budget_error',
    '_context_input_error',
    '_context_pack_projection',
    '_desc_artifact',
    '_desc_coord',
    '_desc_rag',
    '_desc_repo',
    '_desc_status',
    '_desc_task',
    '_desc_work',
    '_effective_mcp_capabilities',
    '_explicit_budget_rejection',
    '_guarded_context_input',
    '_guarded_field_is_safe',
    '_project_repo_batch_schema',
    '_instrumented_tool',
    '_invalid_action',
    '_load_task_context',
    '_local_ai_artifact',
    '_local_ai_repo_impl',
    '_local_ai_status',
    '_local_ai_task',
    '_local_ai_work',
    '_mcp_bounded_error',
    '_mcp_budget_payload',
    '_mcp_task_memory_wire',
    '_mcp_wire_view',
    '_normalize_deterministic',
    '_normalize_repo_search_path_hints',
    '_normalize_task_memory_response',
    '_operational_mode_rejection',
    '_plan_coord_note',
    '_preserve_contract_state',
    '_quality_check_semantic_result',
    '_reconcile_existing_budget',
    '_record_adoption',
    '_record_tool_accounting',
    '_relation_page_with_prefix',
    '_relation_prefix_fitting',
    '_release_root_family_on_exit',
    '_restore_checkpoint_projection_fields',
    '_release_root_family_reservation',
    '_repo_action_type',
    '_repo_pipeline_step_contract',
    '_repo_validation_arguments',
    '_response_budget',
    '_reuse_state',
    '_safe_error_metadata',
    '_sanitize_telemetry_payload',
    '_schema_descriptor',
    '_search_page_with_prefix',
    '_search_prefix_fitting',
    '_specialized_note',
    '_subminimum_budget_rejection',
    '_task_memory_essential_response',
    '_task_memory_mcp_wire_tokens',
    '_task_memory_original_tokens',
    '_task_memory_projection',
    '_task_private_state_projection',
    '_telemetry_failure',
    '_telemetry_status_projection',
    '_tier_repo_description',
    '_timeout',
    '_tool_catalog_schema_tokens',
    '_validate_context_pack_inputs',
    '_validate_search_summary_citations',
    '_workspace',
    'account_projection',
    'annotations',
    'assess_semantic_result',
    'asyncio',
    'atexit',
    'attach_accounting',
    'budget_response',
    'canonical_repository_root',
    'canonical_root',
    'canonical_workspace_id',
    'compact_result',
    'configured_state_dir',
    'constrain_semantic_quality',
    'context_digest',
    'contextvars',
    'contract_error',
    'copy',
    'default_agent_search_mode',
    'delta_response',
    'describe_artifact',
    'describe_coord',
    'describe_rag',
    'describe_repo',
    'describe_status',
    'describe_task',
    'describe_work',
    'agent_diagnostics_enabled',
    'agent_response_budget_enabled',
    'detailed_diagnostics_enabled',
    'diagnostic_mcp_operation',
    'diagnostics_disabled_response',
    'efficiency_metadata',
    'ensure_state_version',
    'evidence_meta',
    'finalize_tool_accounting',
    'functools',
    'hashlib',
    'inspect',
    'is_rooted_path',
    'json',
    'json_dumps',
    'json_tokens',
    'load_config',
    'load_operational_mode',
    'local_ai_artifact',
    'local_ai_coord',
    'local_ai_rag',
    'local_ai_repo',
    'local_ai_status',
    'local_ai_task',
    'local_ai_work',
    'main',
    'math',
    'mcp',
    'ntpath',
    'operation_actions',
    'operation_contract',
    'operation_enabled',
    'operation_parameters_schema',
    'operation_tool_input_schema',
    'operation_tool_output_schema',
    'operational_mode_gate_error',
    'os',
    'pagination_bounds_error',
    'pop_accounting',
    'project_agent_response',
    'project_status_response',
    'project_pubsub_poll_response',
    'project_wait_event_response',
    'queue',
    'quote',
    're',
    'reject_retired_tenancy_fields',
    'repo_pipeline_step_schema',
    'reset_metadata',
    'result_id',
    'semantic_handoff_hint',
    'set_metadata',
    'targeted_semantic_handoff',
    'threading',
    'time',
    'tool_request_tokens',
    'uuid',
    'validate_operation_arguments',
    'validate_operation_call',
    'validate_operation_output',
    'validate_repo_pipeline_step',
]
