from unittest.mock import patch

import pytest

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.request_budget import BudgetExceededError
from local_ai_hub.rag import RAGStore


def test_cancelled_candidate_load_preserves_candidate_for_next_request():
    model = EmbeddingModel.__new__(EmbeddingModel)
    model._st_candidates = None
    model._st_candidate_index = -1
    model._candidate_specs = lambda **kwargs: [("sentence-transformers", "cuda")]
    with patch("local_ai_hub.embeddings._limit_embedding_cpu_threads",
               side_effect=BudgetExceededError("cancelled")):
        with pytest.raises(BudgetExceededError, match="cancelled"):
            model._load_candidate(0)
    assert model._st_candidates is None
    assert model._st_candidate_index == -1


@pytest.mark.parametrize("reason,preempted", [("cancelled", True), ("deadline", False)])
def test_rag_preserves_budget_failure_and_yields_only_on_preemption(tmp_path, reason, preempted):
    stopped = False

    class CancelledEmbedding:
        def embed(self, *_args, **_kwargs):
            nonlocal stopped
            stopped = preempted
            raise BudgetExceededError(reason)

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "guide.md").write_text("A document for embedding. " * 30, encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=CancelledEmbedding(),
    )
    result = store.index(str(repo), should_yield=lambda: stopped)
    if preempted:
        assert result["preempted"] is True
        assert result["processed_paths"] == []
    else:
        assert result["error_code"] == "execution_budget_exceeded"
