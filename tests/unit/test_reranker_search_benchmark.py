from __future__ import annotations

import math

import pytest

from tools.benchmark_reranker import CASES, cache_state, evaluate_ranking, validate_cases
from tools import benchmark_reranker


def test_reranker_metrics_measure_order_and_relevance():
    result = evaluate_ranking(["noise", "target", "target"], ["target"])

    assert result["recall_at_k"] == 1.0
    assert result["precision_at_k"] == 0.5
    assert result["reciprocal_rank"] == 0.5
    assert result["ndcg_at_k"] == pytest.approx(1 / math.log2(3))


def test_reranker_benchmark_distinguishes_full_warm_hits_from_mixed_calls():
    assert cache_state({"cache_enabled": True, "cache_hits": 3, "computed": 0}, 3) == "warm_hit"
    assert cache_state({"cache_enabled": True, "cache_hits": 1, "computed": 2}, 3) == "mixed_hit_and_inference"
    assert cache_state({"cache_enabled": True, "cache_hits": 0, "computed": 3}, 3) == "inference_or_cold"


def test_reranker_query_set_has_verified_english_and_czech_cases():
    validate_cases(CASES)

    queries = [case["query"] for case in CASES]
    assert any("install" in query.lower() for query in queries)
    assert any("Jak " in query for query in queries)
    assert any("velikost" in query.lower() for query in queries)


def test_reranker_query_set_rejects_missing_labels_or_duplicate_candidate_ids():
    invalid = [{"query": "x", "candidates": [
        {"id": "same", "text": "a"}, {"id": "same", "text": "b"},
    ], "relevant_ids": ["missing"]}]

    with pytest.raises(ValueError):
        validate_cases(invalid)


def test_benchmark_respects_disabled_active_reranker_config(monkeypatch):
    seen = {}

    class DisabledReranker:
        def __init__(self, config):
            seen["enabled"] = config["features"]["reranker"]
            self.model_name = "disabled"
            self.device = "cpu"
            self.active_backend = self.active_device = None
            self._cache_hits = 0

        def rerank(self, *_args, **_kwargs):
            return {"success": False, "results": []}

        def is_loaded(self):
            return False

        def is_enabled(self):
            return False

    monkeypatch.setattr(benchmark_reranker, "load_config", lambda *_args, **_kwargs: {
        "hardware": {"profile": "high"}, "models": {}, "features": {"reranker": False},
    })
    monkeypatch.setattr(benchmark_reranker, "Reranker", DisabledReranker)

    result = benchmark_reranker.run(repeats=1)

    assert seen["enabled"] is False
    assert result["reranker_enabled"] is False
    assert result["model_loaded_at_start"] is False
    assert result["cases"][0]["samples"][0]["model_load_included"] is True


def test_benchmark_measures_uncached_inference_then_cached_latency(monkeypatch):
    calls = []

    class Reranker:
        def __init__(self, _config):
            self.model_name = "test-reranker"
            self.device = "cuda"
            self.active_backend = "torch"
            self.active_device = "cuda"
            self.cache_enabled = True

        def rerank(self, _query, documents, **_kwargs):
            calls.append(self.cache_enabled)
            return {
                "success": True,
                "results": [{"index": i, "score": float(len(documents) - i)} for i in range(len(documents))],
                "cache_enabled": self.cache_enabled,
                "cache_hits": len(documents) if self.cache_enabled else 0,
                "computed": 0 if self.cache_enabled else len(documents),
            }

        def is_loaded(self):
            return True

        def is_enabled(self):
            return True

        def release(self):
            pass

    monkeypatch.setattr(benchmark_reranker, "load_config", lambda *_args, **_kwargs: {
        "hardware": {"profile": "high"}, "models": {}, "features": {"reranker": True},
    })
    monkeypatch.setattr(benchmark_reranker, "Reranker", Reranker)
    monkeypatch.setattr(benchmark_reranker, "CASES", [CASES[0]])

    result = benchmark_reranker.run(repeats=1)

    assert calls == [False, True]
    case = result["cases"][0]
    assert case["inference_sample"]["cache_state"] == "bypassed_for_inference"
    assert case["inference_sample"]["model_load_included"] is False
    assert case["inference_sample"]["computed"] == len(CASES[0]["candidates"])
    assert case["samples"][0]["cache_state"] == "warm_hit"
    assert case["reranker_success"] is True


def test_benchmark_separates_failed_cold_ranking_from_warm_cache(monkeypatch):
    class FailingInferenceReranker:
        def __init__(self, _config):
            self.model_name = "test-reranker"
            self.device = "cuda"
            self.active_backend = "torch"
            self.active_device = "cuda"
            self.cache_enabled = True

        def rerank(self, _query, documents, **_kwargs):
            if not self.cache_enabled:
                return {
                    "success": False,
                    "error": "GPU inference timed out",
                    "results": [],
                    "cache_enabled": False,
                    "computed": None,
                }
            return {
                "success": True,
                "results": [
                    {"index": index, "score": float(index)}
                    for index in range(len(documents))
                ],
                "cache_enabled": True,
                "cache_hits": len(documents),
                "computed": 0,
            }

        def is_loaded(self):
            return True

        def is_enabled(self):
            return True

        def release(self):
            pass

    monkeypatch.setattr(benchmark_reranker, "load_config", lambda *_args, **_kwargs: {
        "hardware": {"profile": "high"}, "models": {}, "features": {"reranker": True},
    })
    monkeypatch.setattr(benchmark_reranker, "Reranker", FailingInferenceReranker)
    monkeypatch.setattr(benchmark_reranker, "CASES", [CASES[0]])

    result = benchmark_reranker.run(repeats=1)
    case = result["cases"][0]

    assert case["inference_sample"]["success"] is False
    assert case["inference_sample"]["error"] == "GPU inference timed out"
    assert case["reranked_order"] is None
    assert case["reranked"] is None
    assert case["samples"][0]["cache_state"] == "warm_hit"
    assert case["samples"][0]["ranked_order"] == ["install", "index", "search"]
    assert case["latency_by_cache_state"]["warm_hit"]["sample_count"] == 1
    assert case["reranker_success"] is False



def _receipt_result(device="NPU", *, cached=False, model="test-reranker", backend="openvino"):
    return {
        "success": True, "model": model, "backend": backend, "device": device,
        "results": [{"index": 2, "score": 3.0}, {"index": 0, "score": 1.0},
                    {"index": 1, "score": 2.0}],
        "cache_enabled": cached, "cache_hits": 3 if cached else 0,
        "computed": 0 if cached else 3,
    }


def _run_receipts(monkeypatch, outputs, *, requested="NPU"):
    calls, releases = [], []

    class Reranker:
        def __init__(self, _config):
            self.model_name = "test-reranker"
            self.device = requested
            # Deliberately show NPU as final resident state even after a fallback.
            self.active_backend = "openvino"
            self.active_device = "NPU"
            self.cache_enabled = True

        def rerank(self, query, documents, **kwargs):
            calls.append((query, len(documents), self.cache_enabled, kwargs))
            return outputs[len(calls) - 1]

        def is_loaded(self):
            return True

        def is_enabled(self):
            return True

        def release(self):
            releases.append(True)

    monkeypatch.setattr(benchmark_reranker, "load_config", lambda *_args, **_kwargs: {
        "hardware": {"profile": "integrated"}, "models": {}, "features": {"reranker": True},
    })
    monkeypatch.setattr(benchmark_reranker, "Reranker", Reranker)
    monkeypatch.setattr(benchmark_reranker, "CASES", [CASES[0]])
    report = benchmark_reranker.run(repeats=len(outputs) - 1)
    assert len(calls) == len(outputs) and releases == [True]
    assert [call[2] for call in calls] == [False] + [True] * (len(outputs) - 1)
    return report


def test_notebook_npu_receipt_requires_complete_per_call_identity_and_uncached_scores(monkeypatch):
    report = _run_receipts(monkeypatch, [
        _receipt_result("NPU.0"), _receipt_result("NPU.0", cached=True),
    ])
    row = report["cases"][0]
    evidence = report["npu_runtime_evidence"]
    assert row["reranker_success"] is True
    assert row["reranked_order"] == ["install", "index", "search"]
    assert row["reranked"]["reciprocal_rank"] == 1.0
    assert row["inference_sample"]["runtime_identity"] == {
        "model": "test-reranker", "backend": "openvino", "device": "NPU.0",
    }
    assert row["inference_sample"]["score_inventory_complete"] is True
    assert row["inference_sample"]["computed"] == 3
    assert row["samples"][0]["cache_state"] == "warm_hit"
    assert row["samples"][0]["runtime_identity"]["device"] == "NPU.0"
    assert evidence["attempt_count"] == evidence["observed_identity_count"] == 2
    assert evidence["full_uncached_inference_case_count"] == 1
    assert evidence["complete_requested_npu_inference_witness"] is True


def test_mid_benchmark_fallback_not_hidden_by_final_resident_npu(monkeypatch):
    report = _run_receipts(monkeypatch, [
        _receipt_result(), _receipt_result("cpu", backend="torch"), _receipt_result(cached=True),
    ])
    row = report["cases"][0]
    assert report["active_device"] == "NPU"  # only the final resident label
    assert row["reranker_success"] is True  # complete rankings, not an NPU qualification
    assert [x["runtime_identity"]["device"] for x in row["samples"]] == ["cpu", "NPU"]
    evidence = report["npu_runtime_evidence"]
    assert evidence["observed_identity_count"] == 3
    assert evidence["matching_requested_npu_attempt_count"] == 2
    assert evidence["all_attempts_match_requested_npu"] is False
    assert evidence["complete_requested_npu_inference_witness"] is False


def test_unknown_identity_keeps_complete_ranking_but_not_device_witness(monkeypatch):
    unknown = _receipt_result()
    for key in ("model", "backend", "device"):
        del unknown[key]
    report = _run_receipts(monkeypatch, [unknown, _receipt_result(cached=True)])
    row = report["cases"][0]
    assert row["reranker_success"] is True
    assert row["reranked_order"] == ["install", "index", "search"]
    assert row["inference_sample"]["runtime_identity_status"] == "identity_unknown"
    assert row["inference_sample"]["runtime_identity"]["device"] is None
    assert report["npu_runtime_evidence"]["complete_requested_npu_inference_witness"] is False


def test_wrong_specific_npu_and_non_npu_request_are_not_promoted(monkeypatch):
    report = _run_receipts(monkeypatch, [
        _receipt_result("NPU.1"), _receipt_result("NPU.1", cached=True),
    ], requested="NPU.0")
    assert report["npu_runtime_evidence"]["matching_requested_npu_attempt_count"] == 0
    assert report["npu_runtime_evidence"]["complete_requested_npu_inference_witness"] is False
    report = _run_receipts(monkeypatch, [
        _receipt_result("cpu", backend="torch"),
        _receipt_result("cpu", backend="torch", cached=True),
    ], requested="cpu")
    assert report["npu_runtime_evidence"]["requested_npu"] is False
    assert report["npu_runtime_evidence"]["complete_requested_npu_inference_witness"] is None
    assert report["cases"][0]["reranker_success"] is True


def test_malformed_score_inventory_never_becomes_a_quality_or_npu_witness(monkeypatch):
    valid = _receipt_result()["results"]
    bad_inventories = [
        valid[:-1], [valid[0], valid[0], valid[2]], [*valid[:-1], {"index": 3, "score": 2.0}],
        [*valid[:-1], {"index": True, "score": 2.0}],
        [*valid[:-1], {"index": 1, "score": float("nan")}],
        [*valid[:-1], {"index": 1, "score": float("inf")}],
        [*valid[:-1], {"index": 1, "score": True}],
        [*valid[:-1], {"index": 1, "score": "2.0"}],
        [*valid[:-1], {"index": 1}],
        None,
    ]
    for inventory in bad_inventories:
        malformed = {**_receipt_result(), "results": inventory}
        report = _run_receipts(monkeypatch, [malformed, _receipt_result(cached=True)])
        row = report["cases"][0]
        assert row["inference_sample"]["success"] is False
        assert row["inference_sample"]["score_inventory_complete"] is False
        assert row["inference_sample"]["runtime_identity_status"] == "invalid_scores"
        assert row["reranked_order"] is None and row["reranked"] is None
        assert row["reranker_success"] is False
        assert report["npu_runtime_evidence"]["complete_requested_npu_inference_witness"] is False
    wrong_model = _run_receipts(monkeypatch, [
        _receipt_result(model="other-reranker"), _receipt_result(cached=True),
    ])
    row = wrong_model["cases"][0]
    assert row["inference_sample"]["runtime_identity_status"] == "model_mismatch"
    assert row["inference_sample"]["score_inventory_complete"] is True
    assert row["reranked"] is None and row["reranker_success"] is False


def test_npu_identity_alone_or_cached_hits_do_not_prove_uncached_execution(monkeypatch):
    for missing in ("computed", "cache_hits", "cache_enabled"):
        uncached = _receipt_result()
        del uncached[missing]
        report = _run_receipts(monkeypatch, [uncached, _receipt_result(cached=True)])
        evidence = report["npu_runtime_evidence"]
        assert evidence["all_attempts_match_requested_npu"] is True
        assert evidence["complete_requested_npu_inference_witness"] is False
    report = _run_receipts(monkeypatch, [
        _receipt_result(cached=True), _receipt_result(cached=True),
    ])
    assert report["npu_runtime_evidence"]["full_uncached_inference_case_count"] == 0
    assert report["npu_runtime_evidence"]["complete_requested_npu_inference_witness"] is False

    malformed_repeat = {**_receipt_result(cached=True), "cache_hits": False}
    report = _run_receipts(monkeypatch, [_receipt_result(), malformed_repeat])
    evidence = report["npu_runtime_evidence"]
    assert evidence["full_uncached_inference_case_count"] == 1
    assert evidence["complete_cache_accounting_attempt_count"] == 1
    assert evidence["complete_requested_npu_inference_witness"] is False
