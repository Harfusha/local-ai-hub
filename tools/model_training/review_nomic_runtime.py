"""Screen bound Nomic quality and runtime evidence without activating models."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from local_ai_hub.embedding_retrieval_eval import parse_heldout_retrieval_dataset
from .nomic_runtime_benchmark import bind_nomic_runtime_benchmark
from .review_nomic_export import _read, review_nomic_export

_METRICS = {"load_ms", "cold_ms", "warm_p95_ms", "peak_rss_bytes", "peak_vram_bytes"}


def _limits(value):
    if type(value) is not dict or set(value) != {"query", "document"}:
        raise ValueError("complete runtime role limits required")
    for role in value.values():
        if type(role) is not dict or set(role) != _METRICS:
            raise ValueError("complete runtime metric limits required")
        for key, limit in role.items():
            if (type(limit) not in (int, float) or not math.isfinite(limit) or limit < 0
                    or (key.endswith("_bytes") and type(limit) is not int)):
                raise ValueError("invalid runtime metric limit")
    return value


def _metrics(result):
    return {"load_ms": result["load_ms"], "cold_ms": result["cold_first_batch"]["elapsed_ms"],
            "warm_p95_ms": result["warm_p95_ms"], **{
                key: result["resources"][key] for key in ("peak_rss_bytes", "peak_vram_bytes")}}


def review_nomic_runtime(*, dataset_raw: bytes, quality_raw: bytes, quality_policy_raw: bytes,
                         runtime_raw: bytes, resource_policy_raw: bytes) -> dict:
    """Require exact paired evidence and operator limits. Never issue activation authority."""
    digest = lambda raw: hashlib.sha256(raw).hexdigest()
    quality, runtime, policy = _read(quality_raw), _read(runtime_raw), _read(resource_policy_raw)
    if (set(policy) != {"schema", "dataset_sha256", "quality_sha256", "quality_policy_sha256",
                        "runtime_sha256", "candidate_max", "max_regression"}
            or policy["schema"] != "nomic_runtime_review_policy.v1"
            or policy["dataset_sha256"] != digest(dataset_raw)
            or policy["quality_sha256"] != digest(quality_raw)
            or policy["quality_policy_sha256"] != digest(quality_policy_raw)
            or policy["runtime_sha256"] != digest(runtime_raw)):
        raise ValueError("resource policy must bind exact evidence bytes")
    maximum, regression = _limits(policy["candidate_max"]), _limits(policy["max_regression"])
    quality_review = review_nomic_export(quality_raw, quality_policy_raw)
    binding = bind_nomic_runtime_benchmark(dataset_raw=dataset_raw, quality_report=quality, runtime_report=runtime)
    dataset, _ = parse_heldout_retrieval_dataset(dataset_raw)
    evidence_class = runtime.get("evidence_class")
    if evidence_class not in ("unverified", "synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("invalid runtime evidence class")
    if evidence_class == "operator-reviewed-local" and dataset["operator_id"].casefold().startswith("synthetic"):
        raise ValueError("synthetic holdout cannot be reviewed as local evidence")
    reasons = list(quality_review["reasons"])
    for role in ("query", "document"):
        baseline = _metrics(runtime["results"]["baseline"][role])
        candidate = _metrics(runtime["results"]["candidate"][role])
        for key in sorted(_METRICS):
            if candidate[key] > maximum[role][key]:
                reasons.append(f"{role}_{key}_above_limit")
            if candidate[key] - baseline[key] > regression[role][key]:
                reasons.append(f"{role}_{key}_regression")
    status = ("rejected" if reasons else "eligible_for_independent_review"
              if evidence_class == "operator-reviewed-local" else "unverified_evidence")
    return {"schema": "nomic_runtime_review.v1", "status": status, "reasons": sorted(set(reasons)),
            "resource_policy_sha256": digest(resource_policy_raw), "quality_review": quality_review,
            "runtime_binding": binding, "evidence_class": evidence_class,
            "qualification_receipt_issued": False, "activation_allowed": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("dataset", "quality", "quality-policy", "runtime", "resource-policy"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    result = review_nomic_runtime(dataset_raw=args.dataset.read_bytes(), quality_raw=args.quality.read_bytes(),
                                 quality_policy_raw=args.quality_policy.read_bytes(),
                                 runtime_raw=args.runtime.read_bytes(), resource_policy_raw=args.resource_policy.read_bytes())
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
