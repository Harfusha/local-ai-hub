from __future__ import annotations

from tools import perf_gate


def test_idle_rag_benchmark_uses_current_inventory_schema():
    assert len(perf_gate._run_idle_rag_step(iterations=1)) == 1


def _benchmark() -> dict:
    sample_evidence = {"result_source": "lexical", "degraded": False, "truncated": False,
                       "read_errors": 0, "reranker_used": False, "quality": {"recall_at_k": 1.0}}
    return {
        "cases": [{
            "case_id": "example",
            "search_mode": "lexical",
            "result_source": "lexical",
            "success": True,
            "coverage_complete": True,
            "degraded": None,
            "reranker": {"used": False},
            "quality": {"recall_at_k": 1.0},
            "samples": [
                {**sample_evidence, "success": True, "http_status": 200, "cache_hit": False, "latency_ms": 12.0},
                {**sample_evidence, "success": True, "http_status": 200, "cache_hit": True, "latency_ms": 3.0},
            ],
        }],
    }


def test_repository_measurement_separates_cache_states_and_does_not_claim_acceptance():
    candidate = {"head": "abc", "sha256": "123"}
    report = perf_gate.summarize_repository_measurement(_benchmark(), candidate, candidate)
    assert report["status"] == "measured"
    assert report["first_request"]["p50_ms"] == 12.0
    assert report["repeated_requests"]["p50_ms"] == 3.0
    assert report["observed_cache"]["miss"]["count"] == 1
    assert report["observed_cache"]["hit"]["count"] == 1
    assert report["acceptance"] == report["server_candidate"] == "unverified"
    assert report["model_pipeline"] == "NOT_RUN"


def test_repository_measurement_rejects_missing_repeats_and_changed_candidate():
    benchmark = _benchmark()
    benchmark["cases"][0]["samples"] = benchmark["cases"][0]["samples"][:1]
    report = perf_gate.summarize_repository_measurement(benchmark, {"sha256": "a"}, {"sha256": "b"})
    assert report["status"] == "incomplete"
    assert "client_candidate_changed" in report["issues"]
    assert "example: repeated_requests_required" in report["issues"]


def test_repository_measurement_rejects_degraded_or_model_assisted_results():
    benchmark = _benchmark()
    benchmark["cases"][0]["reranker"]["used"] = True
    report = perf_gate.summarize_repository_measurement(benchmark, {}, {})
    assert report["status"] == "incomplete"
    assert "example: incomplete_or_degraded_response" in report["issues"]


def test_lexical_requests_can_all_miss_cache_without_claiming_warm_hits():
    benchmark = _benchmark()
    # The lexical endpoint currently returns cache_hit=False on every request.
    benchmark["cases"][0]["samples"][1]["cache_hit"] = False
    report = perf_gate.summarize_repository_measurement(benchmark, {"sha256": "a"}, {"sha256": "a"})
    assert report["status"] == "measured"
    assert report["first_request"]["count"] == 1
    assert report["repeated_requests"]["count"] == 1
    assert report["observed_cache"]["miss"]["count"] == 2
    assert report["observed_cache"]["hit"]["count"] == 0
    assert report["observed_cache"]["hit"]["p50_ms"] is None


def test_incomplete_earlier_sample_is_rejected_even_when_last_page_is_good():
    benchmark = _benchmark()
    benchmark["cases"][0]["samples"][0]["truncated"] = True
    benchmark["cases"][0]["coverage_complete"] = False
    report = perf_gate.summarize_repository_measurement(benchmark, {}, {})
    assert report["status"] == "incomplete"
    assert "example: incomplete_or_degraded_sample" in report["issues"]


def test_unknown_cache_state_is_reported_without_claiming_a_hit():
    benchmark = _benchmark()
    benchmark["cases"][0]["samples"][1].pop("cache_hit")
    report = perf_gate.summarize_repository_measurement(benchmark, {}, {})
    assert report["status"] == "measured"
    assert report["observed_cache"]["unknown"]["count"] == 1
    assert report["observed_cache"]["hit"]["count"] == 0


def test_repository_measurement_only_dispatches_lexical_mode(tmp_path, monkeypatch):
    from tools import benchmark_live_search, release_check

    calls = []
    monkeypatch.setattr(benchmark_live_search, "load_cases", lambda: [{"id": "example"}])
    monkeypatch.setattr(release_check, "candidate_identity", lambda root: {"sha256": "same"})

    def run(**kwargs):
        calls.append(kwargs)
        return _benchmark()

    monkeypatch.setattr(benchmark_live_search, "run", run)
    report = perf_gate.run_repository_measurement(tmp_path, 2, ["example"])
    assert report["status"] == "measured"
    assert len(calls) == 1
    assert calls[0]["modes"] == ("lexical",)
    assert calls[0]["repeats"] == 2
    assert calls[0]["root"] == tmp_path.resolve()
