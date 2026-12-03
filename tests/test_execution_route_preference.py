"""Route preferences only rank already qualified, comparable executions."""
from copy import deepcopy

import pytest

from local_ai_hub.planner import demonstrated_quality_advantage, rank_qualified_routes


def route(model, *, grounded=1.0, latency=100, cases=200):
    return {"model": model, "p95_total_ms": latency, "case_count": cases,
            "dataset_hash": "same-heldout-corpus", "suite_version": "v1",
            "task_kind": "semantic_analysis", "purpose": "scoped_explanation",
            "language": "en", "domain": "code", "modality": "text",
            "quality_metrics": {"grounded_rate": grounded, "schema_pass_rate": 1.0,
                                "abstention_accuracy": 1.0, "hallucinated_path_rate": 0.0,
                                "false_positive_rate": 0.0}}


def test_quality_prefers_demonstrated_improvement_but_fast_and_adaptive_keep_lower_cost():
    quick, strong = route("quick", grounded=0.94), route("strong", latency=200)
    assert demonstrated_quality_advantage(strong, quick)
    assert rank_qualified_routes([quick, strong], "quality") == [strong]
    for preference in ("fast", "adaptive"):
        assert rank_qualified_routes([strong, quick], preference) == [quick, strong]


@pytest.mark.parametrize("changed", ["dataset_hash", "suite_version", "task_kind", "purpose", "language", "domain", "modality"])
def test_other_corpus_or_task_does_not_establish_relative_quality(changed):
    quick, strong = route("quick", grounded=0.94), route("strong", latency=200)
    strong[changed] = "other"
    assert not demonstrated_quality_advantage(strong, quick)
    assert rank_qualified_routes([strong, quick], "quality")[0] == quick


def test_uncertain_quality_difference_and_regressions_do_not_justify_extra_work():
    quick, noisy = route("quick", grounded=0.99, cases=20), route("noisy", latency=200, cases=20)
    assert not demonstrated_quality_advantage(noisy, quick)
    assert rank_qualified_routes([noisy, quick], "quality")[0] == quick
    quick, strong = route("quick", grounded=0.94), route("strong", latency=200)
    strong["quality_metrics"]["false_positive_rate"] = 0.001
    assert not demonstrated_quality_advantage(strong, quick)


@pytest.mark.parametrize("bad", [True, None, float("nan"), float("inf"), -1, 1.1, "1"])
def test_malformed_quality_is_not_an_advantage(bad):
    quick, strong = route("quick", grounded=0.94), route("strong", latency=200)
    changed = deepcopy(strong)
    changed["quality_metrics"]["grounded_rate"] = bad
    assert not demonstrated_quality_advantage(changed, quick)


def test_delegate_wrappers_preserve_the_original_task_kind():
    from local_ai_hub.planner import generation_task
    review = generation_task("delegate:review", {"task_type": "review"})
    assert (review.task_kind, review.purpose) == ("repository_review", "local_ai_task.review")
    code = generation_task("delegate:code")
    assert code.task_kind == "code_generation" and code.domain == "code"
    reasoning = generation_task("delegate:reasoning")
    assert reasoning.purpose == "local_ai_task.reason"
