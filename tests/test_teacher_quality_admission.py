"""Synthetic-only tests for explicit teacher training review policy."""

import copy

import pytest

from test_teacher_holdout_evaluation import digest, setup
from tools.model_training.evaluate_teacher_holdout import evaluate_teacher_training_admission


def policy_for(manifest, gold):
    return {
        "schema": "teacher-training-policy-v1", "task": "decision",
        "manifest_task_type": "decision", "teacher": {"model": "fixture", "revision": "r1"},
        "manifest_sha256": manifest["sha256"], "gold_sha256": digest(gold),
        "data_class": "synthetic-fixture", "min_groups": 1, "min_accuracy": 0.0,
        "min_answer_coverage": 0.0, "min_negative_groups": 1, "max_false_acceptance": 1.0,
    }


def assess(database, manifest, gold, policy):
    return evaluate_teacher_training_admission(database, manifest, gold, teacher_model="fixture",
                                              teacher_revision="r1", policy=policy)


def test_policy_binds_evidence_and_never_authorizes(tmp_path):
    database, manifest, gold = setup(tmp_path)
    gold[0]["label"] = {"selected": None, "abstain": True}
    policy = policy_for(manifest, gold)
    result = assess(database, manifest, gold, policy)
    assert result["status"] == "review_required"
    assert result["training_authorized"] is False
    assert result["activation_eligible"] is False
    policy["max_false_acceptance"] = 0
    assert "false_acceptance_above_policy" in assess(database, manifest, gold, policy)["reasons"]
    policy["gold_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="identity mismatch"):
        assess(database, manifest, gold, policy)


def test_synthetic_cannot_be_reclassified_and_policy_is_strict(tmp_path):
    database, manifest, gold = setup(tmp_path)
    policy = policy_for(manifest, gold)
    policy["data_class"] = "operator-reviewed-local"
    with pytest.raises(ValueError, match="data class"):
        assess(database, manifest, gold, policy)
    policy["data_class"] = "synthetic-fixture"
    for value in (float("nan"), True, -0.1, 1.1):
        invalid = copy.deepcopy(policy)
        invalid["min_accuracy"] = value
        with pytest.raises(ValueError, match="threshold"):
            assess(database, manifest, gold, invalid)


def test_no_negative_holdout_cannot_pass_decision_review(tmp_path):
    database, manifest, gold = setup(tmp_path)
    result = assess(database, manifest, gold, policy_for(manifest, gold))
    assert result["status"] == "rejected"
    assert "insufficient_negative_groups" in result["reasons"]


def language_policy(manifest, gold):
    policy = policy_for(manifest, gold)
    rule = {"min_groups": 1, "min_group_accuracy": 0.0, "min_answer_coverage": 0.0,
            "min_negative_groups": 1, "max_false_acceptance": 1.0}
    policy.update(schema="teacher-training-policy-v2", language_rules={
        "cs": dict(rule), "en": dict(rule)})
    return policy


def test_v2_requires_each_language_and_independent_negative_groups(tmp_path):
    database, manifest, gold = setup(tmp_path, grouped=True)
    for index, row in enumerate(gold):
        row["language"] = "cs" if index % 2 else "en"
        row["label"] = {"selected": None, "abstain": True}
    policy = language_policy(manifest, gold)
    result = assess(database, manifest, gold, policy)
    assert result["status"] == "review_required"
    assert result["evaluation"]["schema"] == "teacher-holdout-evaluation-v2"
    assert result["evaluation"]["by_language_groups"]["cs"]["total"] > 0
    policy["language_rules"]["cs"]["max_false_acceptance"] = 0
    assert "cs_false_acceptance_above_policy" in assess(database, manifest, gold, policy)["reasons"]
    for row in gold:
        row["language"] = "en"
    policy = language_policy(manifest, gold)
    result = assess(database, manifest, gold, policy)
    assert result["status"] == "rejected"
    assert "cs_insufficient_groups" in result["reasons"]
    assert "cs_insufficient_negative_groups" in result["reasons"]
    assert result["language_readiness"]["cs"] == {
        "missing_groups": 1, "group_accuracy": None, "answer_coverage": None,
        "missing_negative_groups": 1, "false_acceptance": None,
    }


def test_v1_real_and_unsafe_v2_policies_fail_closed(tmp_path):
    database, manifest, gold = setup(tmp_path)
    policy = policy_for(manifest, gold)
    policy["data_class"] = "operator-reviewed-local"
    with pytest.raises(ValueError, match="requires teacher-training-policy-v2"):
        assess(database, manifest, gold, policy)
    policy = language_policy(manifest, gold)
    del policy["language_rules"]["cs"]
    with pytest.raises(ValueError, match="cs and en"):
        assess(database, manifest, gold, policy)
    policy = language_policy(manifest, gold)
    policy["language_rules"]["en"]["min_groups"] = True
    with pytest.raises(ValueError, match="count"):
        assess(database, manifest, gold, policy)
    policy = language_policy(manifest, gold)
    policy["language_rules"]["en"]["min_group_accuracy"] = float("nan")
    with pytest.raises(ValueError, match="threshold"):
        assess(database, manifest, gold, policy)
