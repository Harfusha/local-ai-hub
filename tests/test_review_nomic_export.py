import hashlib
import json

import pytest

import test_qualify_nomic_export
from tools.model_training.qualify_nomic_export import measure_nomic_export
from tools.model_training.review_nomic_export import review_nomic_export

paired = test_qualify_nomic_export.paired


def _raw(value):
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()


def _policy(report, raw):
    metrics = ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10")
    return {
        "schema": "nomic_export_quality_policy.v2", "report_sha256": hashlib.sha256(raw).hexdigest(),
        "bindings": {"dataset_sha256": report["dataset_sha256"],
                     "export_manifest_sha256": report["export_manifest_sha256"],
                     "checkpoint_tree_sha256": report["checkpoint_tree_sha256"],
                     "baseline_sha256": report["baseline"]["identity"]["artifact_sha256"],
                     "candidate_sha256": report["candidate"]["identity"]["artifact_sha256"],
                     "runtime_sha256": report["candidate"]["identity"]["runtime_sha256"],
                     "hardware_sha256": report["candidate"]["identity"]["hardware_sha256"], "device": "cpu"},
        "languages": {language: {"min_queries": 20, "minimums": dict.fromkeys(metrics, 0.0),
                                  "max_regression": dict.fromkeys(metrics, 0.0)}
                      for language in ("cs", "en")},
        "max_batch_p95_ms": {"query": 3_600_000, "document": 3_600_000},
    }


def test_quality_review_never_authorizes_activation(paired):
    report = measure_nomic_export(**paired)
    raw = _raw(report)
    policy = _policy(report, raw)
    result = review_nomic_export(raw, _raw(policy))
    assert result["status"] == "eligible_for_native_review"
    assert result["activation_allowed"] is False
    assert result["qualification_receipt_issued"] is False
    policy["languages"]["cs"]["minimums"]["mrr"] = 1.0
    policy["languages"]["en"]["min_queries"] = 21
    result = review_nomic_export(raw, _raw(policy))
    assert result["status"] == "rejected"
    assert "en_insufficient_queries" in result["reasons"]
    report["baseline"]["metrics_by_language"]["cs"]["mrr"] = 1.0
    report["candidate"]["metrics_by_language"]["cs"]["mrr"] = 0.0
    raw = _raw(report)
    policy = _policy(report, raw)
    policy["max_batch_p95_ms"]["query"] = 0.000001
    result = review_nomic_export(raw, _raw(policy))
    assert "cs_mrr_regression" in result["reasons"]
    assert "query_batch_p95_exceeded" in result["reasons"]


def test_rejects_unbound_and_inconsistent_reports(paired):
    report = measure_nomic_export(**paired)
    raw = _raw(report)
    policy = _policy(report, raw)
    with pytest.raises(ValueError, match="bind the exact"):
        review_nomic_export(raw + b" ", _raw(policy))
    report["candidate"]["batch_timings"][0]["count"] = 1
    raw = _raw(report)
    policy["report_sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="batch counts"):
        review_nomic_export(raw, _raw(policy))


def test_rejects_missing_language_and_foreign_runtime(paired):
    report = measure_nomic_export(**paired)
    raw = _raw(report)
    policy = _policy(report, raw)
    for key in ("runtime_sha256", "hardware_sha256"):
        policy["bindings"][key] = "e" * 64
        with pytest.raises(ValueError, match="runtime identity"):
            review_nomic_export(raw, _raw(policy))
        policy = _policy(report, raw)
    legacy = {**report, "schema": "nomic_export_paired_measurement.v1"}
    legacy_raw = _raw(legacy)
    with pytest.raises(ValueError, match="invalid candidate-only measurement"):
        review_nomic_export(legacy_raw, _raw(_policy(legacy, legacy_raw)))
    policy = _policy(report, raw)
    del policy["languages"]["cs"]
    with pytest.raises(ValueError, match="language and latency"):
        review_nomic_export(raw, _raw(policy))
