"""Synthetic job metadata only; no model, file access or runtime activation."""

import json

import pytest

from local_ai_hub.training_role_artifact_status import training_role_artifact_status

SHA = "a" * 64


def _job(recipe, receipt):
    return {"state": "complete", "manifest_sha256": SHA, "recipe": recipe,
            "checkpoint": {"training_receipt": receipt, "private_path": "C:/private/data"}}


def test_nomic_recorded_metrics_do_not_imply_qualification_or_activation():
    job = _job({"task_type": "embedding_nomic_contrastive"}, {
        "task_type": "embedding_nomic_contrastive", "run_manifest_sha256": SHA,
        "model_tree_sha256": "b" * 64,
        "baseline_holdout": {"256": {"triplet_accuracy": 0.6, "triplet_count": 5,
                                   "mean_positive_negative_margin": -0.1}},
        "candidate_holdout": {"256": {"triplet_accuracy": 0.8, "triplet_count": 5,
                                    "mean_positive_negative_margin": 0.2,
                                    "private_path": "C:/private/data"}},
        "activated": True, "private_path": "C:/private/data",
    })
    result = training_role_artifact_status(job)
    assert result["role"] == "nomic"
    assert result["artifact_status"] == "receipt_recorded"
    assert result["benchmark_status"] == "metrics_recorded"
    assert result["benchmark_metrics"] == {
        "baseline_holdout": {"256": {"triplet_accuracy": 0.6, "triplet_count": 5,
                                      "mean_positive_negative_margin": -0.1}},
        "candidate_holdout": {"256": {"triplet_accuracy": 0.8, "triplet_count": 5,
                                       "mean_positive_negative_margin": 0.2}},
    }
    assert result["qualification_status"] == result["activation_status"] == "not_assessed"
    assert result["hardware_compatibility_status"] == "not_assessed"
    assert "private" not in json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("accuracy,count", [(float("nan"), 5), (10 ** 1000, 5), (0.8, 10 ** 1000)])
def test_invalid_nomic_metrics_are_not_projected(accuracy, count):
    result = training_role_artifact_status(_job(
        {"task_type": "embedding_nomic_contrastive"},
        {"task_type": "embedding_nomic_contrastive", "run_manifest_sha256": SHA,
         "model_tree_sha256": "b" * 64,
         "candidate_holdout": {"256": {"triplet_accuracy": accuracy, "triplet_count": count}}},
    ))
    assert result["benchmark_status"] == "not_assessed"
    assert result["benchmark_metrics"] is None


@pytest.mark.parametrize("target,role", [("qwen35_4b_q4_dflash2", "qwen"),
                                        ("gemma4_e2b_qat_q4", "gemma")])
def test_preprocessing_recorded_adapter_is_not_deployment(target, role):
    result = training_role_artifact_status(_job(
        {"task_type": "preprocessing_sft", "target": target},
        {"task_type": "preprocessing_sft", "adapter_sha256": SHA, "qualified": True},
    ))
    assert result["role"] == role
    assert result["artifact_status"] == "receipt_recorded"
    assert result["qualification_status"] == result["activation_status"] == "not_assessed"


@pytest.mark.parametrize("trainer,role", [
    ("preprocessing_qwen_shared", "qwen"),
    ("preprocessing_gemma_qat", "gemma"),
    ("preprocessing_shared:qwen35_4b_q4_dflash2", "qwen"),
])
def test_shared_preprocessing_recipes_without_target(trainer, role):
    job = _job({"task_type": "preprocessing_sft", "trainer": trainer},
               {"task_type": "preprocessing_sft", "adapter_sha256": SHA})
    result = training_role_artifact_status(job)
    assert result["role"] == role
    assert result["artifact_status"] == "receipt_recorded"
    assert result["activation_status"] == "not_assessed"


def test_gemma_direct_checkpoint_matches_shared_trainer_output():
    job = {
        "state": "complete", "manifest_sha256": SHA,
        "recipe": {"task_type": "preprocessing_sft", "trainer": "preprocessing_gemma_qat"},
        "checkpoint": {"schema": "gemma_q4_0_qat_training.v1", "task_type": "preprocessing_sft",
                       "adapter_sha256": "b" * 64, "activated": False},
    }
    result = training_role_artifact_status(job)
    assert result["role"] == "gemma"
    assert result["artifact_status"] == "receipt_recorded"
    assert result["artifact_sha256"] == "b" * 64
    assert result["activation_status"] == "not_assessed"


def test_conflicting_preprocessing_recipe_identity_is_ignored():
    job = _job({"task_type": "preprocessing_sft", "trainer": "preprocessing_qwen_shared",
                "target": "gemma4_e2b_qat_q4"},
               {"task_type": "preprocessing_sft", "adapter_sha256": SHA})
    assert training_role_artifact_status(job)["artifact_status"] == "not_assessed"


def test_incomplete_or_mismatched_receipt_fails_closed():
    job = _job({"task_type": "embedding_nomic_contrastive"}, {
        "task_type": "embedding_nomic_contrastive", "run_manifest_sha256": "b" * 64,
        "model_tree_sha256": SHA,
    })
    assert training_role_artifact_status(job)["artifact_status"] == "not_assessed"
    job["checkpoint"]["training_receipt"]["run_manifest_sha256"] = SHA
    job["state"] = "paused"
    assert training_role_artifact_status(job)["artifact_status"] == "not_assessed"
    assert training_role_artifact_status(None)["role"] is None


def test_invalid_metrics_and_unknown_target_never_promote():
    job = _job({"task_type": "embedding_nomic_contrastive"}, {
        "task_type": "embedding_nomic_contrastive", "run_manifest_sha256": SHA,
        "model_tree_sha256": SHA, "candidate_holdout": {"256": {"triplet_accuracy": float("nan"), "triplet_count": 5}},
    })
    result = training_role_artifact_status(job)
    assert result["benchmark_status"] == "not_assessed"
    json.dumps(result, allow_nan=False)
    job["recipe"] = {"task_type": "preprocessing_sft", "target": []}
    assert training_role_artifact_status(job)["role"] is None


def test_decision_selection_is_recorded_without_activation():
    job = _job({"kind": "decision_selected", "role": "routing"}, {})
    job["checkpoint"].update(artifact_sha256=SHA, report_sha256="b" * 64)
    result = training_role_artifact_status(job)
    assert result["role"] == "decision"
    assert result["artifact_status"] == "receipt_recorded"
    assert result["activation_status"] == "not_assessed"
