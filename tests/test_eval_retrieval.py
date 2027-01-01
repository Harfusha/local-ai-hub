import pytest
from tools.model_training.eval_retrieval import RetrievalEvaluator


def test_explicit_relevance_judgments_measure_false_inclusions_and_omissions():
    evaluator = RetrievalEvaluator(top_k=2)
    queries = ["synthetic query"]
    ground_truth = {"synthetic query": "doc_positive_a"}
    candidate_pool = {
        "doc_positive_a": "positive A",
        "doc_negative": "negative",
        "doc_positive_b": "positive B",
    }
    judgments = {
        "synthetic query": {
            "doc_positive_a": True,
            "doc_negative": False,
            "doc_positive_b": True,
        }
    }

    metrics = evaluator.evaluate(
        queries,
        ground_truth,
        candidate_pool,
        lambda _query, _items: ["doc_negative", "doc_positive_a", "doc_positive_b"],
        relevance_judgments=judgments,
    )

    assert metrics.precision_at_k == 0.5
    assert metrics.recall_at_k == 0.5
    assert metrics.false_inclusion_count == 1
    assert metrics.false_omission_count == 1
    assert metrics.judged_queries == 1


@pytest.mark.parametrize(
    "judgments",
    [
        {},
        {"q": {"positive": True}},
        {"q": {"positive": True, "negative": 0}},
    ],
)
def test_explicit_relevance_judgments_reject_missing_or_partial_labels(judgments):
    evaluator = RetrievalEvaluator(top_k=2)
    with pytest.raises(ValueError, match="relevance judgments"):
        evaluator.evaluate(
            ["q"],
            {"q": "positive"},
            {"positive": "yes", "negative": "no"},
            lambda _query, _items: ["positive", "negative"],
            relevance_judgments=judgments,
        )


def test_complete_judgments_are_evaluated_without_single_positive_legacy_map():
    evaluator = RetrievalEvaluator(top_k=2)
    metrics = evaluator.evaluate(
        ["q"],
        {},
        {"positive": "yes", "negative": "no", "missed": "yes"},
        lambda _query, _items: ["negative", "positive", "missed"],
        relevance_judgments={"q": {"positive": True, "negative": False, "missed": True}},
    )

    assert metrics.precision_at_k == 0.5
    assert metrics.recall_at_k == 0.5
    assert metrics.false_inclusion_count == 1
    assert metrics.false_omission_count == 1


def test_legacy_retrieval_metrics_do_not_assume_unjudged_candidates_are_negative():
    evaluator = RetrievalEvaluator(top_k=2)
    metrics = evaluator.evaluate(
        ["q"],
        {"q": "positive"},
        {"positive": "yes", "unjudged": "unknown"},
        lambda _query, _items: ["positive", "unjudged"],
    )

    assert metrics.mrr == 1.0
    assert metrics.precision_at_k is None
    assert metrics.recall_at_k is None
    assert metrics.false_inclusion_count is None
    assert metrics.false_omission_count is None
    assert metrics.judged_queries == 0


def test_retrieval_evaluator_perfect_ranking():
    evaluator = RetrievalEvaluator(top_k=5)

    queries = ["find fibonacci", "find router"]
    ground_truth = {"find fibonacci": "doc_fib", "find router": "doc_route"}
    candidate_pool = {
        "doc_fib": "def fib(): pass",
        "doc_route": "def route(): pass",
        "doc_math": "def math(): pass",
    }

    # Perfect ranker: always puts true doc first
    def perfect_rank_fn(q, items):
        if "fibonacci" in q:
            return ["doc_fib", "doc_math", "doc_route"]
        return ["doc_route", "doc_fib", "doc_math"]

    metrics = evaluator.evaluate(queries, ground_truth, candidate_pool, perfect_rank_fn)

    assert metrics.total_queries == 2
    assert metrics.mrr == 1.0
    assert metrics.hit_at_1 == 1.0
    assert metrics.hit_at_5 == 1.0
    assert metrics.ndcg == 1.0  # 1 / log2(2) = 1.0


def test_retrieval_evaluator_imperfect_ranking():
    evaluator = RetrievalEvaluator(top_k=5)

    queries = ["find fibonacci"]
    ground_truth = {"find fibonacci": "doc_fib"}
    candidate_pool = {
        "doc_math": "def math(): pass",
        "doc_fib": "def fib(): pass",
    }

    # Ranker puts target at 2nd place
    def imperfect_rank_fn(q, items):
        return ["doc_math", "doc_fib"]

    metrics = evaluator.evaluate(queries, ground_truth, candidate_pool, imperfect_rank_fn)

    assert metrics.total_queries == 1
    assert metrics.mrr == 0.5  # 1 / 2 = 0.5
    assert metrics.hit_at_1 == 0.0
    assert metrics.hit_at_5 == 1.0
