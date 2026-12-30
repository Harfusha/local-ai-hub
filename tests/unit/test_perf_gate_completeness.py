from tools import benchmark_live_search, perf_gate, release_check


def _case():
    return {
        "case_id": "example", "search_mode": "lexical", "result_source": "lexical",
        "success": True, "quality": {"recall_at_k": 1.0},
        "samples": [
            {"success": True, "http_status": 200, "latency_ms": 1.0},
            {"success": True, "http_status": 200, "latency_ms": 1.0},
        ],
    }


def test_sample_reranker_invalidates_measurement():
    case = _case()
    case["samples"][0]["reranker_used"] = True
    report = perf_gate.summarize_repository_measurement({"cases": [case]}, {}, {})
    assert report["status"] == "incomplete"


def test_requested_repeats_are_required(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark_live_search, "load_cases", lambda: [{"id": "example"}])
    monkeypatch.setattr(benchmark_live_search, "run", lambda **kwargs: {"cases": [_case()]})
    monkeypatch.setattr(release_check, "candidate_identity", lambda root: {})
    report = perf_gate.run_repository_measurement(tmp_path, 3, ["example"])
    assert report["status"] == "incomplete"
    assert "requested_cases_or_repeats_missing" in report["issues"]
