"""Deterministic quality gate for already trusted recipe benchmark receipts.

This module does not authenticate receipts or run experiments. Its caller
must provide measurements authenticated by a trusted in-process integration.
The publication helper accepts only that trusted evidence after quality gates pass.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import json
import math
from statistics import median, pstdev
from typing import Any


from .recipe_metrics import METRIC_DIRECTIONS, OPTIONAL_METRICS, aggregate_optional, metric_number

_SUPPORTED_METRICS = frozenset(METRIC_DIRECTIONS)
_REQUIRED_RECEIPT_FLAGS = {
    "completed": True,
    "truncated": False,
    "fallback_used": False,
    "synthetic": False,
    "native_execution": True,
    "physical_device_placement": True,
    "cleanup_confirmed": True,
}


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("recipe_qualification_value_not_json") from exc


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _measurements(value: Any, label: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or not value:
        raise ValueError(f"recipe_qualification_{label}_measurements_required")
    result: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    experiment_ids: set[str] = set()
    for row in value:
        if not isinstance(row, Mapping):
            raise ValueError(f"recipe_qualification_{label}_measurement_invalid")
        measurement_id, experiment_id = row.get("measurement_id"), row.get("experiment_id")
        if not isinstance(measurement_id, str) or not measurement_id or not isinstance(experiment_id, str) or not experiment_id:
            raise ValueError(f"recipe_qualification_{label}_measurement_identity_missing")
        if measurement_id in seen:
            raise ValueError(f"recipe_qualification_{label}_measurement_duplicate")
        seen.add(measurement_id)
        experiment_ids.add(experiment_id)
        if any(row.get(name) is not expected for name, expected in _REQUIRED_RECEIPT_FLAGS.items()):
            raise ValueError(f"recipe_qualification_{label}_receipt_incomplete")
        if (not _number(row.get("quality_score")) or not 0 <= row["quality_score"] <= 1
                or not _number(row.get("duration_ms")) or row["duration_ms"] <= 0):
            raise ValueError(f"recipe_qualification_{label}_required_metric_missing")
        result.append(row)
    if len(experiment_ids) != 1:
        raise ValueError(f"recipe_qualification_{label}_experiment_identity_mismatch")
    return result


def _identity(spec: Mapping[str, Any]) -> str:
    workload = spec.get("workload")
    method = spec.get("methodology")
    seed = spec.get("seed")
    if not isinstance(workload, Mapping) or not workload or not isinstance(method, Mapping) or not method:
        raise ValueError("recipe_qualification_workload_and_methodology_required")
    if type(seed) is not int:
        raise ValueError("recipe_qualification_seed_required")
    if not isinstance(workload.get("suite_id"), str) or not workload.get("suite_id"):
        raise ValueError("recipe_qualification_suite_id_required")
    data_digest = workload.get("data_sha256")
    if (not isinstance(data_digest, str) or len(data_digest) != 64
            or any(character not in "0123456789abcdef" for character in data_digest)):
        raise ValueError("recipe_qualification_data_digest_required")
    return _canonical({"workload": workload, "seed": seed, "methodology": method})


def evaluate_recipe_qualification(
    *,
    baseline_spec: Mapping[str, Any],
    candidate_spec: Mapping[str, Any],
    baseline_measurements: Sequence[Mapping[str, Any]],
    candidate_measurements: Sequence[Mapping[str, Any]],
    thresholds: Mapping[str, Any],
    trusted_inputs: bool,
) -> dict[str, Any]:
    """Evaluate exact, repeated baseline and candidate receipts against floors.

    ``trusted_inputs`` is an explicit integration assertion, not authentication.
    Callers must establish receipt provenance before passing records here.
    Optional metrics must be measured in every repeat when required or limited.
    Unknown metric names fail closed and remain visible.
    """
    if trusted_inputs is not True:
        raise ValueError("recipe_qualification_trusted_inputs_required")
    if not isinstance(baseline_spec, Mapping) or not isinstance(candidate_spec, Mapping):
        raise ValueError("recipe_qualification_specs_required")
    if not isinstance(thresholds, Mapping):
        raise ValueError("recipe_qualification_thresholds_required")
    if _identity(baseline_spec) != _identity(candidate_spec):
        return {
            "schema": "hub-recipe-qualification-decision/1",
            "promotion_ready": False,
            "status": "rejected",
            "reasons": ["baseline_candidate_workload_identity_mismatch"],
            "unsupported_metrics": [],
            "metrics": {},
            "trust_boundary": "trusted_in_process_inputs_required",
        }

    minimum_quality = thresholds.get("minimum_quality_score")
    maximum_regression = thresholds.get("maximum_quality_regression")
    minimum_repeats = thresholds.get("minimum_repeats")
    maximum_duration = thresholds.get("maximum_completion_time_ms")
    maximum_duration_cv = thresholds.get("maximum_duration_cv")
    minimum_speedup = thresholds.get("minimum_speedup_ratio", 0.0)
    required_metrics = thresholds.get("required_metrics", ["quality_score", "duration_ms"])
    if (not _number(minimum_quality) or not 0 <= minimum_quality <= 1
            or not _number(maximum_regression) or not 0 <= maximum_regression <= 1
            or type(minimum_repeats) is not int or minimum_repeats < 2
            or not _number(maximum_duration) or maximum_duration <= 0
            or not _number(maximum_duration_cv) or maximum_duration_cv < 0
            or not _number(minimum_speedup) or minimum_speedup < 0
            or not isinstance(required_metrics, Sequence) or isinstance(required_metrics, (str, bytes))
            or any(not isinstance(metric, str) for metric in required_metrics)):
        raise ValueError("recipe_qualification_thresholds_invalid")

    maximum_metrics = thresholds.get("maximum_metrics", {})
    minimum_metrics = thresholds.get("minimum_metrics", {})
    for limits, direction in ((maximum_metrics, -1), (minimum_metrics, 1)):
        if (not isinstance(limits, Mapping) or any(
            key not in OPTIONAL_METRICS or METRIC_DIRECTIONS[key] != direction or not metric_number(value)
            for key, value in limits.items()
        )):
            raise ValueError("recipe_qualification_thresholds_invalid")
    unsupported = sorted(set(required_metrics) - _SUPPORTED_METRICS)
    baseline = _measurements(baseline_measurements, "baseline")
    candidate = _measurements(candidate_measurements, "candidate")
    reasons: list[str] = []
    if len(baseline) < minimum_repeats:
        reasons.append("baseline_repeat_count_below_minimum")
    if len(candidate) < minimum_repeats:
        reasons.append("candidate_repeat_count_below_minimum")
    if unsupported:
        reasons.append("required_metrics_unsupported_by_receipt_schema")

    required_optional = (set(required_metrics) | set(maximum_metrics) | set(minimum_metrics)) & set(OPTIONAL_METRICS)
    for label, rows in (("baseline", baseline), ("candidate", candidate)):
        for key in sorted(required_optional):
            if not all(metric_number(row.get(key)) for row in rows):
                reasons.append(f"{label}_required_metric_missing:{key}")
    for key, limit in maximum_metrics.items():
        if all(metric_number(row.get(key)) for row in candidate) and max(row[key] for row in candidate) > limit:
            reasons.append(f"candidate_metric_exceeds_limit:{key}")
    for key, limit in minimum_metrics.items():
        if all(metric_number(row.get(key)) for row in candidate) and min(row[key] for row in candidate) < limit:
            reasons.append(f"candidate_metric_below_limit:{key}")

    baseline_quality = [float(row["quality_score"]) for row in baseline]
    candidate_quality = [float(row["quality_score"]) for row in candidate]
    baseline_duration = [float(row["duration_ms"]) for row in baseline]
    candidate_duration = [float(row["duration_ms"]) for row in candidate]
    baseline_median_duration = median(baseline_duration)
    candidate_median_duration = median(candidate_duration)
    baseline_duration_cv = pstdev(baseline_duration) / (sum(baseline_duration) / len(baseline_duration))
    duration_cv = pstdev(candidate_duration) / (sum(candidate_duration) / len(candidate_duration))
    speedup = baseline_median_duration / candidate_median_duration
    candidate_min_quality = min(candidate_quality)
    baseline_min_quality = min(baseline_quality)
    quality_drop = max(0.0, baseline_min_quality - candidate_min_quality)

    if candidate_min_quality < minimum_quality:
        reasons.append("candidate_quality_below_floor")
    if quality_drop > maximum_regression:
        reasons.append("candidate_quality_regression_exceeds_limit")
    if max(candidate_duration) > maximum_duration:
        reasons.append("candidate_completion_time_exceeds_limit")
    if baseline_duration_cv > maximum_duration_cv:
        reasons.append("baseline_duration_unstable")
    if duration_cv > maximum_duration_cv:
        reasons.append("candidate_duration_unstable")
    if speedup < minimum_speedup:
        reasons.append("candidate_speedup_below_minimum")

    return {
        "schema": "hub-recipe-qualification-decision/1",
        "promotion_ready": not reasons,
        "status": "promotion_ready" if not reasons else "rejected",
        "reasons": reasons,
        "unsupported_metrics": unsupported,
        "metrics": {
            "baseline_min_quality_score": baseline_min_quality,
            "candidate_min_quality_score": candidate_min_quality,
            "quality_drop": quality_drop,
            "baseline_median_completion_time_ms": baseline_median_duration,
            "baseline_duration_cv": baseline_duration_cv,
            "candidate_median_completion_time_ms": candidate_median_duration,
            "candidate_max_completion_time_ms": max(candidate_duration),
            "candidate_duration_cv": duration_cv,
            "median_completion_speedup": speedup,
            "baseline_optional_metrics": aggregate_optional(baseline),
            "candidate_optional_metrics": aggregate_optional(candidate),
        },
        "trust_boundary": "trusted_in_process_inputs_required",
    }


def cuda_portable_facts(hardware: Mapping[str, Any]) -> dict | None:
    """Require one explicitly dedicated CUDA device; never combine facts across GPUs."""
    caps = hardware.get("capabilities")
    inventory = hardware.get("static_inventory")
    accelerators = inventory.get("accelerators") if isinstance(inventory, Mapping) else None
    gpus = accelerators.get("gpus") if isinstance(accelerators, Mapping) else None
    if not isinstance(caps, Mapping) or caps.get("cuda") is not True or not isinstance(gpus, list):
        return None
    if any(not isinstance(row, Mapping) or not row.get("backend") for row in gpus):
        return None
    devices = [row for row in gpus if row["backend"] == "cuda"]
    if len(devices) != 1:
        return None
    device = devices[0]
    cap, memory = device.get("compute_capability"), device.get("reported_memory_mib")
    if (device.get("vendor") != "nvidia" or device.get("integrated") is not False
            or device.get("shared_memory") is not False or type(cap) not in (int, float)
            or not math.isfinite(cap) or not 1 <= cap < 100
            or abs(cap * 10 - round(cap * 10)) > 1e-6 or type(memory) is not int or memory <= 0):
        return None
    return {"compute_capability": round(cap * 10), "minimum_dedicated_vram_mib": memory}


def valid_portable_requirements(value: Any) -> bool:
    base = {"os", "architecture", "isa_features", "minimum_logical_cores", "minimum_physical_ram_bytes"}
    if not isinstance(value, Mapping) or set(value) not in (base, base | {"cuda_device"}):
        return False
    if "cuda_device" in value:
        device = value["cuda_device"]
        if (not isinstance(device, Mapping) or set(device) != {"compute_capability", "minimum_dedicated_vram_mib"}
                or type(device["compute_capability"]) is not int or not 10 <= device["compute_capability"] < 1000
                or type(device["minimum_dedicated_vram_mib"]) is not int
                or device["minimum_dedicated_vram_mib"] <= 0):
            return False
    flags = value["isa_features"]
    return (type(value["os"]) is str and type(value["architecture"]) is str
            and value["os"] in {"windows", "linux", "darwin"} and value["architecture"] in {"amd64", "arm64"}
            and isinstance(flags, list) and 0 < len(flags) <= 256
            and all(type(flag) is str and 0 < len(flag) <= 64 and flag.isascii()
                    and flag == flag.casefold() and all(ch.isalnum() or ch in "._-" for ch in flag) for flag in flags)
            and flags == sorted(set(flags))
            and all(type(value[key]) is int and value[key] > 0
                    for key in ("minimum_logical_cores", "minimum_physical_ram_bytes")))


def qualify_and_publish_recipe_candidate(
    store: Any,
    candidate: Mapping[str, Any],
    *,
    baseline_spec: Mapping[str, Any],
    candidate_spec: Mapping[str, Any],
    baseline_evidence: Any,
    candidate_evidence: Any,
    thresholds: Mapping[str, Any],
    portable_requirements: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Publish versioned candidate only from trusted evidence that passes quality gates.

    This is an in-process integration boundary. The caller must pass evidence
    envelopes created after independent receipt authentication. External records
    alone cannot be promoted by this helper.
    """
    from copy import deepcopy

    from .recipe_candidate_store import (
        RecipeCandidateStore, TrustedRecipeEvidence, _identity as candidate_identity,
        _validated_evidence, canonical_experiment_identity,
    )

    if not isinstance(store, RecipeCandidateStore):
        raise ValueError("recipe_qualification_candidate_store_required")
    if not isinstance(candidate, Mapping) or not isinstance(candidate.get("id"), str):
        raise ValueError("recipe_qualification_candidate_required")
    if not isinstance(baseline_evidence, TrustedRecipeEvidence) or not isinstance(
        candidate_evidence, TrustedRecipeEvidence
    ):
        raise ValueError("recipe_qualification_trusted_evidence_required")

    baseline_id = canonical_experiment_identity(candidate, baseline_spec)
    candidate_id = canonical_experiment_identity(candidate, candidate_spec)
    if baseline_id == candidate_id:
        raise ValueError("recipe_qualification_distinct_experiments_required")
    identity = candidate_identity(candidate)
    receipt_hashes = []
    for expected, evidence in ((baseline_id, baseline_evidence), (candidate_id, candidate_evidence)):
        records = _validated_evidence(candidate, identity, evidence)
        if any(row["experiment_id"] != expected for row in records):
            raise ValueError("recipe_qualification_evidence_experiment_mismatch")
        receipt_hashes.append(sorted(row["receipt_sha256"] for row in records))
    if len(set(receipt_hashes[0] + receipt_hashes[1])) != sum(map(len, receipt_hashes)):
        raise ValueError("recipe_qualification_duplicate_receipts")

    decision = evaluate_recipe_qualification(
        baseline_spec=baseline_spec,
        candidate_spec=candidate_spec,
        baseline_measurements=baseline_evidence.measurements,
        candidate_measurements=candidate_evidence.measurements,
        thresholds=thresholds,
        trusted_inputs=True,
    )
    if decision["promotion_ready"] is not True:
        return {
            "decision": decision,
            "publication": {"performed": False, "reason": "qualification_gate_rejected"},
        }

    qualified = deepcopy(dict(candidate))
    qualified["qualification_status"] = "qualified"
    qualified["role"] = candidate_spec.get("role") or candidate.get("role")
    qualified["recipe"] = {**qualified["recipe"], **candidate_spec.get("config", {})}
    review = {
        "schema": "hub-recipe-qualification-review/1", "status": "promotion_ready",
        "activation_authorized": False, "baseline_experiment_id": baseline_id,
        "workload_sha256": hashlib.sha256(_identity(candidate_spec).encode()).hexdigest(),
        "candidate_experiment_id": candidate_id, "baseline_receipt_sha256": receipt_hashes[0],
        "candidate_receipt_sha256": receipt_hashes[1],
        "thresholds": {key: thresholds[key] for key in (
            "minimum_quality_score", "maximum_quality_regression", "minimum_repeats",
            "maximum_completion_time_ms", "maximum_duration_cv", "minimum_speedup_ratio",
            "required_metrics", "maximum_metrics", "minimum_metrics",
        ) if key in thresholds},
    }
    if portable_requirements is not None:
        if not valid_portable_requirements(portable_requirements):
            raise ValueError("recipe_qualification_portable_requirements_invalid")
        review["portable_requirements"] = dict(portable_requirements)
    review["review_sha256"] = hashlib.sha256(_canonical(review).encode()).hexdigest()
    published = store.publish(qualified, candidate_evidence, qualification_review=review)
    return {
        "decision": decision,
        "publication": {"performed": True, "candidate": published},
    }
