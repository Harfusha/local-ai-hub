from test_rag_quality_contract import _store


def test_stopped_search_retains_measured_execution(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "_search_uncached", lambda *_a, **_kw: {
        "success": False, "outcome_unknown": True, "cleanup_unconfirmed": True,
        "results": [],
    })
    result = store.search("fixture", workspace="fixture", lexical_only=True, use_reranker=False)
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retrieval_execution"] == {
        "scope": "uncached_retrieval", "computations": 1,
        "retry_count": 0, "retry_count_measured": True,
    }
