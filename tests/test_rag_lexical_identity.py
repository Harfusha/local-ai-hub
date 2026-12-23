import time

import pytest

from local_ai_hub.search_modes import run_rag_search_with_fallback
from local_ai_hub.rag import RAGStore


def test_lexical_search_never_resolves_embedding_identity(tmp_path, monkeypatch):
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})

    def unexpected(*args, **kwargs):
        raise AssertionError("lexical search accessed an embedding route or identity")

    for name in (
        "_embedding_retrieval_route",
        "_embedding_space_cache_identity_known",
        "_embedding_space_id",
        "_embedding_dimension_cache_identity",
    ):
        monkeypatch.setattr(store, name, unexpected)

    calls = []

    def search(*args, **kwargs):
        calls.append(kwargs)
        return {"success": True, "results": [{"path": "example.py", "text": "needle"}]}

    monkeypatch.setattr(store, "_search_uncached", search)
    first = store.search("needle", workspace="ws", lexical_only=True, use_reranker=False)
    second = store.search("needle", workspace="ws", lexical_only=True, use_reranker=False)
    assert first["results"] == second["results"]
    assert second["search_cache"]["hit"] is True
    assert len(calls) == 1
    assert calls[0]["lexical_only"] is True


def test_explicit_lexical_search_reports_its_actual_mode(tmp_path, monkeypatch):
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})

    def unexpected(*args, **kwargs):
        raise AssertionError("embedding route accessed")

    monkeypatch.setattr(store, "_embedding_retrieval_route", unexpected)
    monkeypatch.setattr(store, "_embedding_space_cache_identity_known", unexpected)
    monkeypatch.setattr(store, "_embedding_space_id", unexpected)
    monkeypatch.setattr(store, "_embedding_dimension_cache_identity", unexpected)
    monkeypatch.setattr(store, "_search_fts_candidates", lambda *a, **kw: {
        "status": "MATCHES_FOUND",
        "candidates": [{"path": "example.py", "chunk_no": 0, "text": "needle"}],
    })
    result = store.search("needle", workspace="ws", lexical_only=True, use_reranker=False)
    assert result["results"][0]["text"] == "needle"
    assert result["retrieval_mode"] == "lexical"
    assert result["degraded"] is False
    assert "embedding_error_code" not in result

@pytest.mark.parametrize("reason", [
    "embedding_identity_unavailable",
    "embedding_space_mismatch",
    "query_embedding_qualification_changed",
    "document_embedding_qualification_changed",
])
def test_settled_semantic_identity_failure_uses_lexical_results(reason):
    calls = []

    def search(query, **options):
        calls.append(options)
        if options.get("semantic_only"):
            return {"success": False, "degraded": True, "fallback": reason,
                    "reindex_required": True}
        return {"success": True, "retrieval_mode": "lexical",
                "results": [{"path": "example.py"}]}

    result = run_rag_search_with_fallback(
        search, "needle", {"semantic_only": True}, time.perf_counter() + 10,
    )
    assert result["results"][0]["path"] == "example.py"
    assert result["semantic_fallback"] == reason
    assert result["degraded"] is True
    assert result["reindex_required"] is True
    assert len(calls) == 2 and calls[1]["lexical_only"] is True


def test_unknown_semantic_outcome_never_starts_lexical_fallback():
    calls = []

    def search(query, **options):
        calls.append(options)
        return {"success": False, "degraded": True, "outcome_unknown": True,
                "fallback": "embedding_space_mismatch"}

    result = run_rag_search_with_fallback(
        search, "needle", {"semantic_only": True}, time.perf_counter() + 10,
    )
    assert result["outcome_unknown"] is True
    assert len(calls) == 1
