import numpy as np
import pytest

from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
from test_rag_quality_contract import _insert_vectors, _store


@pytest.mark.parametrize("raised", [False, True])
def test_search_preserves_uncertain_reranker_cleanup(tmp_path, raised):
    store = _store(tmp_path)
    workspace = "uncertain-reranker"
    _insert_vectors(store, workspace, np.asarray([[1.0, 0.0]], dtype=np.float32))
    store.config["features"]["reranker"] = True

    class UnsettledReranker:
        device = "cpu"

        def rerank(self, *_args, **_kwargs):
            outcome = {
                "success": False,
                "outcome_unknown": True,
                "cleanup_unconfirmed": True,
                "results": [],
            }
            if raised:
                raise AuxiliaryAdmissionError(outcome)
            return outcome

    store.reranker = UnsettledReranker()
    result = store.search("fixture", workspace=workspace, top_k=1, semantic_only=True)
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["cleanup_unconfirmed"] is True
    assert result["results"] == []
    assert result["retryable"] is False
