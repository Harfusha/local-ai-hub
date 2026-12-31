"""Run the pinned Nomic CPU baseline through the existing held-out owner.

The owner handles admission, cancellation, native execution and cleanup.
Results are observations for review and cannot publish or activate a recipe.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Mapping
from typing import Any

from .embedding_retrieval_eval import parse_heldout_retrieval_dataset
from .nomic_retrieval_config import NOMIC_CPU_PROFILE, parse_nomic_cpu_runtime_receipt
from .recipe_stock_command import resolve_stock_recipe_profile

NOMIC_CPU_RECIPE_METHOD = {"id": "nomic-heldout-document-ndcg-v1"}


class _AlreadyAttempted(Exception):
    pass


def run_recorded_nomic_cpu_recipe(
    state_dir: Path | str, service: Any, candidate: Mapping[str, Any], spec: Mapping[str, Any],
    experiment_id: str, **kwargs: Any,
) -> dict[str, Any]:
    """Claim a portable identity once and persist unreviewed attempts in the existing store.

    A crash or uncertain owner outcome leaves the claim in place. Recovery
    requires explicit operator review, so a second caller cannot repeat it.
    """
    from .recipe_candidate_store import RecipeCandidateStore

    root = Path(state_dir)
    if not root.is_absolute() or not root.is_dir() or root.resolve() != root:
        raise ValueError("recipe_nomic_cpu_state_dir_invalid")
    if "_before_execute" in kwargs or "_include_observation" in kwargs:
        raise ValueError("recipe_nomic_cpu_hook_not_allowed")
    store = RecipeCandidateStore(root)

    def claim() -> None:
        store_root = root / "recipe-candidates"
        if store_root.resolve() != store_root:
            raise ValueError("recipe_nomic_cpu_state_dir_invalid")
        if not store.claim_experiment(candidate, spec):
            raise _AlreadyAttempted

    try:
        result = run_nomic_cpu_recipe(service, candidate, spec, experiment_id, _before_execute=claim,
                                      _include_observation=True, **kwargs)
    except _AlreadyAttempted:
        return {"experiment_id": experiment_id, "status": "already_claimed_or_attempted",
                "trusted_measurements": [], "activation_authorized": False}
    observation = result.pop("_observation", None)
    if observation is not None:
        from .recipe_nomic_review import save_observation

        result["observation_sha256"] = save_observation(root, observation)
    outcome = {key: result[key] for key in ("status", "dataset_sha256", "terminal_sha256",
               "observation_sha256", "quality_score", "duration_ms", "cleanup_confirmed") if key in result}
    store.record_experiment(candidate, spec, outcome=outcome)
    if observation is not None:
        from .recipe_nomic_publication import _remember_owned_observation

        _remember_owned_observation(root, observation)
    return result


def run_nomic_cpu_recipe(
    service: Any, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str, *,
    authorized_experiment_id: str, dataset_raw: bytes, runtime_manifest_raw: bytes,
    approved_runtime_manifest_sha256: str, heldout_attestation: dict[str, Any],
    run_id: str, valid_until: str, wait_timeout: float, cancel_event: Any = None,
    _before_execute: Any = None, _include_owner_result: bool = False, _include_observation: bool = False,
) -> dict[str, Any]:
    """Execute one explicitly authorized baseline using the registered Nomic owner."""
    profile = resolve_stock_recipe_profile(candidate, spec, experiment_id,
                                           authorized_experiment_id=authorized_experiment_id)
    method = spec.get("methodology")
    repeated = (type(method) is dict and set(method) == {"id", "repeat_count", "repeat_index"}
                and method["id"] == NOMIC_CPU_RECIPE_METHOD["id"] and type(method["repeat_count"]) is int
                and method["repeat_count"] == 3 and type(method["repeat_index"]) is int
                and 0 <= method["repeat_index"] < 3)
    if (profile.get("profile_id") != "nomic-notebook-cpu-batch8-t4"
            or spec.get("role") != "embedding" or spec.get("config") != candidate.get("recipe")
            or (method != NOMIC_CPU_RECIPE_METHOD and not repeated) or type(spec.get("seed")) is not int
            or spec["seed"] != 0):
        raise ValueError("recipe_nomic_cpu_baseline_required")
    _, dataset_sha = parse_heldout_retrieval_dataset(dataset_raw)
    if spec.get("workload") != {"suite_id": "embedding_retrieval_dataset.v1", "data_sha256": dataset_sha}:
        raise ValueError("recipe_nomic_cpu_dataset_mismatch")
    if (type(runtime_manifest_raw) is not bytes
            or hashlib.sha256(runtime_manifest_raw).hexdigest() != approved_runtime_manifest_sha256):
        raise ValueError("recipe_nomic_cpu_manifest_mismatch")
    if (type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
            or type(wait_timeout) not in (int, float) or not math.isfinite(wait_timeout)
            or not 0 < wait_timeout <= 600):
        raise ValueError("recipe_nomic_cpu_run_budget_invalid")
    runtime = profile["runtime"]
    pinned_files = {name.casefold(): sha for name, _, sha in profile["runtime_files"]}
    try:
        if len(runtime_manifest_raw) > 256 * 1024:
            raise ValueError
        manifest = json.loads(runtime_manifest_raw)
        modules = manifest["modules"]
        if (type(manifest.get("schema")) is not int or manifest["schema"] != 1
                or manifest.get("backend") != "llama_cpp" or manifest.get("device") != "cpu"
                or manifest.get("engine") != "llama-server.exe"
                or manifest.get("engine_sha256") != runtime["executable_sha256"]
                or type(manifest.get("build")) is not str or len(manifest["build"]) < 8
                or not runtime["revision"].startswith(manifest["build"])
                or type(modules) is not list or not 1 <= len(modules) <= 128):
            raise ValueError
        seen = set()
        for module in modules:
            name, sha = module["filename"].casefold(), module["sha256"]
            if name in seen or pinned_files.get(name) != sha:
                raise ValueError
            seen.add(name)
        if "llama-server.exe" not in seen:
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("recipe_nomic_cpu_manifest_identity_mismatch") from exc
    route = profile["route_settings"]
    expected_route = {
        "context_length": NOMIC_CPU_PROFILE["context"], "parallel": NOMIC_CPU_PROFILE["parallel"],
        "batch_size": NOMIC_CPU_PROFILE["batch"], "ubatch_size": NOMIC_CPU_PROFILE["ubatch"],
        "threads": NOMIC_CPU_PROFILE["threads"], "threads_batch": NOMIC_CPU_PROFILE["threads_batch"],
        "pooling": NOMIC_CPU_PROFILE["pooling"], "embd_normalize": NOMIC_CPU_PROFILE["normalize"],
        "gpu_layers": 0, "embedding": True,
    }
    if any(type(route.get(k)) is not type(v) or route[k] != v for k, v in expected_route.items()):
        raise ValueError("recipe_nomic_cpu_profile_mismatch")
    from .nomic_candidate_workload import NomicHeldOutMeasurementWorkload

    if not callable(getattr(service, "evaluate_nomic_embedding_candidate_holdout", None)):
        raise ValueError("recipe_nomic_cpu_owner_unavailable")
    try:
        expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
        NomicHeldOutMeasurementWorkload._validate_attestation(
            heldout_attestation, dataset_sha, expiry, datetime.now(timezone.utc))
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("recipe_nomic_cpu_attestation_invalid") from exc
    if _before_execute is not None:
        _before_execute()
    result = service.evaluate_nomic_embedding_candidate_holdout(
        dataset_raw, expected_device="cpu", run_id=run_id,
        approved_runtime_manifest_sha256=approved_runtime_manifest_sha256,
        runtime_manifest_raw=runtime_manifest_raw, heldout_attestation=heldout_attestation,
        valid_until=valid_until, wait_timeout=wait_timeout, cancel_event=cancel_event,
    )
    if not isinstance(result, Mapping) or result.get("success") is not True:
        return {"experiment_id": experiment_id, "status": "not_completed",
                "owner_result": {key: result.get(key) for key in (
                    "error_code", "operation_not_started", "outcome_unknown", "terminal", "retryable"
                )} if isinstance(result, Mapping) else None,
                "trusted_measurements": [], "activation_authorized": False}
    measurement = result.get("candidate_measurement")
    if (result.get("schema") != "nomic_embedding_retrieval_candidate.v1"
            or result.get("dataset_sha256") != dataset_sha or result.get("device") != "cpu"
            or result.get("backend") != "llama_cpp" or result.get("model_digest") != candidate["model_identity"]["sha256"]
            or result.get("cleanup_confirmed") is not True or result.get("activation_allowed") is not False
            or result.get("production_authorized") is not False or not isinstance(measurement, Mapping)):
        raise ValueError("recipe_nomic_cpu_result_mismatch")
    receipt = parse_nomic_cpu_runtime_receipt(measurement.get("cpu_runtime_receipt"))
    if (receipt.engine_sha256 != runtime["executable_sha256"]
            or not runtime["revision"].startswith(receipt.build)
            or receipt.runtime_manifest_sha256 != approved_runtime_manifest_sha256
            or receipt.runtime_fingerprint != result.get("runtime_fingerprint")
            or measurement.get("runtime_roster_sha256") != receipt.runtime_roster_sha256
            or any(pinned_files.get(name.casefold()) != sha for name, sha in receipt.loaded_modules)):
        raise ValueError("recipe_nomic_cpu_runtime_mismatch")
    metrics = result.get("retrieval_metrics")
    elapsed = result.get("total_elapsed_ms")
    score = metrics.get("ndcg_at_10") if isinstance(metrics, Mapping) else None
    if (type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1
            or type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed <= 0):
        raise ValueError("recipe_nomic_cpu_metrics_invalid")
    observation = None
    if _include_observation and repeated:
        from .recipe_nomic_review import make_observation

        observation = make_observation(candidate, spec, experiment_id, run_id, result)
    return {
        "experiment_id": experiment_id, "status": "observed_unreviewed",
        "dataset_sha256": dataset_sha, "runtime_fingerprint": receipt.runtime_fingerprint,
        "terminal_sha256": measurement.get("terminal_sha256"),
        "quality_score": score, "duration_ms": elapsed,
        "retrieval_metrics": dict(metrics), "cleanup_confirmed": True,
        "trusted_measurements": [], "activation_authorized": False,
        **({"owner_result": dict(result)} if _include_owner_result else {}),
        **({"_observation": observation} if observation is not None else {}),
    }
