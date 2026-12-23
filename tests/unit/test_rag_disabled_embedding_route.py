import pytest

from local_ai_hub.rag import RAGStore


@pytest.mark.parametrize("features,models", [
    ({"rag": True, "local_models": False}, {}),
    ({"rag": True}, {"embedding": "bad\0model"}),
])
def test_disabled_embedding_route_never_dispatches_and_keeps_lexical_search(tmp_path, features, models):
    root = tmp_path / "project"
    root.mkdir()

    calls = []

    class Services:
        def embed(self, *args, **kwargs):
            calls.append((args, kwargs))
            raise AssertionError("disabled local models must not be called")

    rag = RAGStore({"server": {"state_dir": str(tmp_path / "state")},
                    "features": features, "models": models}, Services())
    workspace = rag.workspace_id(str(root))
    ingested = rag.ingest_document(root=str(root), workspace=workspace,
                                   content="Saffron telescope calibration reference.", title="Reference")
    assert ingested["success"], ingested
    result = rag.search("Saffron telescope", workspace=workspace, use_reranker=False)
    assert result["results"] and result["degraded"] is True
    assert result["embedding_error_code"] == "embedding_route_unavailable"
    semantic = rag.search("Saffron telescope", workspace=workspace, semantic_only=True, use_reranker=False)
    assert semantic["results"] == [] and semantic["degraded"] is True
    lexical = rag.search("Saffron telescope", workspace=workspace, lexical_only=True, use_reranker=False)
    assert lexical["results"] and lexical["degraded"] is False
    assert calls == []
