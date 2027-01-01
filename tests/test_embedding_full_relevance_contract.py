import math

import pytest

from local_ai_hub.embedding_retrieval_eval import (
    evaluate_retrieval_vectors,
    retrieval_metrics,
    retrieval_metrics_by_language,
)


def case(**labels):
    return {"case_id": "q", "language": "en", "relevant_document_ids": ["positive"], **labels}


def test_unjudged_ranked_document_cannot_produce_full_metrics():
    cases = [case(judged_negative_document_ids=["negative"])]
    ranked = {"q": ["unjudged", "positive", "negative"]}
    expected = {"known_recall_at_5": 1.0, "known_recall_at_10": 1.0, "known_mrr": 0.5}
    assert retrieval_metrics(cases, ranked, full_relevance=True) == expected
    assert retrieval_metrics_by_language(cases, ranked, full_relevance=True) == {"en": expected}
    documents = [{"document_id": name} for name in ranked["q"]]
    result = evaluate_retrieval_vectors(documents, [[1.0, 0.0], [0.8, 0.6], [0.0, 1.0]],
                                        cases, {"q": [1.0, 0.0]})
    assert result["ranked_document_ids"] == ranked
    assert result["retrieval_metrics"] == expected
    assert result["retrieval_judgment_scope"] == "known_positive_only"


def test_exhaustive_disjoint_labels_allow_full_metrics_only_when_requested():
    cases = [case(judged_negative_document_ids=["negative"])]
    ranked = {"q": ["negative", "positive"]}
    full = retrieval_metrics(cases, ranked, full_relevance=True)
    assert full["mrr"] == 0.5
    assert full["ndcg_at_10"] == pytest.approx(1 / math.log2(3))
    known = retrieval_metrics(cases, ranked, full_relevance=False)
    assert set(known) == {"known_recall_at_5", "known_recall_at_10", "known_mrr"}


@pytest.mark.parametrize("labels", [
    {},
    {"judged_negative_document_ids": ["negative", "positive"]},
    {"judged_negative_document_ids": ["negative", "negative"]},
    {"judged_negative_document_ids": ["negative"], "unjudged_document_ids": ["other"]},
])
def test_incomplete_or_conflicting_labels_do_not_claim_full_relevance(labels):
    metrics = retrieval_metrics([case(**labels)], {"q": ["positive", "negative"]}, full_relevance=True)
    assert set(metrics) == {"known_recall_at_5", "known_recall_at_10", "known_mrr"}
