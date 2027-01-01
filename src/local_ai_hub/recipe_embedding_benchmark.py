"""Paired held-out embedding measurements on an explicitly admitted owner.

Each arm builds its own document and query space. Results are observations;
native receipt authentication and publication remain separate operations.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import re
from typing import Any, Protocol

from .embedding_retrieval_eval import evaluate_retrieval_vectors, parse_heldout_retrieval_dataset
from .recipe_candidate_store import RecipeCandidateStore, _resolve_experiment_role, canonical_experiment_identity

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_METHOD = {"id": "embedding-heldout-retrieval-v1", "metric": "ndcg_at_10"}


class EmbeddingBenchmarkOwner(Protocol):
    def admit(self, candidate: dict, spec: dict, experiment_id: str) -> bool: ...
    def current(self, experiment_id: str) -> bool: ...
    def embed(self, texts: list[str], purpose: str, experiment_id: str) -> dict: ...
    def close(self) -> bool: ...


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def embedding_comparison_identity(arms: dict, dataset_raw: bytes, hardware_sha256: str,
                                  quality_floor: float) -> str:
    _, dataset_sha = parse_heldout_retrieval_dataset(dataset_raw)
    if (type(arms) is not dict or set(arms) != {"baseline", "candidate"}
            or type(hardware_sha256) is not str or not _SHA.fullmatch(hardware_sha256)
            or type(quality_floor) not in (int, float) or not math.isfinite(quality_floor)
            or not 0 <= quality_floor <= 1):
        raise ValueError("recipe_embedding_binding_invalid")
    ids, seed, method = {}, None, None
    for arm, value in arms.items():
        if type(value) is not dict or set(value) != {"candidate", "spec"}:
            raise ValueError("recipe_embedding_arm_invalid")
        candidate, spec = value["candidate"], value["spec"]
        identity = canonical_experiment_identity(candidate, spec)
        from .recipe_nomic_cpu_benchmark import NOMIC_CPU_RECIPE_METHOD

        nomic_method = (spec.get("methodology") == NOMIC_CPU_RECIPE_METHOD
                        and candidate.get("id") == "nomic-notebook-cpu-batch8-t4"
                        and candidate.get("source_profile_id") == "nomic-notebook-cpu-batch8-t4"
                        and spec.get("seed") == 0)
        if (_resolve_experiment_role(candidate, spec) != "embedding"
                or not (spec.get("methodology") == _METHOD or nomic_method)
                or spec.get("workload") != {"suite_id": "embedding_retrieval_dataset.v1", "data_sha256": dataset_sha}
                or type(spec.get("seed")) is not int or (seed is not None and spec["seed"] != seed)
                or (method is not None and spec["methodology"] != method)):
            raise ValueError("recipe_embedding_workload_mismatch")
        seed, method = spec["seed"], spec["methodology"]
        ids[arm] = identity
    if ids["baseline"] == ids["candidate"]:
        raise ValueError("recipe_embedding_duplicate_experiment")
    return _digest({"schema": "hub-recipe-embedding-comparison/1", "experiments": ids,
                    "dataset_sha256": dataset_sha, "hardware_sha256": hardware_sha256,
                    "quality_floor": quality_floor})


def plan_recipe_embedding_comparison(request: dict) -> dict:
    """Plan an exact held-out comparison without opening a runtime owner."""
    if (type(request) is not dict or set(request) != {"arms", "dataset_json", "hardware_sha256", "quality_floor"}
            or type(request["dataset_json"]) is not str):
        raise ValueError("recipe_embedding_request_invalid")
    raw = request["dataset_json"].encode("utf-8")
    comparison = embedding_comparison_identity(request["arms"], raw, request["hardware_sha256"], request["quality_floor"])
    return {"schema": "hub-recipe-embedding-plan/1", "comparison_id": comparison,
            "experiment_ids": {arm: canonical_experiment_identity(value["candidate"], value["spec"])
                               for arm, value in request["arms"].items()},
            "methodology": dict(_METHOD), "quality_floor": request["quality_floor"],
            "steps": ["admit_exact_baseline", "embed_documents_and_queries", "evaluate_retrieval",
                      "close_baseline", "admit_candidate_if_baseline_passes", "repeat_on_same_holdout", "close_candidate"],
            "execution_authorized": False, "activation_authorized": False}


def embedding_campaign_identity(arms: dict, dataset_raw: bytes, hardware_sha256: str,
                                quality_floor: float, repetitions: int) -> str:
    if type(repetitions) is not int or not 3 <= repetitions <= 5:
        raise ValueError("recipe_embedding_repetitions_invalid")
    comparison = embedding_comparison_identity(arms, dataset_raw, hardware_sha256, quality_floor)
    return _digest({"schema": "hub-embedding-campaign/1", "comparison_id": comparison,
                    "repetitions": repetitions})


def _campaign_root(state, campaign_id: str, *, create: bool):
    from pathlib import Path
    if not isinstance(state, Path):
        raise ValueError("recipe_embedding_campaign_path_invalid")
    root = state / "recipe-embedding-campaigns" / campaign_id
    if (not state.is_absolute() or state.resolve() != state
            or not _SHA.fullmatch(campaign_id) or root.resolve() != root):
        raise ValueError("recipe_embedding_campaign_path_invalid")
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def run_cpu_embedding_campaign(state, owner, arms: dict, *, dataset_raw: bytes, hardware_sha256: str,
                               quality_floor: float, repetitions: int, authorized_campaign_id: str) -> dict:
    """Sign repeated observations only from the admitted native CPU owner."""
    from .recipe_cpu_embedding_owner import CpuEmbeddingOwner
    from .recipe_preprocessing_campaign import _observed_portable_requirements, _write_receipt
    from .recipe_stock_command import resolve_stock_recipe_profile

    if type(owner) is not CpuEmbeddingOwner:
        raise ValueError("recipe_embedding_native_owner_required")
    campaign = embedding_campaign_identity(arms, dataset_raw, hardware_sha256, quality_floor, repetitions)
    if campaign != authorized_campaign_id or owner.authority_current() is not True:
        raise ValueError("recipe_embedding_campaign_authorization_required")
    arms = deepcopy(arms)
    baseline, candidate = (arms[name] for name in ("baseline", "candidate"))
    if (baseline["candidate"] != candidate["candidate"]
            or baseline["spec"].get("config") != baseline["candidate"].get("recipe")):
        raise ValueError("recipe_embedding_campaign_baseline_required")
    comparison = embedding_comparison_identity(arms, dataset_raw, hardware_sha256, quality_floor)
    ids = {name: canonical_experiment_identity(arm["candidate"], arm["spec"]) for name, arm in arms.items()}
    for name, arm in arms.items():
        resolve_stock_recipe_profile(arm["candidate"], arm["spec"], ids[name], authorized_experiment_id=ids[name])
    portable = _observed_portable_requirements(hardware_sha256)
    dataset, dataset_sha = parse_heldout_retrieval_dataset(dataset_raw)
    store = RecipeCandidateStore(state)
    root = _campaign_root(state, campaign, create=True)
    for name in ("baseline", "candidate"):
        if not store.claim_experiment(arms[name]["candidate"], arms[name]["spec"]):
            raise ValueError("recipe_embedding_already_claimed_or_attempted")
    receipts = []
    try:
        for index in range(repetitions):
            if owner.authority_current() is not True:
                raise ValueError("recipe_embedding_owner_lost")
            result = run_recipe_embedding_comparison(owner, arms, store=store, dataset_raw=dataset_raw,
                hardware_sha256=hardware_sha256, quality_floor=quality_floor,
                authorized_comparison_id=comparison, _campaign_claimed=True)
            if result.get("status") != "observed_unreviewed" or result.get("cleanup_confirmed") is not True:
                raise ValueError("recipe_embedding_campaign_incomplete")
            measurements = result["measurements"]
            for name in ("baseline", "candidate"):
                row = measurements[name]
                if (row.get("experiment_id") != ids[name] or row.get("dataset_sha256") != dataset_sha
                        or row.get("peak_vram_mib") != 0
                        or row.get("retrieval_metrics", {}).get("ndcg_at_10") != row.get("quality_score")):
                    raise ValueError("recipe_embedding_campaign_measurement_mismatch")
            body = {"schema": "hub-embedding-campaign-receipt/1", "campaign_id": campaign,
                    "comparison_id": comparison, "index": index, "experiment_ids": ids,
                    "hardware_sha256": hardware_sha256, "portable_requirements": portable,
                    "dataset_sha256": dataset_sha, "query_count": len(dataset["cases"]),
                    "cleanup_confirmed": True, "measurements": measurements}
            receipts.append(_write_receipt(state, root, index, body))
    finally:
        if owner.close() is not True:
            raise ValueError("recipe_embedding_cleanup_unconfirmed")
    return {"campaign_id": campaign, "receipt_sha256": receipts, "status": "observed_unreviewed",
            "activation_authorized": False}


def _embedding_campaign_evidence(state, arms: dict, *, dataset_raw: bytes, hardware_sha256: str,
                                 quality_floor: float, repetitions: int):
    import base64
    from cryptography.exceptions import InvalidSignature
    from .recipe_preprocessing_campaign import _key, _raw
    from .recipe_qualification_gate import valid_portable_requirements

    campaign = embedding_campaign_identity(arms, dataset_raw, hardware_sha256, quality_floor, repetitions)
    comparison = embedding_comparison_identity(arms, dataset_raw, hardware_sha256, quality_floor)
    dataset, dataset_sha = parse_heldout_retrieval_dataset(dataset_raw)
    ids = {name: canonical_experiment_identity(arm["candidate"], arm["spec"]) for name, arm in arms.items()}
    root = _campaign_root(state, campaign, create=False)
    key = _key(state, create=False).public_key()
    rows, digests, portable = {"baseline": [], "candidate": []}, [], None
    for index in range(repetitions):
        path = root / f"{index}.json"
        if path.is_symlink() or path.resolve() != path or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("recipe_embedding_receipt_invalid")
        raw = path.read_bytes()
        try:
            envelope = json.loads(raw)
            body = envelope["body"]
            if (raw != _raw(envelope) or set(envelope) != {"body", "signature"}
                    or body["schema"] != "hub-embedding-campaign-receipt/1" or body["campaign_id"] != campaign
                    or body["comparison_id"] != comparison or body["index"] != index or body["experiment_ids"] != ids
                    or body["hardware_sha256"] != hardware_sha256 or body["dataset_sha256"] != dataset_sha
                    or body["query_count"] != len(dataset["cases"]) or body["cleanup_confirmed"] is not True):
                raise ValueError("recipe_embedding_receipt_binding_mismatch")
            key.verify(base64.b64decode(envelope["signature"], validate=True), _raw(body))
        except (KeyError, TypeError, ValueError, InvalidSignature) as exc:
            raise ValueError("recipe_embedding_receipt_invalid") from exc
        requirements = body.get("portable_requirements")
        if (not valid_portable_requirements(requirements) or "cuda_device" in requirements
                or (portable is not None and portable != requirements)):
            raise ValueError("recipe_embedding_portable_requirements_invalid")
        portable = requirements
        digest = hashlib.sha256(raw).hexdigest()
        digests.append(digest)
        for name in rows:
            measurement = body["measurements"][name]
            if (measurement.get("experiment_id") != ids[name] or measurement.get("dataset_sha256") != dataset_sha
                    or measurement.get("peak_vram_mib") != 0
                    or measurement.get("retrieval_metrics", {}).get("ndcg_at_10") != measurement.get("quality_score")):
                raise ValueError("recipe_embedding_measurement_invalid")
            candidate = arms[name]["candidate"]
            model, runtime = candidate["model_identity"], candidate["runtime_identity"]
            receipt = _digest([digest, name])
            rows[name].append({
                **{k: measurement.get(k) for k in ("quality_score", "duration_ms", "peak_memory_mib",
                                                    "peak_vram_mib", "throughput_per_second")},
                "measurement_id": receipt, "receipt_sha256": receipt, "experiment_id": ids[name],
                "candidate_id": candidate["id"], "model_id": model["id"], "model_revision": model["revision"],
                "model_sha256": model["sha256"], "runtime_id": runtime["id"], "runtime_version": runtime["version"],
                "runtime_sha256": runtime["closure_sha256"], "completed": True, "truncated": False,
                "fallback_used": False, "synthetic": False, "native_execution": True,
                "physical_device_placement": True, "cleanup_confirmed": True,
                "retrieval_quality": {"dataset_sha256": dataset_sha, "metric": "ndcg_at_k", "k": 10,
                    "query_count": len(dataset["cases"]), "complete": True, "score": measurement["quality_score"]},
            })
    return campaign, rows, digests, portable


def review_cpu_embedding_campaign(state, arms: dict, *, thresholds: dict, **inputs) -> dict:
    from .recipe_qualification_gate import evaluate_recipe_qualification

    if (not isinstance(thresholds, dict) or type(thresholds.get("minimum_quality_score")) not in (int, float)
            or thresholds["minimum_quality_score"] < inputs["quality_floor"]):
        raise ValueError("recipe_embedding_quality_floor_required")
    campaign, rows, digests, portable = _embedding_campaign_evidence(state, arms, **inputs)
    decision = evaluate_recipe_qualification(baseline_spec=arms["baseline"]["spec"],
        candidate_spec=arms["candidate"]["spec"], baseline_measurements=rows["baseline"],
        candidate_measurements=rows["candidate"], thresholds=thresholds, trusted_inputs=True)
    report = {"schema": "hub-embedding-campaign-review/1", "campaign_id": campaign,
              "receipt_sha256": digests, "portable_requirements": portable, "thresholds": thresholds,
              "decision": decision, "activation_authorized": False}
    return {**report, "review_sha256": _digest(report)}


def publish_cpu_embedding_campaign(state, arms: dict, *, thresholds: dict, authorized_review_sha256: str, **inputs) -> dict:
    from .recipe_candidate_store import TrustedRecipeEvidence
    from .recipe_qualification_gate import qualify_and_publish_recipe_candidate
    from .recipe_qualification_signatures import sign_recipe_record

    report = review_cpu_embedding_campaign(state, arms, thresholds=thresholds, **inputs)
    if report["review_sha256"] != authorized_review_sha256:
        raise ValueError("recipe_embedding_review_authorization_required")
    _, rows, _, portable = _embedding_campaign_evidence(state, arms, **inputs)
    result = qualify_and_publish_recipe_candidate(RecipeCandidateStore(state), arms["candidate"]["candidate"],
        baseline_spec=arms["baseline"]["spec"], candidate_spec=arms["candidate"]["spec"],
        baseline_evidence=TrustedRecipeEvidence._from_trusted_caller(rows["baseline"]),
        candidate_evidence=TrustedRecipeEvidence._from_trusted_caller(rows["candidate"]),
        thresholds=thresholds, portable_requirements=portable)
    if result["publication"]["performed"]:
        sign_recipe_record(state, result["publication"]["candidate"])
        result["publication"]["signed"] = True
    return result


def prepare_scheduled_embedding_comparison(
    discovery: dict, *, candidate_id: str, experiment_id: str, dataset_json: str,
    hardware_sha256: str, quality_floor: float, repetitions: int | None = None,
) -> dict:
    """Bind the exact discovery schedule to the existing CPU embedding owner. Never execute."""
    from .recipe_stock_command import resolve_stock_recipe_profile
    from .selected_pack_installer import selected_stock_recipe_candidates

    if (not isinstance(discovery, dict) or discovery.get("role") != "embedding"
            or candidate_id != "nomic-notebook-cpu-batch8-t4" or type(dataset_json) is not str
            or len(dataset_json.encode()) > 2_000_000):
        raise ValueError("recipe_embedding_discovery_invalid")
    benchmark = discovery.get("benchmark")
    suite = benchmark.get("suite") if isinstance(benchmark, dict) else None
    if not isinstance(suite, dict) or type(quality_floor) not in (int, float) or suite.get("quality_floor") != quality_floor:
        raise ValueError("recipe_embedding_quality_floor_mismatch")
    schedules = benchmark.get("candidate_schedules") if isinstance(benchmark, dict) else None
    if not isinstance(schedules, list):
        raise ValueError("recipe_embedding_schedule_missing")
    groups = [g for g in schedules if isinstance(g, dict) and g.get("candidate_id") == candidate_id]
    if len(groups) != 1 or not isinstance(groups[0].get("schedule"), list):
        raise ValueError("recipe_embedding_schedule_missing")
    rows = groups[0]["schedule"]
    baselines = [r for r in rows if isinstance(r, dict) and r.get("kind") == "baseline"]
    choices = [r for r in rows if isinstance(r, dict) and r.get("experiment_id") == experiment_id]
    if len(baselines) != 1 or len(choices) != 1 or baselines[0] is choices[0]:
        raise ValueError("recipe_embedding_experiment_missing")
    matches = [c for c in selected_stock_recipe_candidates("embedding") if c["id"] == candidate_id]
    if len(matches) != 1:
        raise ValueError("recipe_embedding_candidate_invalid")
    candidate, arms = matches[0], {}
    for name, row in (("baseline", baselines[0]), ("candidate", choices[0])):
        source = row.get("scheduler_input")
        if (name == "candidate" and source is None and row.get("status") == "baseline_required"
                and row.get("experiment_identity_type") == "recipe_experiment_store_v1"
                and row.get("missing_runtime_parameters") == []
                and row.get("depends_on_experiment_id") == baselines[0].get("experiment_id")
                and isinstance(row.get("parameters"), dict)):
            base = baselines[0].get("scheduler_input")
            if not isinstance(base, dict) or not isinstance(base.get("spec"), dict):
                raise ValueError("recipe_embedding_schedule_unbound")
            source = {"candidate": base.get("candidate"), "spec": {**base["spec"], "config": row["parameters"]}}
        if (not isinstance(source, dict) or not isinstance(source.get("candidate"), dict)
                or source["candidate"].get("id") != candidate_id or not isinstance(source.get("spec"), dict)):
            raise ValueError("recipe_embedding_schedule_unbound")
        spec = source["spec"]
        identity = canonical_experiment_identity(candidate, spec)
        if identity != row.get("experiment_id") or canonical_experiment_identity(source["candidate"], spec) != identity:
            raise ValueError("recipe_embedding_experiment_mismatch")
        resolve_stock_recipe_profile(candidate, spec, identity, authorized_experiment_id=identity)
        arms[name] = {"candidate": candidate, "spec": spec}
    if arms["baseline"]["spec"].get("config") != candidate["recipe"]:
        raise ValueError("recipe_embedding_baseline_required")
    comparison = embedding_comparison_identity(arms, dataset_json.encode(), hardware_sha256, quality_floor)
    campaign_fields = ({"campaign_id": embedding_campaign_identity(arms, dataset_json.encode(),
                         hardware_sha256, quality_floor, repetitions), "repetitions": repetitions}
                       if repetitions is not None else {})
    return {
        "schema": "hub-scheduled-embedding-comparison/1",
        "request": {**campaign_fields, "comparison_id": comparison, "hardware_sha256": hardware_sha256,
                    "dataset_json": dataset_json, "quality_floor": quality_floor,
                    "arms": {name: {"candidate_id": candidate_id, "spec": arm["spec"]} for name, arm in arms.items()}},
        "execution_cli_template": ["python", "tools/recipe_preprocessing_execute.py", "--embedding",
                                   "--request", "<reviewed-request-file>", "--sha256", "<request-file-sha256>", "--confirm"],
        "operator_fields_required": ["memory_limit_mib", "stage_receipt_b64", "stage_receipt_sha256"],
        "execution_authorized": False, "activation_authorized": False,
    }


def attach_scheduled_embedding_comparison(discovery: dict, request: dict) -> None:
    required = {"candidate_id", "experiment_id", "dataset_json", "hardware_sha256", "quality_floor"}
    if not isinstance(request, dict) or set(request) not in (required, required | {"repetitions"}):
        raise ValueError("recipe_embedding_request_invalid")
    discovery["embedding_comparison_plan"] = prepare_scheduled_embedding_comparison(discovery, **request)


def run_recipe_embedding_comparison(owner: EmbeddingBenchmarkOwner, arms: dict, *, store: RecipeCandidateStore, dataset_raw: bytes,
                                    hardware_sha256: str, quality_floor: float,
                                    authorized_comparison_id: str, _campaign_claimed: bool = False) -> dict:
    arms = deepcopy(arms)
    comparison = embedding_comparison_identity(arms, dataset_raw, hardware_sha256, quality_floor)
    if authorized_comparison_id != comparison:
        raise ValueError("recipe_embedding_authorization_required")
    if not isinstance(store, RecipeCandidateStore):
        raise ValueError("recipe_embedding_store_required")
    dataset, dataset_sha = parse_heldout_retrieval_dataset(dataset_raw)
    docs, cases = dataset["documents"], dataset["cases"]
    results = {}
    for arm in ("baseline", "candidate"):
        candidate, spec = arms[arm]["candidate"], arms[arm]["spec"]
        experiment_id = canonical_experiment_identity(candidate, spec)
        config = {**candidate["recipe"], **spec.get("config", {})}
        identity = {"artifact_sha256": candidate["model_identity"]["sha256"],
                    "runtime_sha256": candidate["runtime_identity"]["closure_sha256"],
                    "hardware_sha256": hardware_sha256, "generation_sha256": _digest(config)}

        def embed(texts: list[str], purpose: str) -> dict:
            if owner.current(experiment_id) is not True:
                raise RuntimeError("recipe_embedding_owner_lost")
            row = owner.embed(texts, purpose, experiment_id)
            if owner.current(experiment_id) is not True:
                raise RuntimeError("recipe_embedding_owner_lost")
            if (not isinstance(row, dict) or row.get("identity") != identity or row.get("complete") is not True
                    or row.get("fallback_used") is not False or row.get("truncated") is not False
                    or not isinstance(row.get("vectors"), list) or len(row["vectors"]) != len(texts)
                    or type(row.get("elapsed_ms")) not in (int, float) or not math.isfinite(row["elapsed_ms"])
                    or row["elapsed_ms"] <= 0 or any(type(row.get(k)) is not int or row[k] < 0
                                                   for k in ("ram_bytes", "vram_bytes"))):
                raise ValueError("recipe_embedding_observation_invalid")
            return row

        if _campaign_claimed:
            if not store.has_execution_claim(experiment_id):
                raise RuntimeError("recipe_embedding_campaign_claim_missing")
        elif not store.claim_experiment(candidate, spec):
            raise RuntimeError("recipe_embedding_already_claimed_or_attempted")
        try:
            if owner.admit(deepcopy(candidate), deepcopy(spec), experiment_id) is not True:
                raise RuntimeError("recipe_embedding_admission_denied")
            documents = embed([doc["text"] for doc in docs], "document")
            queries = embed([case["text"] for case in cases], "query")
            evaluated = evaluate_retrieval_vectors(
                docs, documents["vectors"], cases,
                {case["case_id"]: vector for case, vector in zip(cases, queries["vectors"], strict=True)},
            )
            dimension = len(queries["vectors"][0])
            if "dimensions" in config and (type(config["dimensions"]) is not int or config["dimensions"] != dimension):
                raise ValueError("recipe_embedding_dimension_mismatch")
            elapsed = documents["elapsed_ms"] + queries["elapsed_ms"]
            results[arm] = {"experiment_id": experiment_id, "quality_score": evaluated["retrieval_metrics"]["ndcg_at_10"],
                            "retrieval_metrics": evaluated["retrieval_metrics"],
                            "retrieval_metrics_by_query_language": evaluated["retrieval_metrics_by_query_language"],
                            "rankings_sha256": _digest(evaluated["ranked_document_ids"]),
                            "dataset_sha256": dataset_sha, "dimensions": dimension, "duration_ms": elapsed,
                            "throughput_per_second": (len(docs) + len(cases)) * 1000 / elapsed,
                            "peak_memory_mib": max(documents["ram_bytes"], queries["ram_bytes"]) / 1024**2,
                            "peak_vram_mib": max(documents["vram_bytes"], queries["vram_bytes"]) / 1024**2}
        finally:
            if owner.close() is not True:
                raise RuntimeError("recipe_embedding_cleanup_unconfirmed")
        if not _campaign_claimed:
            store.record_experiment(candidate, spec, outcome={"status": "observed_unreviewed",
                                    "comparison_id": comparison, **results[arm], "cleanup_confirmed": True})
        if arm == "baseline" and results[arm]["quality_score"] < quality_floor:
            break
    return {"schema": "hub-recipe-embedding-comparison/1", "comparison_id": comparison,
            "measurements": results, "status": "observed_unreviewed" if len(results) == 2 else "baseline_quality_failed",
            "cleanup_confirmed": True, "trusted_measurements": [], "activation_authorized": False}
