"""Bind paired grounded preprocessing measurements to exact recipe identities.

The native owner must admit and run each arm under its resource lease and
confirm cleanup. Results remain unverified until a backend-specific receipt
verifier authenticates the native observations.
"""
from __future__ import annotations

from copy import deepcopy
from statistics import median
import hashlib
import json
import re
from typing import Any, Protocol

from .preprocessing_paired_benchmark import run_paired_preprocessing
from .recipe_candidate_store import canonical_experiment_identity

METHOD = "preprocessing-paired-grounded-v1"
_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class PreprocessingBenchmarkOwner(Protocol):
    """Native integration boundary. Admission must hold a live resource lease."""

    def admit(self, candidate: dict, spec: dict, experiment_id: str) -> bool: ...
    def current(self, experiment_id: str) -> bool: ...
    def execute(self, prompt: dict, arm: str, experiment_id: str) -> dict: ...
    def close(self) -> bool: ...


def preprocessing_comparison_identity(
    arms: dict, *, cases: list, output_schema: dict, hardware_sha256: str,
) -> str:
    """Bind the complete dataset, schema, hardware and both recipe identities."""
    if type(arms) is not dict or set(arms) != {"baseline", "candidate"} or not isinstance(hardware_sha256, str) or not _SHA.fullmatch(hardware_sha256):
        raise ValueError("recipe_preprocessing_binding_invalid")
    dataset = _digest({"cases": cases, "output_schema": output_schema})
    identities = {}
    common = None
    for arm, value in arms.items():
        if type(value) is not dict or set(value) != {"candidate", "spec"}:
            raise ValueError("recipe_preprocessing_arm_invalid")
        candidate, spec = value["candidate"], value["spec"]
        if (spec.get("role") != "preprocessing" or spec.get("methodology") != {"id": METHOD}
                or type(spec.get("seed")) is not int or spec.get("workload", {}).get("data_sha256") != dataset):
            raise ValueError("recipe_preprocessing_workload_mismatch")
        comparison = (spec["workload"], spec["seed"], spec["methodology"])
        if common is not None and comparison != common:
            raise ValueError("recipe_preprocessing_comparison_mismatch")
        common = comparison
        identities[arm] = canonical_experiment_identity(candidate, spec)
    if identities["baseline"] == identities["candidate"]:
        raise ValueError("recipe_preprocessing_duplicate_experiment")
    return _digest({"schema": "hub-recipe-preprocessing-comparison/1", "experiments": identities,
                    "hardware_sha256": hardware_sha256, "dataset_sha256": dataset})


def preprocessing_observed_metrics(rows: list[dict]) -> dict[str, float | None]:
    """Convert validated case observations to recipe metric units."""
    elapsed = sum(row["elapsed_ms"] for row in rows)
    ttft = [row.get("ttft_ms") for row in rows]
    return {
        "energy_j": sum(row["energy_j"] for row in rows) if all(row.get("energy_j") is not None for row in rows) else None,
        "cold_start_ms": median(cold) if (cold := [row["cold_start_ms"] for row in rows
            if row.get("cold_start_ms") is not None]) and len(cold) == sum(row.get("phase") == "cold" for row in rows) else None,
        "peak_memory_mib": max(row["ram_bytes"] for row in rows) / (1024 ** 2),
        "peak_vram_mib": max(row["vram_bytes"] for row in rows) / (1024 ** 2),
        "ttft_ms": median(ttft) if all(value is not None for value in ttft) else None,
        "throughput_per_second": sum(row["output_tokens"] for row in rows) * 1000 / elapsed if elapsed > 0 else None,
    }


def run_recipe_preprocessing_comparison(
    owner: PreprocessingBenchmarkOwner, arms: dict, *, cases: list, output_schema: dict,
    hardware_sha256: str, authorized_comparison_id: str, _cached_baseline=None, _on_baseline=None,
) -> dict:
    """Execute one explicitly authorized paired comparison through a native owner.

    No caller-supplied result can promote a recipe. A failed cleanup makes the
    comparison unusable and the owner must retain its resource lease.
    """
    arms, cases, output_schema = deepcopy((arms, cases, output_schema))
    comparison = preprocessing_comparison_identity(
        arms, cases=cases, output_schema=output_schema, hardware_sha256=hardware_sha256,
    )
    if comparison != authorized_comparison_id:
        raise ValueError("recipe_preprocessing_authorization_required")
    ids, identities = {}, {}
    for arm, value in arms.items():
        candidate, spec = value["candidate"], value["spec"]
        ids[arm] = canonical_experiment_identity(candidate, spec)
        identities[arm] = {"artifact_sha256": candidate["model_identity"]["sha256"],
                           "runtime_sha256": candidate["runtime_identity"]["closure_sha256"],
                           "hardware_sha256": hardware_sha256, "generation_sha256": _digest(spec["config"])}

    if _cached_baseline is not None and _cached_baseline.experiment_id != ids["baseline"]:
        raise ValueError("recipe_baseline_binding_mismatch")

    def admitted(_identity: dict, arm: str) -> bool:
        value = arms[arm]
        return (owner.admit(deepcopy(value["candidate"]), deepcopy(value["spec"]), ids[arm]) is True
                and owner.current(ids[arm]) is True)

    def execute(prompt: dict, arm: str) -> dict:
        if owner.current(ids[arm]) is not True:
            raise RuntimeError("recipe_preprocessing_lease_lost")
        response = owner.execute(deepcopy(prompt), arm, ids[arm])
        if owner.current(ids[arm]) is not True:
            raise RuntimeError("recipe_preprocessing_lease_lost")
        return response

    def baseline_ready(evaluation: dict) -> None:
        if owner.close() is not True:
            raise RuntimeError("recipe_preprocessing_cleanup_unconfirmed")
        _on_baseline(evaluation)

    try:
        result = run_paired_preprocessing(cases=cases, output_schema=output_schema, identities=identities,
                                          admitted=admitted, execute=execute, evidence_class="unverified",
                                          require_baseline_pass=True, _cached_baseline=_cached_baseline,
                                          _baseline_ready=baseline_ready if _on_baseline is not None else None)
    finally:
        if owner.close() is not True:
            raise RuntimeError("recipe_preprocessing_cleanup_unconfirmed")
    measurements = {}
    for arm, rows in result["cases"].items():
        metrics = result["metrics"][arm]
        measurements[arm] = {"experiment_id": ids[arm],
                             "quality_score": min(metrics["exact_rate"], metrics["required_fact_recall"]),
                             "duration_ms": sum(row["elapsed_ms"] for row in rows),
                             "peak_ram_bytes": metrics["peak_ram_bytes"],
                             "peak_vram_bytes": metrics["peak_vram_bytes"],
                             **preprocessing_observed_metrics(rows),
                             "completed": metrics["completion_rate"] == 1,
                             "schema_rate": metrics["schema_rate"]}
    return {"schema": "hub-recipe-preprocessing-comparison/1", "comparison_id": comparison,
            "measurements": measurements, "evaluation": result, "cleanup_confirmed": True,
            "baseline_reused": _cached_baseline is not None,
            "trusted_measurements": [], "activation_authorized": False}
