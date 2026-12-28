import math

import numpy as np
import pytest

from test_rag_quality_contract import _insert_vectors, _store


@pytest.mark.parametrize("rows", [
    [{"index": -1, "score": 1.0}, {"index": 0, "score": 0.5}],
    [{"index": 0, "score": math.nan}, {"index": 1, "score": 0.5}],
    [{"index": 0, "score": 1.0}, {"index": 0, "score": 0.5}],
    [],
])
def test_search_rejects_invalid_reranker_rows(tmp_path, rows):
    store = _store(tmp_path)
    workspace = "invalid-reranker-rows"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32))
    store.config["features"]["reranker"] = True

    class InvalidReranker:
        device = "cpu"

        def rerank(self, *_args, **_kwargs):
            return {"success": True, "results": rows}

    store.reranker = InvalidReranker()
    result = store.search("fixture", workspace=workspace, top_k=2, semantic_only=True)
    assert result["reranked"] is False, result
    assert "reranker" in result["fallbacks"]
