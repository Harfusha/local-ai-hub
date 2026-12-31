"""Attach bounded CLI syntax observations to stock discovery proposals.

Observations are obtained by the explicitly authorized staged-runtime probe.
They do not establish accepted values, device placement, quality or admission.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from . import selected_pack_installer as packs

_FLAGS = {
    "context_length": "--ctx-size",
    "threads": "--threads",
    "threads_batch": "--threads-batch",
    "batch_size": "--batch-size",
    "ubatch_size": "--ubatch-size",
}


def attach_stock_runtime_syntax(
    plan: dict[str, Any], candidates: Sequence[Mapping[str, Any]], observation: Mapping[str, Any],
) -> dict[str, Any]:
    """Annotate only the canonical stock candidate matching the probed runtime.

    This is advisory annotation, never authorization. Callers must obtain the
    observation directly from the authorized probe, not from caller JSON.
    """
    profile_id = observation.get("profile_id")
    if observation.get("schema") != "hub-recipe-runtime-probe/1" or not isinstance(profile_id, str):
        raise ValueError("recipe_runtime_syntax_observation_invalid")
    pack = packs.compose_portable_stock_pack(profile_id)
    profile = packs.stock._profile(profile_id)
    options = observation.get("advertised_options")
    if (observation.get("manifest_sha256") != pack.manifest_sha256
            or observation.get("runtime_executable_sha256") != profile["runtime"]["executable_sha256"]
            or not isinstance(options, list) or any(type(item) is not str for item in options)):
        raise ValueError("recipe_runtime_syntax_identity_mismatch")
    matching = [candidate for candidate in candidates if candidate.get("source_profile_id") == profile_id]
    if len(matching) != 1:
        raise ValueError("recipe_runtime_syntax_candidate_mismatch")
    candidate = matching[0]
    roles = candidate.get("roles")
    if not isinstance(roles, list) or len(roles) != 1:
        raise ValueError("recipe_runtime_syntax_candidate_mismatch")
    canonical = [item for item in packs.selected_stock_recipe_candidates(roles[0]) if item["id"] == profile_id]
    if len(canonical) != 1 or dict(candidate) != canonical[0]:
        raise ValueError("recipe_runtime_syntax_candidate_mismatch")
    for experiment in plan.get("experiments", []):
        if experiment.get("candidate_id") != candidate["id"]:
            continue
        evidence = experiment["runtime_knob_evidence"]
        proposed = evidence["proposed"]
        evidence["cli_syntax"] = {
            "observed": sorted(key for key in proposed if key in _FLAGS and _FLAGS[key] in options),
            "missing": sorted(key for key in proposed if key in _FLAGS and _FLAGS[key] not in options),
            "unmapped": sorted(key for key in proposed if key not in _FLAGS),
            "manifest_sha256": pack.manifest_sha256,
            "runtime_executable_sha256": observation["runtime_executable_sha256"],
            "runtime_roster_sha256": observation["runtime_roster_sha256"],
            "values_verified": False,
            "device_placement_verified": False,
        }
    return plan
