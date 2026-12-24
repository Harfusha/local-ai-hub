import json
from pathlib import Path

import pytest
from tools.model_training.reranker_judged import (
    evaluation_identity, judged_candidate_lists, judged_triplets, load_anchored_candidate_lists,
    load_public_candidate_lists, ranking_metrics, split_judged_triplets,
)


def row(q, p, n, group, **kw):
    return {"query": q, "positive": p, "negative": n, "project_id": group,
            "source_id": p, "judgment_id": q + p, "label_source": "human_reviewed", **kw}


def test_model_predictions_excluded_and_existing_rows_untouched():
    original = {"query": "q", "positive": "p", "negative": "n", "metadata": {"model": "old", "pos_score": .9, "neg_score": .1}}
    with pytest.raises(ValueError, match="1 unreviewed/model-predicted rows excluded"):
        judged_triplets([original])
    real = row("q", "p", "n", "a")
    accepted, excluded = judged_triplets([original, real])
    assert accepted == [real] and excluded == 1 and "label_source" not in original


@pytest.mark.parametrize("relation", ["query", "positive", "negative", "project_id", "source_id"])
def test_group_split_rejects_leakage_across_explicit_splits(relation):
    a = row("q", "p", "n", "project-a", split="train")
    b = row("x", "y", "z", "project-b", split="test")
    b[relation] = a[relation]
    with pytest.raises(ValueError, match="disjoint|spans train"):
        split_judged_triplets([a, b], seed=2)


def test_transitive_grouping_deterministic_and_rankings_use_actual_candidates():
    a = row("question", "p", "n1", "project-a")
    b = row("question", "p", "n2", "project-a")
    c = row("other", "n2", "n3", "project-b")
    d = row("separate", "d1", "d2", "project-c")
    train, heldout = split_judged_triplets([a, b, c, d], seed=4)
    assert (a in train) == (b in train) == (c in train)
    assert (a in train) != (d in train)
    assert (train, heldout) == split_judged_triplets([a, b, c, d], seed=4)
    cases = judged_candidate_lists([a, b, c])
    assert len(cases) == 1 and {c["text"] for c in cases[0]["candidates"]} == {"p", "n1", "n2"}
    metrics = ranking_metrics(cases, lambda pairs: [2 if doc == "n1" else 1 if doc == "p" else 0 for _, doc in pairs])
    assert metrics["mrr"] == .5 and metrics["hit_at_1"] == 0 and metrics["hit_at_3"] == 1 and metrics["recall_at_3"] == 1
    assert evaluation_identity(train, heldout, cases) != evaluation_identity(heldout, train, cases)


def test_source_anchored_requires_explicit_independent_provenance():
    a = row("q", "p", "n", "project", label_source="source_anchored")
    with pytest.raises(ValueError, match="requires label_reference"):
        judged_triplets([a])


def test_separate_candidate_lists_and_public_exclusion(tmp_path: Path):
    path = tmp_path / "holdout.json"
    docs = [{"document_id": str(i), "text": f"doc {i}", "group_id": "holdout-project", "source_sha256": f"hash{i}"} for i in range(3)]
    raw = {"schema": "embedding_retrieval_dataset.v1", "dataset_role": "holdout", "held_out": True,
           "provenance": {"label_source": "source_anchored", "label_reference": "exact source"},
           "documents": docs, "cases": [{"case_id": "case", "text": "real query", "query_group_id": "query-group",
           "candidate_document_ids": ["0", "1", "2"], "relevant_document_ids": ["0", "1"],
           "judged_negative_document_ids": ["2"]}]}
    path.write_text(json.dumps(raw), encoding="utf-8")
    train = [row("unseen", "train-pos", "train-neg", "train-project")]
    cases, triplets = load_anchored_candidate_lists(path, train, "holdout")
    assert len(cases) == 1 and len(triplets) == 2
    assert ranking_metrics(cases, lambda pairs: [2 if doc == "doc 2" else 1 for _, doc in pairs])["recall_at_3"] == 1
    with pytest.raises(ValueError, match="leaks"):
        load_anchored_candidate_lists(path, train + triplets, "holdout")
    public = tmp_path / "public.json"
    public.write_text(json.dumps({"dataset_revision": "public-rev", "partition_sha256": {"qrels": "a" * 64}, "cases": cases}), encoding="utf-8")
    assert load_public_candidate_lists(public, train) == cases
    with pytest.raises(ValueError, match="overlaps"):
        load_public_candidate_lists(public, train + triplets)


def test_conflicting_training_labels_rejected():
    with pytest.raises(ValueError, match="Conflicting independent labels"):
        judged_triplets([row("q", "doc-one", "doc-two", "p"), row("q", "doc-two", "doc-three", "p")])


@pytest.mark.parametrize("defect", ["missing", "unjudged", "overlap", "duplicate", "unknown_id", "unjudged_conflict"])
def test_anchored_loader_cannot_make_pairs_from_implicit_negatives(tmp_path, defect):
    case = {"case_id": "case", "text": "synthetic query", "query_group_id": "family",
            "candidate_document_ids": ["p", "n", "u"], "relevant_document_ids": ["p"],
            "judged_negative_document_ids": ["n", "u"]}
    if defect == "missing":
        case.pop("judged_negative_document_ids")
    elif defect == "unjudged":
        case["judged_negative_document_ids"] = ["n"]
        case["unjudged_document_ids"] = ["u"]
    elif defect == "overlap":
        case["judged_negative_document_ids"] = ["n", "u", "p"]
    elif defect == "duplicate":
        case["judged_negative_document_ids"] = ["n", "n", "u"]
    elif defect == "unknown_id":
        case["judged_negative_document_ids"] = ["n", "unknown"]
    else:
        case["unjudged_document_ids"] = ["u"]
    raw = {"schema": "embedding_retrieval_dataset.v1", "dataset_role": "holdout", "held_out": True,
           "provenance": {"label_source": "human_reviewed", "label_reference": "synthetic fixture"},
           "documents": [{"document_id": i, "text": f"doc {i}", "group_id": "holdout-project",
                          "source_sha256": f"hash{i}"} for i in ("p", "n", "u")], "cases": [case]}
    path = tmp_path / "holdout.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="judg"):
        load_anchored_candidate_lists(path, [], "holdout")


@pytest.mark.parametrize("unknown", [None, "unknown", 0, 1])
def test_ranking_metrics_requires_explicit_boolean_relevance_before_scoring(unknown):
    case = {"query_id": "synthetic-q", "query": "synthetic query", "candidates": [
        {"id": "p", "text": "known relevant", "relevant": True},
        {"id": "n", "text": "known negative", "relevant": False},
        {"id": "u", "text": "unknown", "relevant": unknown},
    ]}
    valid = {**case, "query_id": "valid", "candidates": [
        {**candidate, "relevant": False} if candidate["id"] == "u" else candidate
        for candidate in case["candidates"]]}
    with pytest.raises(ValueError, match="judg"):
        ranking_metrics([valid, case], lambda _: pytest.fail("must reject unknown labels before any model scoring"))
