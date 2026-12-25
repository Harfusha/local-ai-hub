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
def test_reranker_full_distinct_permutation_does_not_capture_unbound_content(top_k):
    assert _capture(DOCS, _rows(1, 0, 2), top_k) == []


@pytest.mark.parametrize("enabled", [True, False])
def test_low_level_rerank_preserves_top_k_without_any_content_capture(enabled):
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
    assert score_calls == [2]
    assert captured == []
