from test_rag_quality_contract import _store


def test_stopped_search_retains_measured_execution(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_search_uncached", lambda *_a, **_kw: {
        "success": False, "outcome_unknown": True, "cleanup_unconfirmed": True,
        "results": [],
    })
    result = store.search("fixture", workspace="fixture", lexical_only=True)
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retrieval_execution"] == {
        "scope": "uncached_retrieval", "computations": 1,
        "retry_count": 0, "retry_count_measured": True,
    }


def test_fts_deadline_is_terminal_structured_result_without_retry(tmp_path, monkeypatch):
    from local_ai_hub.rag_search import RAGFTSDeadlineExceeded
    from local_ai_hub.search_modes import run_rag_search_with_fallback
    import time

    store = _store(tmp_path)
    calls = []

    def interrupted(*args, **kwargs):
        calls.append(True)
        raise RAGFTSDeadlineExceeded("RAG FTS5 search exceeded its budget")

    monkeypatch.setattr(store, "_search_uncached", interrupted)
    result = run_rag_search_with_fallback(
        store.search, "fixture", {"workspace": "fixture"}, time.perf_counter() + 5,
    )
    assert calls == [True]
    assert result["success"] is False
    assert result["timed_out"] is True
    assert result["error_code"] == "deadline_exceeded"
    assert result["component_status"]["stopped_at"] == "fts5"
