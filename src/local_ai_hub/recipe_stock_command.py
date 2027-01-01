"""Bind a canonical recipe experiment to the existing stock command factory.

This builds an invocation only. The caller owns resource admission, execution,
measurement and cleanup. No runtime is started by this module.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from .recipe_candidate_store import canonical_experiment_identity
from .selected_pack_installer import selected_stock_recipe_candidates, stock


def _stock_parameter_allowed(profile_id: Any, original: Mapping[str, Any], key: str, value: Any) -> bool:
    if key == "flash_attention":
        return (profile_id == "gemma-cpu-short-4k" and original.get(key) == "auto"
                and type(value) is str and value in {"on", "off"})
    if key == "cache_type_k":
        return (profile_id == "gemma-cpu-short-4k" and original.get(key) == "f16"
                and type(value) is str and value == "q8_0")
    return (key in {"context_length", "threads", "threads_batch", "batch_size", "ubatch_size"}
            and type(value) is int and type(original.get(key)) is int and 1 <= value <= original[key])


def catalog_recipe_variant(base: Mapping[str, Any], recipe: Mapping[str, Any]) -> dict[str, Any]:
    """Accept only the base or combinations of exact, allowed catalog changes."""
    original = base["recipe"]
    def same(left: Any, right: Any) -> bool:
        return type(left) is type(right) and left == right

    if not isinstance(recipe, Mapping) or set(recipe) != set(original):
        raise ValueError("recipe_stock_config_unsupported")
    changed = {key: value for key, value in recipe.items() if not same(value, original[key])}
    if not changed:
        return {}
    batch, micro = recipe.get("batch_size"), recipe.get("ubatch_size")
    if type(batch) is int and type(micro) is int and not 0 < micro <= batch:
        raise ValueError("recipe_stock_config_unsupported")
    covered = set()
    for option in base.get("experiment_options", ()):
        changes = option.get("parameters", {})
        if not isinstance(changes, Mapping) or not changes:
            continue
        if not all(key in original and _stock_parameter_allowed(base.get("source_profile_id"), original, key, value)
                   and same(recipe[key], value) for key, value in changes.items()):
            continue
        if set(changed) <= set(changes):
            return dict(changes)
        covered.update(key for key in changes if key in changed)
    if covered == set(changed):
        return changed
    raise ValueError("recipe_stock_config_unsupported")


def resolve_stock_recipe_profile(
    candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str, *,
    authorized_experiment_id: str, tuning_store: Any = None, tuning_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve only catalog-proposed settings for the exact authorized identity."""
    if authorized_experiment_id != experiment_id or canonical_experiment_identity(candidate, spec) != experiment_id:
        raise ValueError("recipe_stock_experiment_not_authorized")
    role = spec.get("role")
    if not isinstance(role, str):
        raise ValueError("recipe_stock_candidate_mismatch")
    matches = [row for row in selected_stock_recipe_candidates(role) if row["id"] == candidate.get("id")]
    keys = ("model_identity", "runtime_identity", "capability_predicates")
    if len(matches) != 1 or any(candidate.get(key) != matches[0].get(key) for key in keys):
        raise ValueError("recipe_stock_candidate_mismatch")
    selected = matches[0]
    profile = deepcopy(stock._profile(selected["source_profile_id"]))
    config = spec.get("config")
    if not isinstance(config, Mapping):
        raise ValueError("recipe_stock_config_unsupported")
    baseline = candidate.get("recipe")
    try:
        variant = catalog_recipe_variant(selected, baseline)
    except ValueError:
        raise ValueError("recipe_stock_candidate_mismatch") from None
    if variant:
        profile["route_settings"].update(variant)
        if config != baseline:
            raise ValueError("recipe_stock_config_unsupported")
        return profile
    options = [option["parameters"] for option in selected.get("experiment_options", ())]
    if config == baseline:
        return profile
    if not any(config == option for option in options):
        # Combined settings must be independently supported by stored successful
        # single-change measurements. Recompute the proposal from the catalog.
        from .recipe_autotuning import plan_recipe_tuning
        from .recipe_candidate_store import RecipeCandidateStore

        if not isinstance(tuning_store, RecipeCandidateStore) or not isinstance(tuning_policy, Mapping):
            raise ValueError("recipe_stock_config_unsupported")
        required = {"quality_floor", "maximum_quality_spread", "maximum_duration_ratio"}
        if set(tuning_policy) != required:
            raise ValueError("recipe_stock_config_unsupported")
        baseline_spec = {**spec, "config": baseline}
        plan = plan_recipe_tuning(tuning_store, selected, baseline_spec, max_proposals=16, **tuning_policy)
        if not any(p["kind"] == "combined" and p["experiment_id"] == experiment_id
                   and p["scheduler_input"]["spec"]["config"] == config for p in plan["proposals"]):
            raise ValueError("recipe_stock_config_unsupported")
    route = profile["route_settings"]
    for key, value in config.items():
        if (not _stock_parameter_allowed(selected["source_profile_id"], route, key, value)
                or value == route.get(key)):
            raise ValueError("recipe_stock_config_unsupported")
        route[key] = value
    return profile


class RecipeStockCommandFactory:
    """Delegate command construction to the qualified stock factory."""

    def __init__(self, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str,
                 *, authorized_experiment_id: str, stock_factory: Any,
                 tuning_store: Any = None, tuning_policy: Mapping[str, Any] | None = None) -> None:
        self._profile = resolve_stock_recipe_profile(
            candidate, spec, experiment_id, authorized_experiment_id=authorized_experiment_id,
            tuning_store=tuning_store, tuning_policy=tuning_policy,
        )
        self._factory = stock_factory

    def __call__(self, profile: Mapping[str, Any], paths: Mapping[str, str], executable: Any,
                 port: int, model_id: str) -> Any:
        if profile.get("profile_id") != self._profile.get("profile_id"):
            raise ValueError("recipe_stock_profile_mismatch")
        return self._factory(deepcopy(self._profile), paths, executable, port, model_id)


def create_recipe_stock_smoke(
    runtime_executable: Any, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str, *,
    authorized_experiment_id: str, tuning_store: Any = None, tuning_policy: Mapping[str, Any] | None = None,
    option_probe: Any = None, **smoke_options: Any,
) -> Any:
    """Build the existing bounded native smoke runner for an authorized recipe.

    The caller must supply a verified staged pack and hold resource admission.
    Smoke verifies startup and cleanup only, never task quality or activation.
    """
    from .managed_stock_smoke import NativeStockPackSmoke, SelectedStockLlamaServerCommandFactory

    stock_factory = (SelectedStockLlamaServerCommandFactory() if option_probe is None
                     else SelectedStockLlamaServerCommandFactory(option_probe))
    command = RecipeStockCommandFactory(
        candidate, spec, experiment_id, authorized_experiment_id=authorized_experiment_id,
        stock_factory=stock_factory, tuning_store=tuning_store, tuning_policy=tuning_policy,
    )
    return NativeStockPackSmoke(runtime_executable, command, **smoke_options)
