import hashlib
import json

import pytest

import test_qualify_nomic_export
from test_nomic_runtime_benchmark import Owner
from test_review_nomic_export import _policy
from tools.model_training.nomic_runtime_benchmark import benchmark_owned_nomic_runtime
from tools.model_training.qualify_nomic_export import measure_nomic_export
from tools.model_training.review_nomic_runtime import review_nomic_runtime

paired = test_qualify_nomic_export.paired


def _raw(value):
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()


def test_runtime_review_binds_all_evidence_and_never_activates(paired):
    quality = measure_nomic_export(**paired)
    quality_raw = _raw(quality)
    quality_policy = _raw(_policy(quality, quality_raw))
    identities = {arm: paired[arm].identity() for arm in ("baseline", "candidate")}
    runtime = benchmark_owned_nomic_runtime(dataset_raw=paired["dataset_raw"], identities=identities,
                                            owner=Owner(), evidence_class="synthetic-fixture")
    runtime_raw = _raw(runtime)
    digest = lambda raw: hashlib.sha256(raw).hexdigest()
    limits = {role: {"load_ms": 3_600_000, "cold_ms": 3_600_000, "warm_p95_ms": 3_600_000,
                     "peak_rss_bytes": 1_000_000_000, "peak_vram_bytes": 0}
              for role in ("query", "document")}
    policy = {"schema": "nomic_runtime_review_policy.v1", "dataset_sha256": digest(paired["dataset_raw"]),
              "quality_sha256": digest(quality_raw), "quality_policy_sha256": digest(quality_policy),
              "runtime_sha256": digest(runtime_raw), "candidate_max": limits, "max_regression": limits}
    args = dict(dataset_raw=paired["dataset_raw"], quality_raw=quality_raw, quality_policy_raw=quality_policy,
                runtime_raw=runtime_raw)
    result = review_nomic_runtime(**args, resource_policy_raw=_raw(policy))
    assert result["status"] == "unverified_evidence"
    assert result["activation_allowed"] is False
    assert result["qualification_receipt_issued"] is False
    policy["candidate_max"] = {role: {**values, "peak_rss_bytes": 1} for role, values in limits.items()}
    result = review_nomic_runtime(**args, resource_policy_raw=_raw(policy))
    assert result["status"] == "rejected"
    assert "query_peak_rss_bytes_above_limit" in result["reasons"]
    with pytest.raises(ValueError, match="exact evidence bytes"):
        review_nomic_runtime(**{**args, "runtime_raw": runtime_raw + b" "}, resource_policy_raw=_raw(policy))
    policy["max_regression"] = {"query": {}, "document": {}}
    with pytest.raises(ValueError, match="metric limits"):
        review_nomic_runtime(**args, resource_policy_raw=_raw(policy))
