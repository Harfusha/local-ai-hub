"""Synthetic current-route fixture for bounded work guidance tests."""
from copy import deepcopy

from capability_evidence_support import execution_manifest_for_operations


def qualified_work_config(config=None):
    result = deepcopy(config) if config is not None else {}
    result.setdefault("features", {}).update(work_orchestrator=True, bounded_local_work=True)
    result.setdefault("hardware", {})["profile"] = "high"
    result.setdefault("work_orchestrator", {})["enabled"] = True
    result["_hardware"] = {**result.get("_hardware", {}), "profile": "high"}
    result["_execution_manifest"] = execution_manifest_for_operations((("local_ai_work", "submit"),))
    return result
