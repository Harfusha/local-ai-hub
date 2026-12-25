"""Teacher ranking observations are not independently judged triplets."""
from types import SimpleNamespace

import pytest

from local_ai_hub.reranker import Reranker


DOCS = [
    "def verify_token(token): return token.signature_valid and not token.expired",
    "def allow_session(token): return verify_token(token)",
    "def format_invoice(total): return f'{total:.2f}'",
]
QUERY = "Which functions validate a user token?"


def _capture(docs, ranked, top_k):
    captured = []
    output = {"success": True, "results": ranked}
    worker = SimpleNamespace(
        model_name="synthetic-teacher", active_backend="fixture", active_device="fixture",
        _fallback_reason=None, _ensure_model=lambda **_: True,
        _execution_identity=lambda: {"fixture": True},
        _rerank_uncached=lambda *_args, **_kwargs: output,
        flight_group=SimpleNamespace(do=lambda _key, fn, **_kwargs: (fn(), False)),
        training_collector=SimpleNamespace(enabled=True, content_allowed=lambda: True, observe_metadata=lambda _: None,
            record_retrieval_triplet=lambda **kwargs: captured.append(kwargs)),
    )
    result = Reranker._rerank_without_admission(worker, QUERY, docs, top_k=top_k)
    assert result["success"] is True and result["results"] == ranked
    return captured


def _rows(*indices):
    return [{"index": index, "score": 0.99 - offset * 0.02} for offset, index in enumerate(indices)]


@pytest.mark.parametrize("ranked,top_k", [
    (_rows(0, 1), 2),  # Both are genuinely relevant, the actual distractor was omitted.
    (_rows(0, 2), None),  # Unexpected incomplete output, not merely configured top_k.
    (_rows(0, 0, 2), None),
    (_rows(0, 3, 2), None),
    (_rows(0, -1, 2), None),
    (_rows(0, True, 2), None),
    (_rows(0, "1", 2), None),
    (_rows(0, 1.0, 2), None),
])
def test_reranker_does_not_capture_truncated_or_ambiguous_teacher_pairs(ranked, top_k):
    assert _capture(DOCS, ranked, top_k) == []


def test_reranker_does_not_capture_duplicate_candidate_content():
    assert _capture([DOCS[0], DOCS[0], DOCS[2]], _rows(0, 1, 2), None) == []


def test_reranker_tied_candidate_scores_do_not_create_teacher_preference():
    ranked = [{"index": i, "score": 0.5} for i in range(len(DOCS))]
    assert _capture(DOCS, ranked, None) == []


@pytest.mark.parametrize("top_k", [None, 3, 10])
def test_reranker_full_distinct_permutation_captures_only_teacher_observation(top_k):
    ranked = _rows(1, 0, 2)
    captured = _capture(DOCS, ranked, top_k)
    assert len(captured) == 1
    sample = captured[0]
    assert sample["query"] == QUERY and sample["positive"] == DOCS[1] and sample["negative"] == DOCS[2]
    metadata = sample["metadata"]
    assert metadata["model"] == "synthetic-teacher"
    assert metadata["pos_score"] == ranked[0]["score"] and metadata["neg_score"] == ranked[-1]["score"]
    assert metadata["label_source"] == "teacher_ranked"
    assert metadata["independent_ground_truth"] is False
    assert metadata["candidate_count"] == 3 and metadata["full_ranking"] is True


@pytest.mark.parametrize("enabled", [True, False])
def test_top_k_capture_uses_already_scored_full_ranking_without_exposing_tail(enabled):
    ranked = _rows(1, 0, 2)
    captured = []
    score_calls = []

    def score(*_args, top_k, **_kwargs):
        score_calls.append(top_k)
        # The real scoring implementation has already ranked all candidates.
        return {"success": True, "results": ranked if top_k is None else ranked[:top_k]}

    worker = SimpleNamespace(
        model_name="synthetic-teacher", active_backend="fixture", active_device="fixture",
        _fallback_reason=None, _ensure_model=lambda **_: True,
        _execution_identity=lambda: {"fixture": True},
        _rerank_uncached=score,
        flight_group=SimpleNamespace(do=lambda _key, fn, **_kwargs: (fn(), False)),
        training_collector=SimpleNamespace(enabled=enabled, content_allowed=lambda: enabled, observe_metadata=lambda _: None,
            record_retrieval_triplet=lambda **kwargs: captured.append(kwargs)),
    )
    result = Reranker._rerank_without_admission(worker, QUERY, DOCS, top_k=2)
    assert result["results"] == ranked[:2]
    assert score_calls == [None if enabled else 2]
    assert len(captured) == int(enabled)
    if enabled:
        assert captured[0]["negative"] == DOCS[2]
        assert captured[0]["metadata"]["label_source"] == "teacher_ranked"
        assert captured[0]["metadata"]["independent_ground_truth"] is False
