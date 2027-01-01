from __future__ import annotations

from copy import deepcopy
from unittest.mock import patch

import pytest

from local_ai_hub import embedding_retrieval_eval


def _fixture():
    documents = [
        {"document_id": "doc-z"},
        {"document_id": "doc-a"},
        {"document_id": "doc-m"},
    ]
    document_vectors = [[1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]]
    cases = [
        {
            "case_id": "query-en",
            "language": "en",
            "relevant_document_ids": ["doc-a"],
            "judged_negative_document_ids": ["doc-z", "doc-m"],
        },
        {
            "case_id": "query-cs",
            "language": "cs",
            "relevant_document_ids": ["doc-z"],
            "judged_negative_document_ids": ["doc-a", "doc-m"],
        },
    ]
    query_vectors = {"query-en": [1.0, 1.0], "query-cs": [1.0, -1.0]}
    return documents, document_vectors, cases, query_vectors


def test_evaluate_vectors_matches_public_ranker_with_ties_and_preserves_inputs():
    documents, document_vectors, cases, query_vectors = _fixture()
    original = deepcopy((documents, document_vectors, cases, query_vectors))
    expected = {
        case["case_id"]: [
            document_id
            for _, document_id in embedding_retrieval_eval.rank_embedding_vectors(
                query_vectors[case["case_id"]], documents, document_vectors
            )
        ]
        for case in cases
    }

    result = embedding_retrieval_eval.evaluate_retrieval_vectors(
        documents, document_vectors, cases, query_vectors, full_relevance=True
    )

    assert result["ranked_document_ids"] == expected
    assert expected["query-en"][:2] == ["doc-a", "doc-z"]
    assert expected["query-cs"][1:] == ["doc-a", "doc-m"]
    assert (documents, document_vectors, cases, query_vectors) == original


@pytest.mark.parametrize(
    ("documents", "document_vectors", "query_vectors"),
    [
        pytest.param(None, [[1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]],
                     {"query-en": [0.0, 0.0], "query-cs": [1.0, -1.0]}, id="zero-query"),
        pytest.param(None, [[0.0, 0.0], [0.0, 1.0], [-1.0, 0.0]],
                     {"query-en": [1.0, 1.0], "query-cs": [1.0, -1.0]}, id="zero-document"),
        pytest.param(None, [[1.0, 0.0], [0.0, 1.0], [float("inf"), 0.0]],
                     {"query-en": [1.0, 1.0], "query-cs": [1.0, -1.0]}, id="nonfinite-document"),
        pytest.param(None, [[1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]],
                     {"query-en": [1.0, 1.0], "query-cs": [float("nan"), 1.0]}, id="invalid-second-query"),
        pytest.param(None, [[1.0, 0.0], [0.0, 1.0], [-1.0]],
                     {"query-en": [1.0, 1.0], "query-cs": [1.0, -1.0]}, id="mixed-dimensions"),
        pytest.param(
            [{"document_id": "duplicate"}, {"document_id": "duplicate"}, {"document_id": "doc-m"}],
            [[1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]],
            {"query-en": [1.0, 1.0], "query-cs": [1.0, -1.0]},
            id="duplicate-document-ids",
        ),
    ],
)
def test_evaluate_vectors_rejects_invalid_vectors_and_document_identity(
    documents, document_vectors, query_vectors
):
    base_documents, _, cases, _ = _fixture()
    if documents is None:
        documents = base_documents
    with pytest.raises(ValueError):
        embedding_retrieval_eval.evaluate_retrieval_vectors(
            documents, document_vectors, cases, query_vectors, full_relevance=True
        )


def test_evaluate_vectors_computes_each_norm_once_across_queries():
    documents, document_vectors, cases, query_vectors = _fixture()
    original_hypot = embedding_retrieval_eval.math.hypot

    with patch.object(embedding_retrieval_eval.math, "hypot", wraps=original_hypot) as hypot:
        embedding_retrieval_eval.evaluate_retrieval_vectors(
            documents, document_vectors, cases, query_vectors, full_relevance=True
        )

    assert hypot.call_count == len(documents) + len(query_vectors)
