"""Explain the next qualification path when the stock catalog has no match.

Catalog declarations are estimates and documentation pointers, never runtime
proof. This planner does not acquire artifacts or authorize execution.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


_LLAMA_DOCS = (
    "https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md",
    "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md",
)


def plan_discovery_alternatives(plan: Mapping[str, Any], candidates: list[dict], *,
                                preferred_model_ids: tuple[str, ...] = ()) -> dict:
    """Rank declared alternatives only after the qualified path is exhausted."""
    if plan.get("baseline") is not None:
        return {"status": "qualified_path_available", "alternatives": [], "execution_authorized": False}
    rejected = {row["candidate_id"]: row.get("reasons", []) for row in plan.get("rejected_candidates", [])}
    alternatives, excluded = [], []
    for candidate in candidates:
        cid = candidate["id"]
        backend = str(candidate.get("backend_id", ""))
        reasons = list(rejected.get(cid, []))
        # A qualification gap alone is actionable. Hardware, role and unknown
        # capability failures must be resolved before proposing a run.
        blockers = [reason for reason in reasons if reason != "candidate_not_qualified"]
        if "vulkan" in backend.casefold() or not backend.startswith("llama_cpp:"):
            blockers.append("backend_not_supported_for_discovery")
        if blockers:
            excluded.append({"candidate_id": cid, "reasons": sorted(set(blockers))})
            continue
        artifacts = candidate.get("artifact_provenance", [])
        sizes = [item.get("size_bytes") for item in artifacts if isinstance(item, Mapping)]
        weight_bytes = sum(sizes) if sizes and all(type(n) is int and n > 0 for n in sizes) else None
        model_id = candidate.get("model_id")
        alternatives.append({
            "candidate_id": cid, "model_id": model_id, "backend_id": backend,
            "reuses_preferred_model": model_id in preferred_model_ids,
            "qualification_needed": "candidate_not_qualified" in reasons,
            "documentation": list(_LLAMA_DOCS),
            "resource_estimate": {"artifact_bytes": weight_bytes, "ram_bytes": None,
                                  "vram_bytes": None, "status": "artifact_size_only"},
            "recipe": dict(candidate.get("recipe", {})),
            "runtime_supported_parameters": list(candidate.get("runtime_supported_parameters", [])),
            "next_actions": ["verify_runtime_and_device_capabilities", "estimate_peak_memory",
                             "obtain_artifact_and_execution_approval", "measure_repeated_baseline"],
        })
    alternatives.sort(key=lambda row: (not row["reuses_preferred_model"],
                                        row["resource_estimate"]["artifact_bytes"] is None,
                                        row["resource_estimate"]["artifact_bytes"] or 0,
                                        row["candidate_id"]))
    return {"status": "qualification_required" if alternatives else "capability_evidence_required",
            "alternatives": alternatives, "excluded": sorted(excluded, key=lambda row: row["candidate_id"]),
            "execution_authorized": False, "installation_authorized": False}
