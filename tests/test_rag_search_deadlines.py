import threading
import time

import pytest

from local_ai_hub.search_modes import rag_search_deadlines, run_rag_search_with_fallback


def test_semantic_deadline_leaves_time_for_lexical_fallback():
    semantic, total = rag_search_deadlines(100.0, 30.0)
    assert semantic == 125.0
    assert total == 130.0
    assert rag_search_deadlines(100.0, 1.0) == (100.8, 101.0)


def test_timed_out_semantic_search_uses_remaining_budget():
    calls = []

    def search(query, **options):
        calls.append(options)
        if options.get("semantic_only"):
            return {"success": False, "degraded": True, "timed_out": True, "fallback": "deadline_exceeded"}
        return {"success": True, "results": [{"path": "example.py"}]}

    semantic, total = rag_search_deadlines(time.perf_counter(), 30.0)
    result = run_rag_search_with_fallback(search, "query", {"semantic_only": True, "deadline": semantic}, total)
    assert result["semantic_fallback_used"] is True
    assert result["semantic_fallback"] == "deadline_exceeded"
    assert calls[0]["deadline"] == semantic
    assert calls[1]["deadline"] == total
    assert calls[1]["lexical_only"] is True
    assert calls[1]["use_reranker"] is False


@pytest.mark.parametrize("flag", ["outcome_unknown", "in_progress", "cancelled", "cleanup_unconfirmed"])
def test_uncertain_semantic_search_is_never_repeated(flag):
    calls = []
    value = {"success": False, "degraded": True, "fallback": "deadline_exceeded", flag: True}

    def search(query, **options):
        calls.append(options)
        return value

    assert run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10) is value
    assert len(calls) == 1


def test_cancelled_search_does_not_start_lexical_fallback():
    cancel = threading.Event()
    calls = []

    def search(query, **options):
        calls.append(options)
        cancel.set()
        return {"success": True, "fallback": "embedding_backend"}

    run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10, cancel)
    assert len(calls) == 1

@pytest.mark.parametrize("state", [{"waiting": True}, {"state": "queued"}, {"state": "running"}])
def test_waiting_semantic_result_never_starts_lexical(state):
    calls = []

    def search(query, **options):
        calls.append(options)
        return {"success": True, "fallback": "embedding_backend", **state}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    assert result["success"] is False
    assert len(calls) == 1


def test_cancellation_before_dispatch_runs_no_search():
    cancel = threading.Event()
    cancel.set()
    result = run_rag_search_with_fallback(lambda *_a, **_kw: pytest.fail("unexpected search"),
                                          "query", {}, time.perf_counter() + 10, cancel)
    assert result["cancelled"] is True


def test_lexical_unknown_outcome_is_preserved():
    def search(query, **options):
        if options.get("lexical_only"):
            return {"success": True, "outcome_unknown": True, "results": [{"path": "partial"}]}
        return {"success": True, "fallback": "embedding_backend"}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    assert result["outcome_unknown"] is True
    assert result["success"] is False
    assert "semantic_fallback_used" not in result
