from test_rag_quality_contract import _insert_vectors, _store
import numpy as np


def test_managed_search_rejects_results_after_query_route_changes(tmp_path, monkeypatch):
    from local_ai_hub import rag_structural_retrieval

    store = _store(tmp_path)
    workspace = "route-change"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0]], dtype=np.float32))
    store._managed_structural_identity = {"fixture": True}
    store._managed_question_variants_override = False
    monkeypatch.setattr(rag_structural_retrieval, "managed_query", lambda _store, query, **_: query)
    routes = iter([{"model": "old"}, {"model": "new"}])
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_a, **_kw: next(routes))
    monkeypatch.setattr(store, "_qualified_document_routes_for_query", lambda *_a, **_kw: ((), "same", False))
    monkeypatch.setattr(store, "_workspace_chunker_index_is_current", lambda *_a: True)
    monkeypatch.setattr(store, "_search_uncached", lambda *_a, **_kw: {
        "success": True, "results": [{"path": "source.py", "text": "fixture"}],
    })
    result = store.search("fixture", workspace=workspace, use_reranker=False)
    assert result["success"] is False, result
    assert result["results"] == []
    assert result["fully_indexed"] is False
    assert result["error_code"] == "structural_route_evidence_changed"
