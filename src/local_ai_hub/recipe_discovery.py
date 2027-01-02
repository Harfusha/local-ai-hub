"""Deterministic, non-executing discovery plans for inference recipes."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
import hashlib
import json
import math
from typing import Any

from .optimization_feature_compatibility import option_compatibility_reason
from .recipe_accelerator_inventory import match_portable_capability
from .recipe_candidate_store import RecipeCandidateStoreError, canonical_experiment_identity
from .recipe_metrics import (
    METRIC_DIRECTIONS, OPTIONAL_METRICS, PRIORITY_METRICS, dominates, metric_number, priority_metric_value,
)
from .recipe_task_execution_adapter import RECIPE_EXECUTION_BLOCKERS


_QUALIFIED = {"qualified", "active"}
_METRICS = tuple(METRIC_DIRECTIONS)


def _text(value: Any) -> bool:
    return type(value) is str and bool(value.strip()) and value == value.strip() and "\0" not in value


def _features(value: Any) -> set[str]:
    if isinstance(value, Mapping):
        return {key for key, enabled in value.items() if _text(key) and enabled is True}
    if isinstance(value, (list, tuple, set, frozenset)):
        return {item for item in value if _text(item)}
    return set()


def _requirements(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set, frozenset)):
        return sorted({item for item in value if _text(item)})
    return []


def _valid_string_list(value: Any) -> bool:
    return isinstance(value, (list, tuple, set, frozenset)) and all(_text(item) for item in value)


def _valid_resources(value: Any) -> bool:
    return isinstance(value, Mapping) and all(
        _text(key) and type(amount) in (int, float) and math.isfinite(amount) and amount >= 0
        for key, amount in value.items()
    )


def _malformed_candidate_reasons(candidate: Mapping[str, Any]) -> list[str]:
    reasons: list[str] = []
    for field in ("id", "model_id", "backend_id"):
        if not _text(candidate.get(field)):
            reasons.append(f"malformed_{field}")
    if not _valid_string_list(candidate.get("roles")) or not candidate.get("roles"):
        reasons.append("malformed_roles")
    for field in ("requires", "forbids", "preferred_capabilities"):
        if field in candidate and not _valid_string_list(candidate[field]):
            reasons.append(f"malformed_{field}")
    if "min_resources" in candidate and not _valid_resources(candidate["min_resources"]):
        reasons.append("malformed_min_resources")
    if "recipe" in candidate and not isinstance(candidate["recipe"], Mapping):
        reasons.append("malformed_recipe")
    elif "recipe" in candidate:
        try:
            json.dumps(dict(candidate["recipe"]), sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            reasons.append("malformed_recipe")
    quality = candidate.get("quality_score")
    if quality is not None and (type(quality) not in (int, float) or not math.isfinite(quality) or quality < 0):
        reasons.append("malformed_quality_score")
    options = candidate.get("experiment_options", ())
    if not isinstance(options, (list, tuple)):
        reasons.append("malformed_experiment_options")
    else:
        for option in options:
            if not isinstance(option, Mapping) or not _text(option.get("id")) or not isinstance(option.get("parameters"), Mapping):
                reasons.append("malformed_experiment_option")
                break
            if "requires" in option and not _valid_string_list(option["requires"]):
                reasons.append("malformed_experiment_requires")
                break
            gain = option.get("expected_gain", 0)
            if type(gain) not in (int, float) or not math.isfinite(gain):
                reasons.append("malformed_experiment_gain")
                break
            try:
                json.dumps(dict(option["parameters"]), sort_keys=True, separators=(",", ":"), allow_nan=False)
            except (TypeError, ValueError):
                reasons.append("malformed_experiment_parameters")
                break
    return sorted(set(reasons))


_IDENTITY_PROVENANCE_KEYS = {
    "version", "revision", "sha256", "digest", "build",
    "artifact_set_sha256", "model_version", "model_revision", "model_sha256",
    "backend_version", "backend_build", "backend_sha256",
    "runtime_version", "runtime_build", "runtime_sha256",
    "manifest_version", "manifest_sha256",
}
_IDENTITY_PROVENANCE_GROUPS = {"model", "backend", "runtime", "manifest", "artifact", "artifact_set"}


def _identity_scalar(value: Any) -> str | int | None:
    if isinstance(value, str):
        return value.strip() or None
    if type(value) is int:
        return value
    return None


def _identity_provenance(value: Any) -> Any:
    if not isinstance(value, Mapping):
        return None
    result: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            continue
        if key in _IDENTITY_PROVENANCE_KEYS:
            scalar = _identity_scalar(item)
            if scalar is not None:
                result[key] = scalar
        elif key in _IDENTITY_PROVENANCE_GROUPS:
            nested = _identity_provenance(item)
            if nested:
                result[key] = nested
    return result or None


def _versioned_identity(candidate: Mapping[str, Any]) -> dict[str, Any]:
    provenance = _provenance(candidate)
    identity: dict[str, Any] = {}
    for key, value in provenance.items():
        if isinstance(value, Mapping):
            filtered = _identity_provenance(value)
            if filtered:
                identity[key] = filtered
        else:
            scalar = _identity_scalar(value)
            if scalar is not None:
                identity[key] = scalar
    return identity


def _experiment_id(candidate: Mapping[str, Any], option: Mapping[str, Any]) -> str:
    predicate = {
        "requires": _requirements(candidate.get("requires")),
        "forbids": _requirements(candidate.get("forbids")),
        "min_resources": dict(sorted(candidate.get("min_resources", {}).items())),
        "option_requires": _requirements(option.get("requires")),
    }
    identity = {
        "candidate_id": candidate["id"],
        "model_id": candidate["model_id"],
        "backend_id": candidate["backend_id"],
        "option_id": option["id"],
        "parameters": option["parameters"],
        "capability_predicate": predicate,
    }
    versioned_identity = _versioned_identity(candidate)
    if versioned_identity:
        identity["versioned_base"] = {
            "recipe": candidate.get("recipe", {}),
            "provenance": versioned_identity,
        }
    payload = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def prepare_benchmark_suite(role: str, data: Mapping[str, Any]) -> tuple[dict, frozenset[str]]:
    """Bind caller-supplied held-out data to an existing native benchmark contract."""
    if not isinstance(data, Mapping):
        raise ValueError("recipe_benchmark_data_invalid")
    common = {"kind", "seed", "quality_floor"}
    kind = data.get("kind")
    if kind == "preprocessing" and role == "preprocessing":
        required = common | {"suite_id", "cases", "output_schema"}
    elif kind == "nomic_cpu_embedding" and role == "embedding":
        required = common | {"dataset_json"}
    else:
        raise ValueError("recipe_benchmark_data_role_mismatch")
    if set(data) - {"max_experiments"} != required:
        raise ValueError("recipe_benchmark_data_fields_invalid")
    budget = data.get("max_experiments", 10)
    if type(budget) is not int or not 1 <= budget <= 100:
        raise ValueError("recipe_benchmark_data_limits_invalid")
    seed, floor = data["seed"], data["quality_floor"]
    if (type(seed) is not int or not 0 <= seed <= 2**31 - 1
            or type(floor) not in (int, float) or not math.isfinite(floor) or not 0 <= floor <= 1):
        raise ValueError("recipe_benchmark_data_limits_invalid")
    if kind == "preprocessing":
        from .preprocessing_paired_benchmark import validate_grounded_cases
        from .recipe_preprocessing_benchmark import METHOD

        if not _text(data["suite_id"]):
            raise ValueError("recipe_benchmark_suite_id_invalid")
        cases, schema = data["cases"], data["output_schema"]
        if len(json.dumps([cases, schema], allow_nan=False).encode()) > 2_000_000:
            raise ValueError("recipe_benchmark_data_too_large")
        validate_grounded_cases(cases, schema)
        raw = json.dumps({"cases": cases, "output_schema": schema}, sort_keys=True,
                         ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        digest = hashlib.sha256(raw).hexdigest()
        suite_id, method = data["suite_id"], {"id": METHOD}
        profiles = frozenset({"gemma-cpu-short-4k", "qwen-cuda-short-q4-dflash2-n7",
                              "qwen-cuda-long-q4-dflash2-n7"})
    else:
        from .embedding_retrieval_eval import parse_heldout_retrieval_dataset
        from .recipe_nomic_cpu_benchmark import NOMIC_CPU_RECIPE_METHOD

        raw = data["dataset_json"]
        if type(raw) is not str or len(raw.encode()) > 2_000_000 or seed != 0:
            raise ValueError("recipe_benchmark_embedding_data_invalid")
        _, digest = parse_heldout_retrieval_dataset(raw.encode())
        suite_id, method = "embedding_retrieval_dataset.v1", dict(NOMIC_CPU_RECIPE_METHOD)
        profiles = frozenset({"nomic-notebook-cpu-batch8-t4"})
    return {"suite_id": suite_id, "data_sha256": digest, "seed": seed,
            "methodology": method, "quality_floor": floor, "max_experiments": budget}, profiles


def _missing_workload_identity(suite: Mapping[str, Any]) -> list[str]:
    missing = []
    if not _text(suite.get("suite_id")):
        missing.append("suite_id")
    digest = suite.get("data_sha256")
    if type(digest) is not str or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        missing.append("data_sha256")
    seed = suite.get("seed")
    if not (type(seed) is int or (type(seed) is str and seed.strip())):
        missing.append("seed")
    method = suite.get("methodology")
    if not isinstance(method, Mapping) or not _text(method.get("id")):
        missing.append("methodology")
    return missing


def _scheduled_experiment_identity(
    candidate: Mapping[str, Any], option: Mapping[str, Any], *, role: str,
    benchmark_suite: Mapping[str, Any] | None,
) -> tuple[str, str, dict[str, Any] | None]:
    """Use the experiment store's identity and payload when provenance is complete."""
    model = candidate.get("model_identity")
    runtime = candidate.get("runtime_identity")
    suite = benchmark_suite if isinstance(benchmark_suite, Mapping) else {}
    exact_candidate = (
        isinstance(model, Mapping) and isinstance(runtime, Mapping)
        and isinstance(candidate.get("capability_predicates"), Mapping)
    )
    exact_workload = not _missing_workload_identity(suite)
    if exact_candidate and exact_workload:
        scheduler_candidate = {
            "id": candidate.get("id"),
            "qualification_status": candidate.get("qualification_status"),
            "role": role,
            "model_identity": dict(model),
            "runtime_identity": dict(runtime),
            "capability_predicates": dict(candidate["capability_predicates"]),
            "recipe": dict(candidate.get("recipe", {})) if isinstance(candidate.get("recipe", {}), Mapping) else {},
        }
        spec = {
            "role": role,
            "workload": {"suite_id": suite["suite_id"], "data_sha256": suite["data_sha256"]},
            "seed": suite["seed"],
            "methodology": dict(suite["methodology"]),
            "config": dict(option.get("parameters", {})),
        }
        try:
            experiment_id = canonical_experiment_identity(scheduler_candidate, spec)
            return experiment_id, "recipe_experiment_store_v1", {"candidate": scheduler_candidate, "spec": spec}
        except (RecipeCandidateStoreError, TypeError, ValueError):
            return _experiment_id(candidate, option), "exact_identity_invalid", None
    missing = []
    if not exact_candidate:
        missing.append("exact_model_runtime_capability_identity")
    if not exact_workload:
        missing.append("suite_data_seed_methodology")
    return _experiment_id(candidate, option), "plan_only_missing:" + ",".join(missing), None


def _bind_recommended_recipe(
    measurement: Mapping[str, Any] | None, candidates: Sequence[tuple[Mapping[str, Any], list[str]]],
    *, role: str, benchmark_suite: Mapping[str, Any] | None, features: set[str],
) -> dict[str, Any]:
    """Bind advice to an exact catalog experiment before exposing a configuration."""
    if measurement is None:
        return {"status": "no_recommendation"}
    for candidate, _ in candidates:
        if candidate["id"] != measurement.get("candidate_id"):
            continue
        recipe = candidate.get("recipe", {})
        options = candidate.get("experiment_options", ())
        if not isinstance(recipe, Mapping) or not isinstance(options, (list, tuple)):
            break
        eligible_options = []
        for option in ({"id": "baseline", "parameters": recipe}, *options):
            if (not isinstance(option, Mapping) or not _text(option.get("id"))
                    or not isinstance(option.get("parameters"), Mapping)):
                continue
            requires = _requirements(option.get("requires"))
            if any(name not in features for name in requires):
                continue
            parameters = option["parameters"]
            backends = [*requires, *(parameters.get(key) for key in
                        ("backend", "backend_id", "device", "accelerator", "runtime"))]
            if any(type(value) is str and "vulkan" in value.casefold() for value in backends):
                continue
            if option["id"] != "baseline":
                eligible_options.append(option)
            identity, kind, source = _scheduled_experiment_identity(
                candidate, option, role=role, benchmark_suite=benchmark_suite,
            )
            if identity == measurement.get("experiment_id") and kind == "recipe_experiment_store_v1" and source:
                return {"status": "canonical_experiment", "experiment_id": identity,
                        "option_id": option["id"], "recipe": {**recipe, **parameters},
                        "spec": source["spec"], "activation_authorized": False}
        # A measured combination must bind to the same canonical identity as
        # the tuner. Search only disjoint, eligible catalog options.
        measured_id = measurement.get("experiment_id")
        if (type(measured_id) is not str or len(measured_id) != 64
                or any(char not in "0123456789abcdef" for char in measured_id)
                or not all(isinstance(candidate.get(key), Mapping)
                           for key in ("model_identity", "runtime_identity", "capability_predicates"))):
            break
        queue = [({}, [], 0)]
        seen_configs = set()
        checks = 0
        for changes, option_ids, start in queue:
            for index in range(start, min(len(eligible_options), 64)):
                option = eligible_options[index]
                parameters = option["parameters"]
                if set(changes) & set(parameters):
                    continue
                combined = {**changes, **parameters}
                batch = combined.get("batch_size", recipe.get("batch_size"))
                micro = combined.get("ubatch_size", recipe.get("ubatch_size"))
                if type(batch) is int and type(micro) is int and not 0 < micro <= batch:
                    continue
                identity, kind, source = _scheduled_experiment_identity(
                    candidate, {"id": "combined", "parameters": combined}, role=role, benchmark_suite=benchmark_suite,
                )
                if identity in seen_configs or kind != "recipe_experiment_store_v1" or not source:
                    continue
                seen_configs.add(identity)
                checks += 1
                ids = [*option_ids, option["id"]]
                if identity == measurement.get("experiment_id"):
                    return {"status": "canonical_experiment", "experiment_id": identity,
                            "option_id": "combined", "option_ids": ids, "recipe": {**recipe, **combined},
                            "spec": source["spec"], "activation_authorized": False}
                if checks >= 256:
                    return {"status": "unbound_measurement"}
                queue.append((combined, ids, index + 1))
        break
    return {"status": "unbound_measurement", "activation_authorized": False}


def _provenance(candidate: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in (
        "provenance", "model_provenance", "backend_provenance", "runtime_provenance", "manifest_provenance",
    ):
        value = candidate.get(field)
        if isinstance(value, Mapping):
            result[field] = dict(value)
    for field in (
        "model_version", "model_revision", "model_sha256", "artifact_set_sha256", "backend_version", "backend_build",
        "backend_sha256", "runtime_version", "runtime_build", "runtime_sha256", "manifest_version", "manifest_sha256",
    ):
        if field in candidate:
            result[field] = candidate[field]
    return result


def _resource_gaps(required: Any, available: Any) -> list[dict[str, Any]]:
    if not isinstance(required, Mapping):
        return []
    actual = available if isinstance(available, Mapping) else {}
    gaps = []
    for key, minimum in sorted(required.items()):
        if not _text(key) or type(minimum) not in (int, float) or not math.isfinite(minimum) or minimum < 0:
            continue
        value = actual.get(key)
        known = type(value) in (int, float) and math.isfinite(value) and value >= 0
        if not known or value < minimum:
            gaps.append({"resource": key, "required": minimum, "available": value if known else None,
                         "shortfall": minimum - value if known else None,
                         "status": "below_minimum" if known else "unknown"})
    return gaps


def _resource_failures(required: Any, available: Any) -> list[str]:
    if not isinstance(required, Mapping):
        return []
    actual = available if isinstance(available, Mapping) else {}
    failures: list[str] = []
    for key, minimum in sorted(required.items()):
        if not _text(key) or type(minimum) not in (int, float) or not math.isfinite(minimum) or minimum < 0:
            continue
        value = actual.get(key)
        if type(value) not in (int, float) or not math.isfinite(value):
            failures.append(f"resource_unreported:{key}")
        elif value < minimum:
            failures.append(f"resource_below_minimum:{key}")
    return failures


def _qualified_portable_failures(candidate: Mapping[str, Any], hardware: Mapping[str, Any]) -> list[str]:
    requirements = candidate.get("qualified_portable_requirements")
    if requirements is None:
        return []
    actual = hardware.get("static_capabilities")
    if not isinstance(requirements, Mapping) or not isinstance(actual, Mapping):
        return ["qualified_capabilities_unreported"]
    os_name, arch = actual.get("os"), actual.get("architecture")
    flags = actual.get("cpu_isa_flags")
    cores, ram = actual.get("logical_cpu_threads"), actual.get("installed_physical_ram_bytes")
    required_flags = requirements.get("isa_features")
    min_cores, min_ram = requirements.get("minimum_logical_cores"), requirements.get("minimum_physical_ram_bytes")
    if (type(os_name) is not str or type(arch) is not str or type(flags) is not list
            or any(type(flag) is not str for flag in flags) or type(required_flags) is not list
            or not required_flags or any(type(flag) is not str for flag in required_flags)
            or type(cores) is not int or type(ram) is not int
            or type(min_cores) is not int or min_cores <= 0 or type(min_ram) is not int or min_ram <= 0):
        return ["qualified_capabilities_unreported"]
    normalized_arch = {"x86_64": "amd64", "x64": "amd64"}.get(arch.casefold(), arch.casefold())
    if (os_name.casefold() != requirements.get("os") or normalized_arch != requirements.get("architecture")
            or cores < min_cores or ram < min_ram):
        return ["qualified_capabilities_mismatch"]
    provenance = hardware.get("sample_provenance")
    isa_provenance = provenance.get("cpu_isa") if isinstance(provenance, Mapping) else None
    if isinstance(isa_provenance, Mapping) and isa_provenance.get("available") is False:
        return ["qualified_capabilities_unreported"]
    if not set(required_flags).issubset({flag.casefold() for flag in flags}):
        return ["qualified_capabilities_mismatch"]
    if "cuda_device" in requirements:
        from .recipe_qualification_gate import cuda_portable_facts, valid_portable_requirements
        if not valid_portable_requirements(requirements):
            return ["qualified_capabilities_unreported"]
        observed = cuda_portable_facts(hardware)
        if observed is None:
            return ["qualified_capabilities_unreported"]
        required = requirements["cuda_device"]
        if (observed["compute_capability"] != required["compute_capability"]
                or observed["minimum_dedicated_vram_mib"] < required["minimum_dedicated_vram_mib"]):
            return ["qualified_capabilities_mismatch"]
    return []


def _distribution_platform_failures(candidate: Mapping[str, Any], hardware: Mapping[str, Any]) -> list[str]:
    manifest = candidate.get("runtime_distribution_manifest")
    if not isinstance(manifest, Mapping) or "platform" not in manifest:
        return []
    target = manifest["platform"]
    platforms = {"windows-amd64": ("windows", {"amd64", "x86_64", "x64"}),
                 "windows-arm64": ("windows", {"arm64", "aarch64"}),
                 "linux-amd64": ("linux", {"amd64", "x86_64", "x64"}),
                 "linux-arm64": ("linux", {"arm64", "aarch64"}),
                 "macos-arm64": ("darwin", {"arm64", "aarch64"}),
                 "macos-x64": ("darwin", {"amd64", "x86_64", "x64"})}
    if not isinstance(target, str) or target not in platforms:
        return ["runtime_distribution_platform_unsupported"]
    actual = hardware.get("static_capabilities")
    if not isinstance(actual, Mapping):
        actual = hardware.get("static_inventory")
    if not isinstance(actual, Mapping):
        return ["runtime_distribution_platform_unreported"]
    os_name, arch = actual.get("os"), actual.get("architecture", actual.get("arch"))
    if not isinstance(os_name, str) or not isinstance(arch, str):
        return ["runtime_distribution_platform_unreported"]
    expected_os, architectures = platforms[target]
    if os_name.casefold() != expected_os or arch.casefold() not in architectures:
        return ["runtime_distribution_platform_mismatch"]
    portable_target = manifest.get("portable_target")
    if portable_target is not None:
        compatibility_hardware = dict(hardware)
        compatibility_hardware.setdefault("platform", os_name)
        compatibility_hardware.setdefault("arch", arch)
        observed = match_portable_capability(portable_target, compatibility_hardware)
        if observed["status"] == "incompatible":
            return [f"runtime_distribution_capability_mismatch:{observed['reason']}"]
        if observed["status"] != "compatible":
            return [f"runtime_distribution_capability_unreported:{observed['reason']}"]
    return []


def _recipe_hardware_contract(candidate: Mapping[str, Any]) -> tuple[set[str], list[str]]:
    """Extract exact hardware requirements encoded by backend and recipe fields."""
    backend = candidate.get("backend_id")
    parts = backend.split(":") if isinstance(backend, str) else []
    accelerator = (parts[2].casefold() if len(parts) == 3
                   and parts[0].casefold().startswith("llama_cpp") and parts[2] else None)
    required = {accelerator} if accelerator is not None and accelerator != "cpu" else set()
    recipe = candidate.get("recipe")
    gpu_layers = recipe.get("gpu_layers") if isinstance(recipe, Mapping) else None
    failures: list[str] = []
    if gpu_layers is not None:
        if type(gpu_layers) is not int or not 0 <= gpu_layers <= 999:
            failures.append("malformed_recipe_hardware_field:gpu_layers")
        elif gpu_layers > 0 and accelerator == "cpu":
            failures.append("recipe_hardware_mismatch:gpu_layers_cpu_backend")
        elif gpu_layers > 0 and accelerator is None:
            failures.append("recipe_hardware_capability_unreported")
    return required, failures


def _candidate_failures(
    candidate: Mapping[str, Any], role: str, features: set[str], resources: Any,
    capability_report: Any, hardware: Mapping[str, Any],
) -> list[str]:
    inferred_requirements, recipe_failures = _recipe_hardware_contract(candidate)
    failures = (_distribution_platform_failures(candidate, hardware)
                + _qualified_portable_failures(candidate, hardware) + recipe_failures)
    recipe = candidate.get("recipe")
    runtime = candidate.get("runtime_identity")
    backend_markers = [candidate.get("backend_id")]
    if isinstance(runtime, Mapping):
        backend_markers.append(runtime.get("id"))
    if isinstance(recipe, Mapping):
        backend_markers.extend(recipe.get(key) for key in ("backend", "device", "accelerator"))
    backend_markers.extend(_requirements(candidate.get("requires")))
    if any(type(marker) is str and "vulkan" in marker.casefold() for marker in backend_markers):
        failures.append("backend_not_supported:vulkan")
    if candidate.get("qualification_status") not in _QUALIFIED:
        failures.append("candidate_not_qualified")
    roles = candidate.get("roles", ())
    if isinstance(roles, str):
        roles = (roles,)
    if not isinstance(roles, (list, tuple, set, frozenset)) or role not in roles:
        failures.append("role_not_supported")
    reported = capability_report if isinstance(capability_report, Mapping) else {}
    for name in sorted(set(_requirements(candidate.get("requires"))) | inferred_requirements):
        if name in features:
            continue
        failures.append(
            f"unsupported_capability:{name}"
            if name in reported and reported[name] is False
            else f"missing_capability:{name}"
        )
    for name in _requirements(candidate.get("forbids")):
        if name in features:
            failures.append(f"forbidden_capability:{name}")
        elif reported.get(name) is not False:
            # Positive-only inventory does not establish that a hard
            # exclusion is absent. Only an explicit false resolves it.
            failures.append(f"unreported_forbidden_capability:{name}")
    failures.extend(_resource_failures(candidate.get("min_resources"), resources))
    return sorted(set(failures))


def _valid_measurement(item: Mapping[str, Any]) -> bool:
    if (item.get("completed") is not True or item.get("truncated") is not False
            or item.get("fallback_used") is not False or item.get("synthetic") is not False
            or item.get("native_execution") is not True
            or item.get("physical_device_placement") is not True
            or item.get("cleanup_confirmed") is not True):
        return False
    if (not _text(item.get("measurement_id")) or not _text(item.get("experiment_id"))
            or not _text(item.get("comparison_key")) or not _text(item.get("candidate_id"))):
        return False
    receipt = item.get("receipt_sha256")
    if type(receipt) is not str or len(receipt) != 64 or any(ch not in "0123456789abcdef" for ch in receipt):
        return False
    for key in _METRICS:
        value = item.get(key)
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            return False
    quality = item.get("quality_score")
    duration = item.get("duration_ms")
    return (type(quality) in (int, float) and math.isfinite(quality) and 0 <= quality <= 1
            and type(duration) in (int, float) and math.isfinite(duration) and duration > 0)


def _dominates(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return dominates(left, right)


def _aggregate_measurements(measurements: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Use worst observed metrics per comparable experiment for limits and ranking."""
    groups: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for item in measurements:
        groups[(item["comparison_key"], item["candidate_id"], item["experiment_id"])].append(item)
    result = []
    for _, rows in sorted(groups.items()):
        representative = min(rows, key=lambda row: row["measurement_id"])
        aggregate = dict(representative)
        for key in _METRICS:
            values = [row.get(key) for row in rows]
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
                aggregate[key] = None
            else:
                aggregate[key] = min(values) if METRIC_DIRECTIONS[key] > 0 else max(values)
        aggregate["stable_repeated_runs"] = all(row.get("stable_repeated_runs") is True for row in rows)
        aggregate["measurement_ids"] = sorted({row["measurement_id"] for row in rows})
        aggregate["aggregation"] = "worst_observed"
        result.append(aggregate)
    return result


def _pareto_frontiers(measurements: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for item in measurements:
        if _valid_measurement(item):
            groups[item["comparison_key"]].append(item)
    result: list[dict[str, Any]] = []
    for key, group in sorted(groups.items()):
        frontier = [item for item in group if not any(other is not item and _dominates(other, item) for other in group)]
        result.append({
            "comparison_key": key,
            "measurement_ids": sorted({identity for item in frontier
                                       for identity in item.get("measurement_ids", [item["measurement_id"]])}),
        })
    return result


def build_recipe_discovery_plan(
    *,
    hardware: Mapping[str, Any],
    candidates: Sequence[Mapping[str, Any]],
    role: str,
    measurements: Sequence[Mapping[str, Any]] = (),
    benchmark_suite: Mapping[str, Any] | None = None,
    benchmark_data: Mapping[str, Any] | None = None,
    portable_recipe_bundles: Sequence[dict] = (),
    trusted_public_keys: tuple[str, ...] = (),
    priority: Sequence[str] = ("quality", "speed", "energy"),
    trusted_measurements: bool = False,
    attempted_experiment_ids: Sequence[str] = (),
    schedule_candidate_id: str | None = None,
    include_discovery_next_steps: bool = False,
) -> dict[str, Any]:
    """Return a serializable qualification plan. Never executes or activates a recipe.

    Candidates describe approved model/runtime choices. Their optional
    ``experiment_options`` are bounded runtime-supported settings; options are
    proposals and never treated as measured results.
    """
    if not isinstance(hardware, Mapping) or not _text(role):
        raise ValueError("hardware and a non-empty role are required")
    if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes)):
        raise ValueError("candidates must be a sequence of mappings")
    if not isinstance(measurements, Sequence) or isinstance(measurements, (str, bytes)):
        raise ValueError("measurements must be a sequence of mappings")
    if any(not isinstance(item, Mapping) for item in candidates) or any(not isinstance(item, Mapping) for item in measurements):
        raise ValueError("candidates and measurements must contain mappings")
    if (not isinstance(portable_recipe_bundles, (list, tuple)) or len(portable_recipe_bundles) > 16):
        raise ValueError("recipe_portable_bundle_count_invalid")
    portable_candidates = []
    if portable_recipe_bundles:
        from .recipe_release_catalog import project_portable_recipe_bundle
        portable_candidates = [project_portable_recipe_bundle(bundle, trusted_keys=trusted_public_keys, role=role)
                               for bundle in portable_recipe_bundles]
        candidates = [*candidates, *portable_candidates]
    if benchmark_suite is not None and not isinstance(benchmark_suite, Mapping):
        raise ValueError("benchmark_suite must be a mapping")
    if type(trusted_measurements) is not bool:
        raise ValueError("trusted_measurements must be boolean")
    if type(include_discovery_next_steps) is not bool:
        raise ValueError("include_discovery_next_steps must be boolean")
    if (not isinstance(attempted_experiment_ids, Sequence)
            or isinstance(attempted_experiment_ids, (str, bytes))
            or any(not _text(item) for item in attempted_experiment_ids)):
        raise ValueError("attempted_experiment_ids must be a sequence of non-empty strings")
    benchmark_profiles = None
    if benchmark_data is not None:
        if benchmark_suite is not None:
            raise ValueError("recipe_benchmark_data_and_suite_are_exclusive")
        benchmark_suite, benchmark_profiles = prepare_benchmark_suite(role, benchmark_data)
    max_experiments = benchmark_suite.get("max_experiments", 10) if isinstance(benchmark_suite, Mapping) else 10
    if type(max_experiments) is not int or not 1 <= max_experiments <= 100:
        raise ValueError("benchmark_suite.max_experiments must be an integer from 1 through 100")
    if (
        not isinstance(priority, (list, tuple))
        or any(not _text(key) or key not in PRIORITY_METRICS for key in priority)
        or len(set(priority)) != len(priority)
    ):
        raise ValueError("priority must contain unique quality, speed, ram, vram, or energy values")

    features = _features(hardware.get("capabilities"))
    resources = hardware.get("available_resources", {})
    compatible: list[tuple[Mapping[str, Any], list[str]]] = []
    qualification_candidates: list[tuple[Mapping[str, Any], list[str]]] = []
    rejected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    resource_gaps_by_id: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        candidate_id = candidate.get("id")
        malformed = _malformed_candidate_reasons(candidate)
        if malformed:
            rejected.append({"candidate_id": candidate_id if _text(candidate_id) else None, "reasons": malformed})
            continue
        if candidate_id in seen_ids:
            raise ValueError(f"duplicate candidate id: {candidate_id}")
        seen_ids.add(candidate_id)
        failures = _candidate_failures(candidate, role, features, resources, hardware.get("capabilities"), hardware)
        if benchmark_profiles is not None and candidate.get("source_profile_id") not in benchmark_profiles:
            failures.append("benchmark_profile_unsupported")
        if failures:
            resource_gaps_by_id[candidate_id] = _resource_gaps(candidate.get("min_resources"), resources)
            rejected.append({"candidate_id": candidate_id, "reasons": failures})
            # A candidate that meets every reported hard hardware and role
            # requirement still needs a baseline measurement. Keep it out of
            # selection/fallback, but let discovery plan explicitly gated
            # qualification work for it.
            if failures == ["candidate_not_qualified"] and candidate.get("qualification_status") == "candidate":
                preferred = [name for name in _requirements(candidate.get("preferred_capabilities")) if name in features]
                qualification_candidates.append((candidate, preferred))
            continue
        preferred = [name for name in _requirements(candidate.get("preferred_capabilities")) if name in features]
        compatible.append((candidate, preferred))

    valid_measurements = [item for item in measurements if trusted_measurements and _valid_measurement(item)]
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for item in valid_measurements:
        groups[item["comparison_key"]].append(item)
    requested_group = benchmark_suite.get("comparison_key") if isinstance(benchmark_suite, Mapping) else None
    if requested_group is not None:
        ranking_group = requested_group if _text(requested_group) and requested_group in groups else None
        comparison_state = "requested_group" if ranking_group is not None else "requested_group_unavailable"
    elif len(groups) == 1:
        ranking_group = next(iter(groups))
        comparison_state = "single_comparable_group"
    else:
        ranking_group = None
        comparison_state = "incomparable_groups" if groups else "no_verified_measurements"
    measured = _aggregate_measurements(groups.get(ranking_group, [])) if ranking_group is not None else []
    priority_keys = tuple(priority) or ("quality", "speed", "energy")
    quality_floor = benchmark_suite.get("quality_floor") if isinstance(benchmark_suite, Mapping) else None
    valid_floor = type(quality_floor) in (int, float) and math.isfinite(quality_floor) and 0 <= quality_floor <= 1

    def measurement_rank(item: Mapping[str, Any]) -> tuple:
        below_floor = valid_floor and item["quality_score"] < quality_floor
        return (below_floor, *(priority_metric_value(item, key) for key in priority_keys),
                -item["quality_score"], item["duration_ms"], item["measurement_id"])

    metric_by_candidate: dict[str, Mapping[str, Any]] = {}
    for item in measured:
        current = metric_by_candidate.get(item["candidate_id"])
        if current is None or measurement_rank(item) < measurement_rank(current):
            metric_by_candidate[item["candidate_id"]] = item

    # A measured quality failure cannot be rescued by speed or preferences.
    if type(quality_floor) in (int, float) and math.isfinite(quality_floor) and 0 <= quality_floor <= 1:
        eligible_candidates = []
        for candidate, preferred in compatible:
            metric = metric_by_candidate.get(candidate["id"])
            if metric is not None and metric["quality_score"] < quality_floor:
                rejected.append({"candidate_id": candidate["id"], "reasons": ["measured_quality_below_floor"]})
            else:
                eligible_candidates.append((candidate, preferred))
        compatible = eligible_candidates

    def rank(entry: tuple[Mapping[str, Any], list[str]]) -> tuple[Any, ...]:
        candidate = entry[0]
        metric = metric_by_candidate.get(candidate["id"], {})
        values = [priority_metric_value(metric, key) for key in priority_keys]
        return (*values, -len(entry[1]), candidate["id"])

    compatible.sort(key=rank)
    chosen = compatible[0][0] if compatible else None
    floor = benchmark_suite.get("quality_floor") if isinstance(benchmark_suite, Mapping) else None
    floor_valid = type(floor) in (int, float) and math.isfinite(floor) and 0 <= floor <= 1
    limits = {"max_task_duration_ms": "duration_ms", "max_peak_memory_mib": "peak_memory_mib",
              "max_peak_vram_mib": "peak_vram_mib", "max_energy_j": "energy_j",
              "max_ttft_ms": "ttft_ms", "max_cold_start_ms": "cold_start_ms",
              "max_warm_start_ms": "warm_start_ms"}
    allowed_ids = {entry[0]["id"] for entry in compatible}
    eligible = []
    for item in measured:
        if (not floor_valid or item.get("stable_repeated_runs") is not True
                or item["candidate_id"] not in allowed_ids or item["quality_score"] < floor):
            continue
        if any(key in benchmark_suite and (
            type(benchmark_suite[key]) not in (int, float) or not math.isfinite(benchmark_suite[key])
            or benchmark_suite[key] <= 0 or item.get(metric) is None or item[metric] > benchmark_suite[key]
        ) for key, metric in limits.items()):
            continue
        if "min_throughput_per_second" in benchmark_suite:
            minimum = benchmark_suite["min_throughput_per_second"]
            throughput = item.get("throughput_per_second")
            if (type(minimum) not in (int, float) or not math.isfinite(minimum) or minimum <= 0
                    or type(throughput) not in (int, float) or throughput < minimum):
                continue
        eligible.append(item)
    frontier = [item for item in eligible if not any(
        other is not item and _dominates(other, item) for other in eligible
    )]
    def recommendation_rank(item: Mapping[str, Any]) -> tuple[Any, ...]:
        return (*(priority_metric_value(item, key) for key in priority_keys),
                item["candidate_id"], item["measurement_id"])
    primary_metric = PRIORITY_METRICS[priority_keys[0]]
    rankable = [item for item in frontier if metric_number(item.get(primary_metric))]
    recommended_metric = min(rankable, key=recommendation_rank) if rankable else None
    recommendation = {
        "state": "qualified_advisory" if recommended_metric else
                 "quality_floor_required" if not floor_valid else
                 "priority_evidence_required" if frontier and not rankable else "no_eligible_measurement",
        "measurement": {key: recommended_metric.get(key) for key in (
            "candidate_id", "experiment_id", "measurement_id", "measurement_ids", "aggregation", *_METRICS
        )} if recommended_metric else None,
        "activation_authorized": False,
        "recipe_binding": _bind_recommended_recipe(
            recommended_metric, compatible, role=role, benchmark_suite=benchmark_suite, features=features,
        ),
    }
    def qualification_rank(item: tuple[Mapping[str, Any], list[str]]) -> tuple[int, int, int, str]:
        candidate, preferred = item
        priority = candidate.get("qualification_baseline_priority")
        explicit = type(priority) is int and priority >= 0
        return (0 if explicit else 1, priority if explicit else 0, -len(preferred), candidate["id"])

    qualification_candidates.sort(key=qualification_rank)
    experiment_candidates = [*compatible, *qualification_candidates]
    candidate_rank = {candidate["id"]: index for index, (candidate, _) in enumerate(experiment_candidates)}
    completed_experiment_ids = set(attempted_experiment_ids)
    completed_experiment_ids.update(item["experiment_id"] for item in valid_measurements)
    qualified_experiment_ids = {item["experiment_id"] for item in valid_measurements}
    experiments: list[dict[str, Any]] = []
    for candidate, _ in experiment_candidates:
        options = candidate.get("experiment_options", ())
        if not isinstance(options, Sequence) or isinstance(options, (str, bytes)):
            continue
        for option in options:
            if not isinstance(option, Mapping) or not _text(option.get("id")) or not isinstance(option.get("parameters"), Mapping):
                continue
            option_requires = _requirements(option.get("requires"))
            parameters = option["parameters"]
            if option_compatibility_reason(candidate, parameters, role):
                continue
            option_backends = [*option_requires, *(parameters.get(key) for key in
                                ("backend", "backend_id", "device", "accelerator", "runtime"))]
            if any(type(value) is str and "vulkan" in value.casefold() for value in option_backends):
                continue
            if any(name not in features for name in option_requires):
                continue
            experiment_id, identity_type, scheduler_input = _scheduled_experiment_identity(
                candidate, option, role=role, benchmark_suite=benchmark_suite,
            )
            if experiment_id in completed_experiment_ids:
                continue
            declared = candidate.get("runtime_supported_parameters")
            declared_keys = (set(declared) if isinstance(declared, (list, tuple))
                             and all(type(key) is str for key in declared) else set())
            missing_runtime_parameters = sorted(set(parameters) - declared_keys)
            risks = option.get("risks", ())
            experiments.append({
                "id": experiment_id,
                "option_id": option["id"],
                "candidate_id": candidate["id"],
                "model_id": candidate["model_id"],
                "backend_id": candidate["backend_id"],
                "parameters": dict(option["parameters"]),
                "expected_benefit": option.get("expected_benefit"),
                "expected_gain": option.get("expected_gain", 0),
                "risks": [risk for risk in risks if _text(risk)] if isinstance(risks, (list, tuple)) else [],
                "requires_approval": option.get("requires_approval") is True,
                "execution_authorized": False,
                "supported_by_manifest": "unverified",
                "runtime_knob_evidence": {
                    "proposed": sorted(option["parameters"]),
                    "manifest_declared_supported": sorted(
                        set(_requirements(candidate.get("runtime_supported_parameters")))
                        & set(option["parameters"])
                    ),
                    "unknown": sorted(
                        set(option["parameters"])
                        - set(_requirements(candidate.get("runtime_supported_parameters")))
                    ),
                    "verification": "no-runtime-probe-or-trusted-manifest-proof",
                },
                "resource_estimates": {
                    "minimum_requirements": dict(candidate.get("min_resources", {}))
                    if isinstance(candidate.get("min_resources", {}), Mapping) else {},
                    "estimated": dict(option.get("estimated_resources", {}))
                    if isinstance(option.get("estimated_resources", {}), Mapping) else None,
                    "status": "candidate-declared-unverified"
                    if isinstance(option.get("estimated_resources"), Mapping) else "unknown",
                },
                "candidate_rank": candidate_rank[candidate["id"]],
                "candidate_qualification_status": candidate.get("qualification_status"),
                "experiment_identity_type": identity_type,
                "scheduler_input": None if missing_runtime_parameters else scheduler_input,
                "missing_runtime_parameters": missing_runtime_parameters,
            })
    experiments.sort(key=lambda item: (item["candidate_rank"], -item["expected_gain"], item["option_id"], item["id"]))

    baseline_id = None
    schedule: list[dict[str, Any]] = []
    candidate_schedules: list[dict[str, Any]] = []
    schedules_by_id: dict[str, list[dict[str, Any]]] = {}
    # Reserve one baseline per candidate before spending the shared budget
    # on optimizations. Each schedule can be executed independently.
    schedule_candidates = list(experiment_candidates)
    if schedule_candidate_id is not None:
        selected = [entry for entry in schedule_candidates if entry[0]["id"] == schedule_candidate_id]
        if len(selected) != 1:
            raise ValueError("recipe_discovery_candidate_schedule_missing")
        schedule_candidates = selected + [entry for entry in schedule_candidates if entry[0]["id"] != schedule_candidate_id]
    baseline_slots = 0
    for schedule_candidate, _ in schedule_candidates:
        recipe = schedule_candidate.get("recipe", {})
        baseline_option = {"id": "baseline", "parameters": dict(recipe), "requires": []}
        current_id, identity_type, scheduler_input = _scheduled_experiment_identity(
            schedule_candidate, baseline_option, role=role, benchmark_suite=benchmark_suite,
        )
        if current_id not in completed_experiment_ids:
            if baseline_slots >= max_experiments:
                continue
            baseline_slots += 1
        if baseline_id is None:
            baseline_id = current_id
        rows = [{
            "experiment_id": current_id,
            "candidate_id": schedule_candidate["id"],
            "candidate_qualification_status": schedule_candidate.get("qualification_status"),
            "experiment_identity_type": identity_type,
            "scheduler_input": scheduler_input,
            "kind": "baseline",
            "parameters": dict(recipe),
            "mandatory": True,
            "status": ("already_measured" if current_id in qualified_experiment_ids else
                       "attempted_unqualified" if current_id in completed_experiment_ids else
                       "qualification_baseline_needed" if schedule_candidate.get("qualification_status") == "candidate" else "planned"),
            "execution_authorized": False,
        }]
        schedules_by_id[schedule_candidate["id"]] = rows
        candidate_schedules.append({"candidate_id": schedule_candidate["id"], "schedule": rows})
    remaining = max_experiments - baseline_slots
    for item in experiments:
        if remaining <= 0:
            break
        rows = schedules_by_id.get(item["candidate_id"])
        if rows is None:
            continue
        baseline_experiment = rows[0]["experiment_id"]
        # Use the same comparable, worst-repeat evidence as recommendation.
        # A single good run must not hide an unstable or failing baseline.
        baseline_ready = valid_floor and any(
            measurement["experiment_id"] == baseline_experiment
            and measurement["candidate_id"] == item["candidate_id"]
            and measurement.get("stable_repeated_runs") is True
            and measurement["quality_score"] >= quality_floor
            for measurement in measured
        )
        rows.append({
            "experiment_id": item["id"],
            "candidate_id": item["candidate_id"],
            "kind": "optimization",
            "depends_on_experiment_id": baseline_experiment,
            "status": ("baseline_required" if not baseline_ready else
                       "runtime_support_required" if item["missing_runtime_parameters"] else "planned"),
            "parameters": item["parameters"],
            "candidate_qualification_status": item["candidate_qualification_status"],
            "experiment_identity_type": item["experiment_identity_type"],
            "missing_runtime_parameters": item["missing_runtime_parameters"],
            "scheduler_input": item["scheduler_input"] if baseline_ready else None,
            "requires_approval": item["requires_approval"],
            "expected_gain": item["expected_gain"],
            "execution_authorized": False,
        })
        remaining -= 1
    if candidate_schedules:
        schedule = candidate_schedules[0]["schedule"]

    workload_suite = benchmark_suite if isinstance(benchmark_suite, Mapping) else {}
    workload_identity_fields_missing = _missing_workload_identity(workload_suite)

    result = {
        "schema": "hub-recipe-discovery-plan/1",
        "role": role,
        "hardware": {
            "static_capabilities": sorted(features),
            "capability_status": {
                name: ("supported" if value is True else "unsupported" if value is False else "unknown")
                for name, value in sorted(hardware.get("capabilities", {}).items())
                if _text(name)
            } if isinstance(hardware.get("capabilities"), Mapping) else {},
            "unreported_required_capabilities": sorted({
                name for candidate in candidates
                for name in _requirements(candidate.get("requires"))
                if name not in features
                and (not isinstance(hardware.get("capabilities"), Mapping)
                     or hardware["capabilities"].get(name) is not False)
            }),
            "unreported_forbidden_capabilities": sorted({
                name for candidate in candidates
                for name in _requirements(candidate.get("forbids"))
                if name not in features
                and (not isinstance(hardware.get("capabilities"), Mapping)
                     or hardware["capabilities"].get(name) is not False)
            }),
            "available_resources": dict(resources) if isinstance(resources, Mapping) else {},
            "static_capability_evidence": dict(hardware.get("static_capabilities", {}))
            if isinstance(hardware.get("static_capabilities"), Mapping) else {},
            "static_inventory": dict(hardware.get("static_inventory", {}))
            if isinstance(hardware.get("static_inventory"), Mapping) else {},
            "sample_provenance": dict(hardware.get("sample_provenance", {}))
            if isinstance(hardware.get("sample_provenance"), Mapping) else {},
            "runtime_evidence": {
                "status": "not_probed",
                "runtime_fingerprint": None,
                "qualification_claims_accepted": False,
            },
            "hardware_identity_used": False,
        },
        "compatible_candidates": [
            {"candidate_id": candidate["id"], "model_id": candidate.get("model_id"), "backend_id": candidate.get("backend_id"), "preferred_matches": preferred}
            for candidate, preferred in compatible
        ],
        "rejected_candidates": sorted(rejected, key=lambda item: str(item["candidate_id"])),
        "nearest_candidates": [
            {**item, "resource_gaps": resource_gaps_by_id.get(item["candidate_id"], [])}
            for item in sorted(
                rejected,
                key=lambda item: (
                    len(item["reasons"]) + 10 * ("candidate_not_qualified" in item["reasons"]),
                    str(item["candidate_id"]),
                ),
            )[:5]
        ],
        "baseline": None if chosen is None else {
            "candidate_id": chosen["id"],
            "model_id": chosen["model_id"],
            "backend_id": chosen["backend_id"],
            "provenance": _provenance(chosen),
            "recipe": dict(chosen.get("recipe", {})) if isinstance(chosen.get("recipe", {}), Mapping) else {},
            "status": "supplied_qualification_claim_unverified",
            "safe_fallback_eligible": False,
            "activation_authorized": False,
        },
        "experiments": experiments,
        "benchmark": {
            "suite": dict(benchmark_suite) if isinstance(benchmark_suite, Mapping) else None,
            "workload_identity_status": "complete" if not workload_identity_fields_missing else "incomplete",
            "workload_identity_fields_missing": workload_identity_fields_missing,
            "ranking_comparison_key": ranking_group,
            "comparison_state": comparison_state,
            "available_comparison_keys": sorted(groups),
            "baseline_required": chosen is None or not any(
                item["experiment_id"] == baseline_id and item["candidate_id"] == chosen["id"]
                and item.get("stable_repeated_runs") is True and valid_floor
                and item["quality_score"] >= quality_floor for item in measured
            ),
            "schedule": schedule,
            "candidate_schedules": candidate_schedules,
            "max_experiments": max_experiments,
            "comparison_rule": "Compare only equal comparison_key groups with completed, non-truncated, non-fallback measurements.",
            "required_metrics": ["quality_score", "duration_ms"],
            "optional_metrics": list(OPTIONAL_METRICS),
            "measurement_method": {
                "compare_equal_suite_inputs_seed_and_context": True,
                "include_full_task_completion_time": True,
                "reject_truncated_and_fallback_runs": True,
                "measure_cold_and_warm_startup_when_applicable": True,
                "quality_floor": benchmark_suite.get("quality_floor")
                if isinstance(benchmark_suite, Mapping) else None,
                "thresholds_missing": [
                    key for key in ("quality_floor", "max_task_duration_ms", "max_peak_memory_mib", "max_energy_j")
                    if not isinstance(benchmark_suite, Mapping) or key not in benchmark_suite
                ],
            },
            "pareto_frontiers": _pareto_frontiers(_aggregate_measurements(valid_measurements)),
            "recommendation": recommendation,
            "measurement_evidence": {
                "state": ("verified_measurements" if valid_measurements else
                         "trusted_input_without_qualifying_receipts") if trusted_measurements else
                         "unverified_input_ignored" if measurements else "none",
                "submitted": len(measurements),
                "qualified": len(valid_measurements),
                "qualification_claims_accepted": False,
            },
            "acceptance": ["quality_floor_met", "completed_without_truncation", "no_hidden_fallback", "stable_repeated_runs"],
        },
        "evidence_gaps": [
            *(["benchmark_workload_identity_missing"] if workload_identity_fields_missing else []),
            "manifest_provenance_unverified", "qualification_receipt_unverified",
            "hardware_runtime_compatibility", "baseline_measurement", "physical_device_placement",
            "approval_for_proposed_experiments", *RECIPE_EXECUTION_BLOCKERS,
        ],
        "execution": {
            "performed": False,
            "status": "plan_only",
            "execution_supported": False,
            "blockers": list(RECIPE_EXECUTION_BLOCKERS),
            "install_performed": False,
            "activation_performed": False,
            "reason": "Discovery planning is advisory; runtime, download, and activation require separate authorization.",
        },
    }
    result["fallback_guidance"] = (
        _unmatched_guidance(hardware, candidates, rejected, result["benchmark"], role) if chosen is None else None
    )
    if portable_candidates:
        versions = {item["id"]: item["qualification_evidence"] for item in portable_candidates}
        result["portable_recipe_evidence"] = [
            {"candidate_id": item["id"], "version": item["qualification_evidence"],
             "signature_verified": True, "activation_authorized": False}
            for item in portable_candidates
        ]
        if chosen is not None and chosen["id"] in versions:
            result["baseline"].update(status="signed_portable_compatible_runtime_unverified",
                                      qualified_version=versions[chosen["id"]])
    role_candidate = None
    if chosen is None:
        from .model_tiers import selected_role_candidate_reference

        role_candidate = selected_role_candidate_reference(role)
        if role_candidate is not None:
            result["selected_role_candidate_reference"] = role_candidate
    if chosen is None and include_discovery_next_steps:
        from .recipe_discovery_alternatives import plan_discovery_alternatives

        discovery_candidates = [dict(candidate) for candidate in candidates if _text(candidate.get("id"))]
        discovery_plan = dict(result)
        if role_candidate is not None:
            role_candidate_id = f"selected-role:{role_candidate['tier_id']}"
            exact_identity_present = any(
                candidate.get("model_id") == role_candidate.get("model_id")
                and candidate.get("artifact_sha256") == role_candidate.get("artifact_sha256")
                and candidate.get("revision", candidate.get("model_revision")) == role_candidate.get("revision")
                and type(candidate.get("backend_id")) is str
                and candidate["backend_id"].split(":", 1)[0].casefold() == role_candidate["provider"].casefold()
                for candidate in discovery_candidates
            )
            if not exact_identity_present:
                discovery_candidates.append({
                    "id": role_candidate_id,
                    "role": role_candidate["role"],
                    "model_id": role_candidate["model_id"],
                    "revision": role_candidate["revision"],
                    "artifact_kind": role_candidate["artifact_kind"],
                    "artifact_sha256": role_candidate["artifact_sha256"],
                    "backend_id": f"{role_candidate['provider']}:unverified",
                    "qualification_status": "candidate",
                    "runtime_identity": None,
                    "recipe": {},
                })
                rejected = discovery_plan.get("rejected_candidates", [])
                if isinstance(rejected, list):
                    discovery_plan["rejected_candidates"] = [
                        *rejected,
                        {"candidate_id": role_candidate_id, "reasons": ["candidate_not_qualified"]},
                    ]
        result["discovery_next_steps"] = plan_discovery_alternatives(discovery_plan, discovery_candidates)
    return result


def _unmatched_guidance(hardware, candidates, rejected, benchmark, role):
    """Explain unqualified candidates without turning declarations into runtime proof."""
    raw = hardware.get("capabilities")
    statuses = {
        name: "supported" if value is True else "unsupported" if value is False else "unknown"
        for name, value in raw.items() if _text(name)
    } if isinstance(raw, Mapping) else {name: "supported" for name in _features(raw)}
    resources = hardware.get("available_resources")
    resources = dict(resources) if isinstance(resources, Mapping) else {}
    reasons = {row["candidate_id"]: row["reasons"] for row in rejected if row["candidate_id"] is not None}
    rows = []
    for candidate in candidates:
        cid = candidate.get("id")
        if not _text(cid):
            continue
        inferred, _ = _recipe_hardware_contract(candidate)
        required = sorted(set(_requirements(candidate.get("requires"))) | inferred)
        forbidden = _requirements(candidate.get("forbids"))
        minimum = candidate.get("min_resources")
        resource_gaps = _resource_failures(minimum, resources) if _valid_resources(minimum) else []
        supported = candidate.get("runtime_supported_parameters")
        options = candidate.get("experiment_options", ())
        declared_options = []
        if isinstance(supported, (list, tuple)) and isinstance(options, (list, tuple)):
            for option in options:
                if not isinstance(option, Mapping) or not _text(option.get("id")):
                    continue
                params = option.get("parameters")
                if not isinstance(params, Mapping) or not params or not all(key in supported for key in params):
                    continue
                if option_compatibility_reason(candidate, params, role):
                    continue
                prerequisites = _requirements(option.get("requires"))
                backends = [*prerequisites, *(params.get(key) for key in
                            ("backend", "backend_id", "device", "accelerator", "runtime"))]
                if any(type(value) is str and "vulkan" in value.casefold() for value in backends):
                    continue
                declared_options.append({
                    "option_id": option["id"], "parameters": dict(params),
                    "prerequisites": {name: statuses.get(name, "unknown") for name in prerequisites},
                    "expected_benefit": option.get("expected_benefit"),
                    "risks": list(option["risks"]) if isinstance(option.get("risks"), (list, tuple)) else [],
                    "evidence": "candidate_declared_unverified", "requires_approval": True, "runnable": False,
                })
        rows.append({
            "candidate_id": cid, "model_id": candidate.get("model_id"),
            "backend_id": candidate.get("backend_id"), "rejection_reasons": reasons.get(cid, []),
            "qualification_evidence": (candidate.get("qualification_evidence")
                                        if _text(candidate.get("qualification_evidence")) else None),
            "recipe": dict(candidate["recipe"]) if isinstance(candidate.get("recipe"), Mapping) else {},
            "required_capabilities": {name: statuses.get(name, "unknown") for name in required},
            "forbidden_capabilities": {name: statuses.get(name, "unknown") for name in forbidden},
            "resource_gaps": resource_gaps,
            "portable_requirements": dict(candidate["qualified_portable_requirements"])
            if isinstance(candidate.get("qualified_portable_requirements"), Mapping) else None,
            "declared_runtime_parameters": sorted({value for value in supported if _text(value)})
            if isinstance(supported, (list, tuple)) else [],
            "runtime_parameter_evidence": ("candidate_declared_unverified"
                                            if isinstance(supported, (list, tuple)) else "not_declared"),
            "optimization_options": declared_options,
            "runtime_fingerprint": {"status": "not_observed", "sha256": None,
                                    "declared_identity": candidate.get("runtime_identity")},
            "confidence": "unknown", "runnable": False,
            "scheduled_experiments": [
                {"experiment_id": item.get("experiment_id"), "parameters": item.get("parameters"),
                 "execution_authorized": False}
                for group in benchmark.get("candidate_schedules", []) if isinstance(group, Mapping)
                for item in group.get("schedule", [])
                if isinstance(item, Mapping) and item.get("candidate_id") == cid
            ],
        })
    rows.sort(key=lambda row: (len(row["rejection_reasons"]), len(row["resource_gaps"]), row["candidate_id"]))
    qualified_ids = {candidate["id"] for candidate in candidates
                     if _text(candidate.get("id")) and candidate.get("qualification_status") in _QUALIFIED}
    nearest = [
        {"candidate_id": row["candidate_id"], "model_id": row["model_id"],
         "backend_id": row["backend_id"], "recipe": row["recipe"],
         "differences": row["rejection_reasons"], "resource_gaps": row["resource_gaps"],
         "runtime_fingerprint": row["runtime_fingerprint"],
         "qualification_evidence": row["qualification_evidence"], "compatible_on_this_host": False}
        for row in rows if row["candidate_id"] in qualified_ids
        and "role_not_supported" not in row["rejection_reasons"]
        and not any(reason.startswith("malformed_") for reason in row["rejection_reasons"])
    ]
    return {
        "status": "no_qualified_match", "hardware_snapshot": dict(hardware),
        "nearest_qualified_recipes": nearest,
        "capability_status": statuses, "available_resources": resources, "candidates": rows,
        "next_steps": [
            {"action": "verify_capability_and_runtime_evidence",
             "instruction": "Confirm ISA, device support and runtime fingerprint for the candidate."},
            {"action": "measure_available_resources",
             "instruction": "Measure available RAM and VRAM and verify GPU, iGPU or NPU placement as applicable."},
            {"action": "rebuild_recipe_discovery_plan"},
            {"action": "measure_repeated_baseline", "suite": benchmark.get("suite"),
             "metrics": benchmark.get("required_metrics", []),
             "optional_metrics": benchmark.get("optional_metrics", []),
             "measurement_method": benchmark.get("measurement_method", {}), "requires_approval": True},
            {"action": "benchmark_supported_optimization_options",
             "instruction": "Use only runtime-verified parameters after baseline; compare equal workloads and quality floors.",
             "requires_approval": True},
        ],
        "native_qualification_proven": False, "execution_authorized": False,
    }
