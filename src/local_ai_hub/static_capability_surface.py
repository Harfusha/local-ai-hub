"""Versioned configured MCP discovery, independent of operating mode/readiness.

The daemon exposes only a bounded static projection of its already-loaded
effective configuration. Never include role/model names, provider URLs,
paths, historical evidence, free resources or request content. The local
client validates the exact registry and parsed configuration identity before
using this projection for discovery; runtime admission remains authoritative.
"""
from __future__ import annotations

from copy import copy
from functools import lru_cache
import hashlib
import json
from typing import Any, TypeGuard

from . import __version__
from .features import FeatureSet
from .operation_contracts import (
    ASYNC_JOB_ACTIONS, CAPABILITY_REGISTRY, HARDWARE_PROFILE_ORDER, OPERATION_CONTRACTS,
    capability_minimum_profile, capability_profile_available, operation_actions, operation_enabled,
)

STATIC_SURFACE_PATH = "/api/capabilities?surface=static"
STATIC_SURFACE_VERSION = 2
STATIC_SURFACE_MAX_BYTES = 32 * 1024

# Explicit allowlist of primitive derived values used by FeatureSet's
# selector/schema methods. No dynamic vars(fs)/config dump across transport.
_FLAGS = {
    name: name for name in (
        "status", "repo", "commands", "coord", "artifacts", "rag", "async_jobs",
        "task_tool_available", "task_tools_enabled", "tasks", "complex_text_enabled",
        "deterministic_compression", "vision", "code_intelligence", "serena",
        "preprocessing", "subagents", "agent_os", "work_orchestrator", "laya_enabled",
        "laya", "code_generation_enabled", "automation_enabled", "transcription_enabled",
        "transcription_task_enabled", "embedding_retrieval_enabled", "reranking_enabled",
        "bounded_work_allowed", "bounded_work_enabled", "search_summaries", "enriched_search",
        "batch_replacement", "local_diagnostic_dispatch", "speculative_lint",
    )
}
_FLAGS["text_route_configured"] = "_text_route_configured"
# The nested diagnostic_artifacts field is reserved for private payloads.
# Publish only the boolean policy flag in the static discovery receipt.
_FLAGS["diagnostic_artifacts_enabled"] = "diagnostic_artifacts"

# Do not let a projection broaden locally disabled independent policy gates.
# Hardware tuning can supply model routes/vision/auxiliary identities; these
# explicit operator gates are not contingent on physical discovery.
_LOCAL_POLICY_GATES = (
    "status", "repo", "commands", "coord", "artifacts", "rag", "async_jobs",
    "task_tool_available", "task_tools_enabled", "deterministic_compression",
    "code_intelligence", "serena", "preprocessing", "agent_os", "work_orchestrator",
    "laya_enabled", "automation_enabled", "transcription_enabled",
    "transcription_task_enabled", "bounded_work_allowed", "enriched_search",
    "batch_replacement", "diagnostic_artifacts_enabled", "local_diagnostic_dispatch", "speculative_lint",
)

_KEYS = {
    "success", "surface", "surface_version", "hub_version", "config_revision",
    "registry_revision", "hardware_profile", "text_capability_profile", "feature_flags",
    "tool_actions", "async_job_actions",
}


def _revision(value: Any) -> TypeGuard[str]:
    return type(value) is str and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


@lru_cache(maxsize=1)
def static_registry_revision() -> str:
    """One digest of the in-memory static registry per Python process."""
    data = json.dumps(
        {"operations": OPERATION_CONTRACTS, "capabilities": CAPABILITY_REGISTRY,
         "async_job_actions": ASYNC_JOB_ACTIONS, "surface_version": STATIC_SURFACE_VERSION},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    )
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _actions(features: FeatureSet) -> dict[str, list[str]]:
    return {
        name: list(operation_actions(name, features)) if operation_enabled(features, name) else []
        for name in OPERATION_CONTRACTS
    }


def _job_actions(features: FeatureSet) -> list[str]:
    return [action for action in ASYNC_JOB_ACTIONS if features.async_job_action_enabled(action)]


def _unavailable() -> tuple[int, dict[str, Any]]:
    return 503, {
        "success": False, "surface": "static", "error_code": "static_surface_unavailable",
        "error": "A complete configured capability projection is unavailable.",
        "terminal": True, "retryable": False,
    }


def build_static_capability_surface(config: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Project actual loaded server configuration, without diagnostics or disk IO."""
    if not isinstance(config, dict):
        return _unavailable()
    revision = config.get("_static_capability_config_revision")
    inventory = config.get("_hardware", {})
    if (not _revision(revision) or not isinstance(inventory, dict)
            or inventory.get("inventory_deferred") is True or inventory.get("detection_error")
            or inventory.get("profile") not in HARDWARE_PROFILE_ORDER
            or not isinstance(inventory.get("gpus"), list)):
        return _unavailable()
    try:
        # FeatureSet's static projection reads config only, never provider
        # readiness, evidence files, or model weights.
        features = FeatureSet(config)
        result = {
            "success": True,
            "surface": "static",
            "surface_version": STATIC_SURFACE_VERSION,
            "hub_version": __version__,
            "config_revision": revision,
            "registry_revision": static_registry_revision(),
            "hardware_profile": features.hardware_profile,
            "text_capability_profile": features.text_capability_profile,
            "feature_flags": {name: getattr(features, attr) for name, attr in _FLAGS.items()},
            "tool_actions": _actions(features),
            "async_job_actions": _job_actions(features),
        }
        if len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > STATIC_SURFACE_MAX_BYTES:
            return _unavailable()
        return 200, result
    except Exception:
        # Discovery is optional. Do not expose a raw provider/config exception
        # or broaden the catalog when a configured projection cannot be built.
        return _unavailable()


def observed_static_config_revision(surface: Any) -> str | None:
    """Recognize a bounded catalog identity, not authorization across revisions."""
    if (type(surface) is not dict or set(surface) != _KEYS
            or surface["success"] is not True or surface["surface"] != "static"
            or type(surface["surface_version"]) is not int
            or surface["surface_version"] != STATIC_SURFACE_VERSION
            or surface["hub_version"] != __version__
            or surface["registry_revision"] != static_registry_revision()
            or not _revision(revision := surface["config_revision"])):
        return None
    flags, actions, jobs = surface["feature_flags"], surface["tool_actions"], surface["async_job_actions"]
    if (type(flags) is not dict or set(flags) != set(_FLAGS)
            or any(type(value) is not bool for value in flags.values())
            or type(actions) is not dict or set(actions) != set(OPERATION_CONTRACTS)
            or any(type(rows) is not list or any(type(row) is not str for row in rows)
                   or len(rows) != len(set(rows))
                   or not set(rows) <= set(OPERATION_CONTRACTS[tool]["action_order"])
                   for tool, rows in actions.items())
            or type(jobs) is not list or any(type(row) is not str for row in jobs)
            or len(jobs) != len(set(jobs)) or not set(jobs) <= set(ASYNC_JOB_ACTIONS)
            or type(surface["hardware_profile"]) is not str
            or type(surface["text_capability_profile"]) is not str
            or surface["hardware_profile"] not in HARDWARE_PROFILE_ORDER
            or surface["text_capability_profile"] not in HARDWARE_PROFILE_ORDER):
        return None
    return revision


def apply_static_capability_surface(
    config: dict[str, Any], features: FeatureSet, surface: Any,
) -> FeatureSet | None:
    """Validate a bounded receipt and reconstruct only configured discovery.

    Reject foreign/stale config or registry, altered actions/flags, unknown
    fields, and inconsistent capability ceilings. Leave the caller's prior
    snapshot untouched on any failure. A successful projection does not prove
    models are loaded, requests will run, or historical evaluation succeeded.
    """
    if not isinstance(config, dict) or type(surface) is not dict or set(surface) != _KEYS:
        return None
    local_revision = config.get("_static_capability_config_revision")
    try:
        registry_revision = static_registry_revision()
    except Exception:
        return None
    if (not _revision(local_revision) or surface["success"] is not True
            or surface["surface"] != "static" or type(surface["surface_version"]) is not int
            or surface["surface_version"] != STATIC_SURFACE_VERSION
            or surface["hub_version"] != __version__ or surface["config_revision"] != local_revision
            or surface["registry_revision"] != registry_revision):
        return None
    profile, ceiling = surface["hardware_profile"], surface["text_capability_profile"]
    if (profile not in HARDWARE_PROFILE_ORDER or ceiling not in HARDWARE_PROFILE_ORDER
            or not capability_profile_available(profile, ceiling)):
        return None
    # A configured non-auto requested tier must be preserved. Only the
    # observed physical ceiling may narrow it.
    raw_hardware = config.get("hardware", {})
    requested = raw_hardware.get("profile") if isinstance(raw_hardware, dict) else None
    requested = requested.strip().lower() if isinstance(requested, str) else None
    if requested in HARDWARE_PROFILE_ORDER and profile != requested:
        return None
    flags = surface["feature_flags"]
    if (type(flags) is not dict or set(flags) != set(_FLAGS)
            or any(type(value) is not bool for value in flags.values())):
        return None
    if any(flags[name] and not getattr(features, _FLAGS[name], False) for name in _LOCAL_POLICY_GATES):
        return None
    raw_flags = config.get("features", {})
    raw_flags = raw_flags if isinstance(raw_flags, dict) else {}
    # The deferred default ollama_subagents.enabled=false may be replaced
    # by auto-tuning on the actual host. The server's same raw-config revision
    # still binds any explicit override; the independent feature opt-out and
    # local known profile names cannot be broadened.
    if ((flags["vision"] and raw_flags.get("vision") is False)
            or (flags["subagents"] and (raw_flags.get("subagents") is False
                                       or not features.subagent_profiles))
            or ((flags["embedding_retrieval_enabled"] or flags["reranking_enabled"])
                and (not flags["rag"] or raw_flags.get("local_models") is False))
            or (flags["reranking_enabled"] and raw_flags.get("reranker") is False)):
        return None
    tasks = flags["task_tools_enabled"] and flags["text_route_configured"]
    complex_text = tasks
    work_minimum = capability_minimum_profile("local_ai_work", "submit")
    work_available = capability_profile_available(ceiling, work_minimum)
    if ((flags["task_tools_enabled"] and not flags["task_tool_available"])
            or flags["transcription_task_enabled"] is not flags["task_tools_enabled"]
            or flags["laya"] is not flags["laya_enabled"]
            or flags["tasks"] is not tasks or flags["complex_text_enabled"] is not complex_text
            or flags["code_generation_enabled"] is not complex_text
            or (flags["subagents"] and not tasks)
            or (flags["vision"] and not flags["task_tools_enabled"])
            or flags["search_summaries"] is not (flags["repo"] and tasks)
            or flags["bounded_work_enabled"] is not (
                flags["work_orchestrator"] and flags["bounded_work_allowed"] and tasks and work_available
            )):
        return None
    listed = surface["tool_actions"]
    jobs = surface["async_job_actions"]
    if (type(listed) is not dict or set(listed) != set(OPERATION_CONTRACTS)
            or any(type(values) is not list or len(values) > len(OPERATION_CONTRACTS[name]["action_order"])
                   or any(type(value) is not str for value in values)
                   for name, values in listed.items())
            or type(jobs) is not list or len(jobs) > len(ASYNC_JOB_ACTIONS)
            or any(type(value) is not str for value in jobs)):
        return None
    projected = copy(features)
    for name, value in flags.items():
        setattr(projected, _FLAGS[name], value)
    projected.hardware_profile = profile
    projected.text_capability_profile = ceiling
    projected.bounded_work_minimum_profile = work_minimum
    projected.bounded_work_profile_available = work_available
    projected.assist_kinds = ("classify", "extract", "summarize") if tasks else ()
    projected.code_generation_actions = ("complete_code", "scaffold", "speculative_draft") if complex_text else ()
    # The receipt intentionally carries no model names. Do not invent a
    # selected model or endorse possibly incomplete deferred role names.
    projected._configured_text_models = ()
    if projected.embedding_retrieval_enabled:
        projected.embedding_disabled_reason = None
    elif projected.embedding_disabled_reason is None:
        projected.embedding_disabled_reason = "static_embedding_route_unavailable"
    if projected.reranking_enabled:
        projected.reranking_disabled_reason = None
    elif projected.reranking_disabled_reason is None:
        projected.reranking_disabled_reason = "static_reranking_route_unavailable"
    if listed != _actions(projected) or jobs != _job_actions(projected):
        return None
    return projected
