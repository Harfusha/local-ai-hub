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
