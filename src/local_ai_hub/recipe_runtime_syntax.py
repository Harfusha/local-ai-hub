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
    "flash_attention": "--flash-attn",
    "cache_type_k": "--cache-type-k",
}


def _command_template(observation: Mapping[str, Any], baseline: Mapping[str, Any],
                      changes: Mapping[str, Any]) -> list[str] | None:
    """Adjust only catalog-bounded values in a probed stock command."""
    template = observation.get("command_template")
    options = observation.get("advertised_options")
    if (observation.get("command_error") is not None or not isinstance(template, list)
            or not template or any(type(arg) is not str for arg in template)
            or not isinstance(changes, Mapping) or not changes):
        return None
    argv = list(template)
    for key, value in changes.items():
        flag = _FLAGS.get(key)
        original = baseline.get(key)
        if flag is None or flag not in options or argv.count(flag) != 1:
            return None
        if key in {"flash_attention", "cache_type_k"}:
            from .recipe_stock_command import _stock_parameter_allowed

            if not _stock_parameter_allowed(observation.get("profile_id"), baseline, key, value):
                return None
        elif type(value) is not int or type(original) is not int or not 1 <= value < original:
            return None
        index = argv.index(flag) + 1
        if index >= len(argv) or argv[index] != str(original):
            return None
        argv[index] = str(value)
    return argv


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
    if len(canonical) != 1:
        raise ValueError("recipe_runtime_syntax_candidate_mismatch")
    base = canonical[0]
    variant = {}
    if dict(candidate) != base:
        from .recipe_stock_command import catalog_recipe_variant
        try:
            variant = catalog_recipe_variant(base, candidate.get("recipe"))
        except ValueError:
            raise ValueError("recipe_runtime_syntax_candidate_mismatch") from None
        mutable = {"recipe", "experiment_options", "qualification_status", "qualification_evidence",
                   "qualified_portable_requirements", "qualified_measurement", "activation_authorized"}
        if (not variant or candidate.get("qualification_status") != "qualified"
                or candidate.get("activation_authorized") is not False
                or candidate.get("experiment_options") != []
                or any(candidate.get(key) != value for key, value in base.items() if key not in mutable)
                or set(candidate) - set(base) - mutable):
            raise ValueError("recipe_runtime_syntax_candidate_mismatch")
    unavailable = observation.get("runtime_probe_status") == "unavailable"
    if unavailable:
        if (options or observation.get("command_template") is not None
                or observation.get("command_error") not in
                {"recipe_runtime_probe_help_failed", "recipe_runtime_probe_help_unverified"}):
            raise ValueError("recipe_runtime_syntax_observation_invalid")
        plan["runtime_probe"] = {
            "candidate_id": candidate["id"], "status": "unavailable",
            "reason": observation["command_error"], "device_placement_verified": False,
            "execution_authorized": False,
        }
    guidance = plan.get("fallback_guidance")
    if isinstance(guidance, dict):
        for row in guidance.get("candidates", []):
            if isinstance(row, dict) and row.get("candidate_id") == candidate["id"]:
                fingerprint = row.get("runtime_fingerprint")
                if isinstance(fingerprint, dict):
                    fingerprint.update({
                        "status": "runtime_probe_unavailable" if unavailable else "runtime_syntax_observed",
                        "sha256": observation["runtime_executable_sha256"],
                        "digest_kind": "runtime_executable_sha256",
                        "runtime_roster_sha256": observation["runtime_roster_sha256"],
                        "manifest_sha256": pack.manifest_sha256,
                        "device_placement_verified": False,
                    })
    commands = {}
    allowed_options = [option["parameters"] for option in candidate.get("experiment_options", [])]
    for experiment in plan.get("experiments", []):
        if experiment.get("candidate_id") != candidate["id"]:
            continue
        changes = experiment.get("parameters")
        command = (_command_template(observation, candidate["recipe"], changes)
                   if changes in allowed_options else None)
        commands[experiment["id"]] = command
        experiment["command_template"] = command
        if command is None:
            experiment["scheduler_input"] = None
        if unavailable:
            experiment["runtime_command_state"] = "unavailable"
        evidence = experiment["runtime_knob_evidence"]
        proposed = evidence["proposed"]
        evidence["cli_syntax"] = {
            "observed": sorted(key for key in proposed if key in _FLAGS and _FLAGS[key] in options),
            "missing": [] if unavailable else sorted(key for key in proposed if key in _FLAGS and _FLAGS[key] not in options),
            "unmapped": sorted(key for key in proposed if key not in _FLAGS),
            "manifest_sha256": pack.manifest_sha256,
            "runtime_executable_sha256": observation["runtime_executable_sha256"],
            "runtime_roster_sha256": observation["runtime_roster_sha256"],
            "values_verified": False,
            "device_placement_verified": False,
            **({"status": "unavailable"} if unavailable else {}),
        }
    baseline_command = (_command_template(observation, base["recipe"], variant) if variant
                        else observation.get("command_template"))
    baseline_valid = (observation.get("command_error") is None
                      and isinstance(baseline_command, list) and bool(baseline_command)
                      and all(type(arg) is str for arg in baseline_command))
    # Tuning proposals are separate from discovery's initial schedule. Bind
    # their exact identities to the same probed command, including combinations.
    from .recipe_candidate_store import canonical_experiment_identity
    from .recipe_stock_command import catalog_recipe_variant

    tunings = [plan.get("tuning")]
    tunings.extend(row.get("tuning") for row in plan.get("tuning_by_candidate", []) if isinstance(row, dict))
    seen_tunings = set()
    for tuning in tunings:
        if not isinstance(tuning, dict) or id(tuning) in seen_tunings:
            continue
        seen_tunings.add(id(tuning))
        for proposal in tuning.get("proposals", []):
            if not isinstance(proposal, dict):
                continue
            source = proposal.get("scheduler_input")
            if not isinstance(source, Mapping):
                continue
            proposed_candidate, spec = source.get("candidate"), source.get("spec")
            if not isinstance(proposed_candidate, Mapping) or proposed_candidate.get("id") != candidate["id"]:
                continue
            command = None
            try:
                if (not isinstance(spec, Mapping)
                        or any(proposed_candidate.get(key) != candidate.get(key) for key in
                               ("model_identity", "runtime_identity", "capability_predicates", "recipe"))
                        or canonical_experiment_identity(proposed_candidate, spec) != proposal.get("experiment_id")
                        or not isinstance(spec.get("config"), Mapping)):
                    raise ValueError("recipe_runtime_syntax_proposal_mismatch")
                target = {**candidate["recipe"], **spec["config"]}
                changes = catalog_recipe_variant(base, target)
                changes = {key: value for key, value in changes.items() if value != base["recipe"].get(key)}
                command = (_command_template(observation, base["recipe"], changes) if changes
                           else list(baseline_command) if baseline_valid else None)
            except (TypeError, ValueError, KeyError):
                command = None
            proposal["command_template"] = command
            proposal["runtime_command_state"] = "syntax_only" if command else "unavailable"
            if unavailable:
                proposal["scheduler_input"] = None
            proposal["device_placement_verified"] = False
    benchmark = plan.get("benchmark", {})
    groups = benchmark.get("candidate_schedules")
    schedules = ([group["schedule"] for group in groups] if isinstance(groups, list)
                 else [benchmark.get("schedule", [])])
    for item in (item for schedule in schedules for item in schedule):
        if item.get("candidate_id") != candidate["id"]:
            continue
        command = (list(baseline_command) if baseline_valid else None) if item.get("kind") == "baseline" else commands.get(item.get("experiment_id"))
        item["command_template"] = command
        if command is None:
            item["scheduler_input"] = None
            item["runtime_command_state"] = "unavailable"
        else:
            item["runtime_command_state"] = "syntax_only"
    return plan
