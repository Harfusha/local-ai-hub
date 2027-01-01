"""Local evidence and explicit review of repeated Nomic CPU observations.

Observations are local records, not portable qualification authority. Publishing
requires an independently approved report digest and never activates a route.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

from .nomic_retrieval_config import parse_nomic_cpu_runtime_receipt
from .nomic_candidate_measurements import nomic_cpu_capability_fingerprint
from .recipe_candidate_store import RecipeCandidateStore, canonical_experiment_identity
from .recipe_stock_command import resolve_stock_recipe_profile


def _bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _sha(value: Any) -> str:
    return hashlib.sha256(_bytes(value)).hexdigest()


def make_observation(candidate: dict, spec: dict, experiment_id: str, run_id: str, result: dict) -> dict:
    """Capture only validated, locally produced metrics and terminal evidence."""
    measurement = result["candidate_measurement"]
    terminal = measurement["cpu_terminal_receipt"]
    receipt = parse_nomic_cpu_runtime_receipt(measurement["cpu_runtime_receipt"])
    terminal_sha = terminal.get("terminal_sha256")
    if (canonical_experiment_identity(candidate, spec) != experiment_id
            or terminal.get("schema") != "nomic_cpu_heldout_terminal.v2"
            or terminal.get("run_id") != run_id or terminal.get("dataset_sha256") != spec["workload"]["data_sha256"]
            or terminal.get("cpu_runtime_receipt") != measurement["cpu_runtime_receipt"]
            or terminal.get("runtime_fingerprint") != receipt.runtime_fingerprint
            or terminal.get("cleanup_confirmed") is not True or terminal.get("fallback") is not False
            or terminal.get("candidate_only") is not True or terminal.get("activation_allowed") is not False
            or terminal.get("production_authorized") is not False
            or terminal.get("qualification_receipt_issued") is not False
            or terminal_sha != measurement.get("terminal_sha256")
            or terminal_sha != _sha({k: v for k, v in terminal.items() if k != "terminal_sha256"})):
        raise ValueError("recipe_nomic_terminal_evidence_invalid")
    portable_candidate = {key: candidate[key] for key in
                          ("id", "qualification_status", "model_identity", "runtime_identity", "capability_predicates", "recipe")}
    return {"schema": "hub-nomic-recipe-observation/1", "experiment_id": experiment_id,
            "candidate_id": candidate["id"], "candidate": portable_candidate, "spec": spec, "run_id": run_id,
            "quality_score": result["retrieval_metrics"]["ndcg_at_10"],
            "duration_ms": result["total_elapsed_ms"], "terminal": terminal}


def save_observation(state_dir: Path, observation: dict) -> str:
    """Persist an immutable local observation by content digest."""
    raw = _bytes(observation)
    digest = hashlib.sha256(raw).hexdigest()
    root = state_dir / "recipe-candidates" / "observations"
    if not state_dir.is_absolute() or state_dir.resolve() != state_dir or root.resolve() != root:
        raise ValueError("recipe_nomic_observation_path_invalid")
    root.mkdir(parents=True, exist_ok=True)
    if root.resolve() != root:
        raise ValueError("recipe_nomic_observation_path_invalid")
    path = root / (digest + ".json")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        if path.is_symlink() or path.read_bytes() != raw:
            raise ValueError("recipe_nomic_observation_collision")
    else:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    return digest


def review_recorded_nomic_observations(
    state_dir: Path, observation_sha256s: list[str], *, minimum_quality: float,
    maximum_quality_spread: float, maximum_duration_ratio: float,
) -> dict:
    """Review local records only. Content hashes do not authenticate their author."""
    import re

    root = state_dir / "recipe-candidates" / "observations"
    if (not state_dir.is_absolute() or state_dir.resolve() != state_dir or root.resolve() != root
            or type(observation_sha256s) is not list or len(observation_sha256s) != 3
            or any(type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None
                   for value in observation_sha256s) or len(set(observation_sha256s)) != 3):
        raise ValueError("recipe_nomic_observation_path_invalid")
    store = RecipeCandidateStore(state_dir)
    rows = []
    for digest in observation_sha256s:
        path = root / (digest + ".json")
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("recipe_nomic_observation_missing_or_invalid")
        with path.open("rb") as stream:
            raw = stream.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("recipe_nomic_observation_digest_mismatch")
        row = json.loads(raw)
        if _bytes(row) != raw:
            raise ValueError("recipe_nomic_observation_not_canonical")
        record = store.find_experiment(row["experiment_id"], observation_sha256=digest)
        outcome = record.get("outcome_claim") if record else None
        if (not isinstance(outcome, dict) or outcome.get("status") != "observed_unreviewed"
                or outcome.get("observation_sha256") != digest
                or outcome.get("quality_score") != row.get("quality_score")
                or outcome.get("duration_ms") != row.get("duration_ms")
                or outcome.get("terminal_sha256") != row["terminal"].get("terminal_sha256")):
            raise ValueError("recipe_nomic_observation_record_mismatch")
        rows.append(row)
    report = review_nomic_observations(rows, minimum_quality=minimum_quality,
                                       maximum_quality_spread=maximum_quality_spread,
                                       maximum_duration_ratio=maximum_duration_ratio)
    report = {**report, "provenance": "local_content_integrity_only", "publication_authorized": False}
    return {**report, "review_sha256": _sha(report)}


def review_nomic_observations(
    observations: list[dict], *, minimum_quality: float, maximum_quality_spread: float,
    maximum_duration_ratio: float,
) -> dict:
    """Review three distinct runs of one exact recipe and workload."""
    limits = (minimum_quality, maximum_quality_spread, maximum_duration_ratio)
    if (any(type(v) not in (int, float) or not math.isfinite(v) for v in limits)
            or not 0 <= minimum_quality <= 1 or not 0 <= maximum_quality_spread <= 1
            or maximum_duration_ratio < 1 or type(observations) is not list or len(observations) != 3):
        raise ValueError("recipe_nomic_review_policy_invalid")
    identities, runs, indexes, generations, cleanups, common = set(), set(), set(), set(), set(), None
    qualities, durations, digests = [], [], []
    runtime_binding: tuple[str, str, str] | None = None
    portable_requirements = None
    for row in observations:
        if type(row) is not dict or row.get("schema") != "hub-nomic-recipe-observation/1":
            raise ValueError("recipe_nomic_observation_invalid")
        spec = row["spec"]
        candidate = row["candidate"]
        if (candidate.get("id") != row.get("candidate_id")
                or canonical_experiment_identity(candidate, spec) != row.get("experiment_id")):
            raise ValueError("recipe_nomic_experiment_identity_invalid")
        profile = resolve_stock_recipe_profile(candidate, spec, row["experiment_id"],
                                               authorized_experiment_id=row["experiment_id"])
        method = spec.get("methodology", {})
        if (set(method) != {"id", "repeat_count", "repeat_index"}
                or method.get("id") != "nomic-heldout-document-ndcg-v1" or method.get("repeat_count") != 3
                or type(method.get("repeat_index")) is not int or method["repeat_index"] not in range(3)):
            raise ValueError("recipe_nomic_repeat_identity_invalid")
        comparable = {**spec, "methodology": {k: v for k, v in method.items() if k != "repeat_index"}}
        identity = _sha({"candidate_id": row["candidate_id"], "spec": comparable})
        if common is not None and common != identity:
            raise ValueError("recipe_nomic_comparison_mismatch")
        common = identity
        terminal = row["terminal"]
        receipt = parse_nomic_cpu_runtime_receipt(terminal["cpu_runtime_receipt"])
        capabilities = terminal.get("cpu_capabilities")
        if nomic_cpu_capability_fingerprint(capabilities, host_fingerprint=receipt.host_fingerprint) != receipt.cpu_capabilities_sha256:
            raise ValueError("recipe_nomic_cpu_capability_evidence_invalid")
        requirements = {"os": "windows", "architecture": "amd64",
                        "isa_features": sorted(feature.casefold() for feature in capabilities["isa_features"]),
                        "minimum_logical_cores": 4, "minimum_physical_ram_bytes": 32 * 1024 ** 3}
        if portable_requirements is not None and portable_requirements != requirements:
            raise ValueError("recipe_nomic_cpu_capability_evidence_mismatch")
        portable_requirements = requirements
        pinned = {name.casefold(): sha for name, _, sha in profile["runtime_files"]}
        if (profile.get("profile_id") != "nomic-notebook-cpu-batch8-t4"
                or terminal.get("model_digest") != candidate["model_identity"]["sha256"]
                or receipt.runtime_manifest_sha256 != terminal.get("runtime_manifest_sha256")
                or receipt.runtime_roster_sha256 != terminal.get("runtime_roster_sha256")
                or receipt.cpu_capabilities_sha256 != terminal.get("cpu_capabilities_sha256")
                or receipt.host_fingerprint != terminal.get("host_fingerprint")
                or terminal.get("production_authorized") is not False
                or terminal.get("qualification_receipt_issued") is not False
                or terminal.get("fallback") is not False
                or receipt.engine_sha256 != profile["runtime"]["executable_sha256"]
                or not profile["runtime"]["revision"].startswith(receipt.build)
                or any(pinned.get(name.casefold()) != sha for name, sha in receipt.loaded_modules)
                or terminal.get("schema") != "nomic_cpu_heldout_terminal.v2"
                or terminal.get("terminal_sha256") != _sha({k: v for k, v in terminal.items() if k != "terminal_sha256"})
                or terminal.get("run_id") != row["run_id"]
                or terminal.get("dataset_sha256") != spec["workload"]["data_sha256"]
                or terminal.get("runtime_fingerprint") != receipt.runtime_fingerprint
                or terminal.get("cleanup_confirmed") is not True or terminal.get("fallback") is not False
                or terminal.get("candidate_only") is not True or terminal.get("activation_allowed") is not False):
            raise ValueError("recipe_nomic_terminal_evidence_invalid")
        quality, duration = row.get("quality_score"), row.get("duration_ms")
        if (type(quality) not in (int, float) or not math.isfinite(quality) or not 0 <= quality <= 1
                or type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0):
            raise ValueError("recipe_nomic_metrics_invalid")
        if (row["experiment_id"] in identities or row["run_id"] in runs or method["repeat_index"] in indexes
                or receipt.process_generation in generations or receipt.cleanup_receipt_id in cleanups):
            raise ValueError("recipe_nomic_repeat_duplicate")
        identities.add(row["experiment_id"])
        runs.add(row["run_id"])
        indexes.add(method["repeat_index"])
        generations.add(receipt.process_generation)
        cleanups.add(receipt.cleanup_receipt_id)
        comparison_runtime = (receipt.runtime_fingerprint, receipt.host_fingerprint, receipt.cpu_capabilities_sha256)
        if runtime_binding is not None and comparison_runtime != runtime_binding:
            raise ValueError("recipe_nomic_runtime_comparison_mismatch")
        runtime_binding = comparison_runtime
        qualities.append(quality)
        durations.append(duration)
        digests.append(_sha(row))
    spread = max(qualities) - min(qualities)
    ratio = max(durations) / min(durations)
    passed = min(qualities) >= minimum_quality and spread <= maximum_quality_spread and ratio <= maximum_duration_ratio
    # Bind the task independently of the candidate and tuning parameters so
    # signed results for different recipes can be compared on the same work.
    workload = {key: value for key, value in spec.items() if key not in {"config", "methodology"}}
    workload["methodology"] = {key: value for key, value in method.items() if key != "repeat_index"}
    workload_sha256 = _sha({"schema": "hub-recipe-workload/1", "spec": workload})
    return {"schema": "hub-nomic-recipe-review/1", "status": "eligible_for_review" if passed else "failed",
            "comparison_sha256": common, "workload_sha256": workload_sha256, "observation_sha256": sorted(digests),
            "portable_requirements": portable_requirements,
            "minimum_observed_quality": min(qualities), "quality_spread": spread, "duration_ratio": ratio,
            "policy": {"minimum_quality": minimum_quality, "maximum_quality_spread": maximum_quality_spread,
                       "maximum_duration_ratio": maximum_duration_ratio},
            "activation_authorized": False}
