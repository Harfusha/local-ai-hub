from __future__ import annotations

import math

import pytest

from tools import qualify_embedding_retrieval as qualification


def test_file_judgments_match_collapsed_rankings_with_distinct_chunk_ids():
    dataset = {
        "label_scope": "file",
        "documents": [
            {"document_id": "chunk-a-0", "path": "src/a.py"},
            {"document_id": "chunk-a-1", "path": "src/a.py"},
            {"document_id": "chunk-b-0", "path": "src/b.py"},
            {"document_id": "chunk-b-1", "path": "src/b.py"},
            {"document_id": "chunk-c-0", "path": "src/c.py"},
        ],
        "cases": [{
            "case_id": "query", "language": "en", "negative": False,
            "expected_paths": ["src/b.py"],
            "judged_negative_paths": ["src/a.py", "src/c.py"],
        }],
    }
    ranked = {"query": ["chunk-a-1", "chunk-a-0", "chunk-b-1", "chunk-c-0", "chunk-b-0"]}
    metrics, languages = qualification._dataset_metrics(dataset, ranked)
    assert metrics["mrr"] == 0.5
    assert metrics["ndcg_at_10"] == pytest.approx(1 / math.log2(3))
    assert languages == {"en": metrics}


def test_unjudged_file_is_not_a_negative_or_full_relevance():
    dataset = {
        "label_scope": "file",
        "documents": [
            {"document_id": "chunk-a", "path": "a"},
            {"document_id": "chunk-b", "path": "b"},
            {"document_id": "chunk-c", "path": "c"},
        ],
        "cases": [{
            "case_id": "query", "language": "cs", "negative": False,
            "expected_paths": ["b"], "judged_negative_paths": ["a"],
            "unjudged_paths": ["c"],
        }],
    }
    metrics, languages = qualification._dataset_metrics(dataset, {"query": ["chunk-c", "chunk-b", "chunk-a"]})
    assert metrics == {"known_recall_at_5": 1, "known_recall_at_10": 1, "known_mrr": 0.5}
    assert languages == {"cs": metrics}
