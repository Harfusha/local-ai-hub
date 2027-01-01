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


def test_content_type_metrics_are_explicit_and_preserve_aggregate():
    cases = [
        {"case_id": "code", "language": "en", "content_type": "code",
         "relevant_document_ids": ["p"], "judged_negative_document_ids": ["n"]},
        {"case_id": "text", "language": "cs", "content_type": "text",
         "relevant_document_ids": ["p"], "judged_negative_document_ids": ["n"]},
    ]
    documents = [{"document_id": "p"}, {"document_id": "n"}]
    result = evaluate_retrieval_vectors(documents, [[1.0, 0.0], [0.0, 1.0]], cases,
                                        {"code": [1.0, 0.0], "text": [0.0, 1.0]})
    strata = result["retrieval_metrics_by_query_content_type"]
    assert strata["code"]["mrr"] == 1.0
    assert strata["text"]["mrr"] == 0.5
    assert result["retrieval_metrics"]["mrr"] == 0.75
    assert set(result["retrieval_metrics_by_query_language"]) == {"cs", "en"}
    del cases[0]["content_type"]
    with pytest.raises(ValueError, match="content types"):
        evaluate_retrieval_vectors(documents, [[1.0, 0.0], [0.0, 1.0]], cases,
                                   {"code": [1.0, 0.0], "text": [0.0, 1.0]})


def test_v2_holdout_requires_code_and_text_in_each_language():
    import json
    from local_ai_hub.embedding_retrieval_eval import parse_heldout_retrieval_dataset

    documents = [{"document_id": f"{lang}-{i}", "text": f"document {lang} {i}", "language": lang}
                 for lang in ("cs", "en") for i in range(20)]
    ids = [row["document_id"] for row in documents]
    cases = [{"case_id": f"{lang}-{i}", "text": f"query {lang} {i}", "language": lang,
              "content_type": "code" if i % 2 else "text", "relevant_document_ids": [ids[0]],
              "judged_negative_document_ids": ids[1:]}
             for lang in ("cs", "en") for i in range(20)]
    dataset = {"schema": "embedding_retrieval_dataset.v2", "held_out": True, "operator_id": "fixture",
               "dataset_role": "holdout", "label_scope": "document", "documents": documents, "cases": cases}
    raw = json.dumps(dataset).encode()
    assert parse_heldout_retrieval_dataset(raw)[0] == dataset
    for row in cases:
        if row["language"] == "cs":
            row["content_type"] = "text"
    with pytest.raises(ValueError, match="cover code and text"):
        parse_heldout_retrieval_dataset(json.dumps(dataset).encode())
    cases[0]["content_type"] = "unknown"
    with pytest.raises(ValueError, match="content type"):
        parse_heldout_retrieval_dataset(json.dumps(dataset).encode())
