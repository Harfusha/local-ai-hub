from __future__ import annotations

import hashlib
import json

import pytest

from local_ai_hub.training_orchestrator import TrainingOrchestrator
from local_ai_hub.model_pipeline import ModelPipelineStore
from tools.model_training.preprocessing_shared_adapter import (
    enqueue_preprocessing_shared_job,
    preprocessing_job_contract,
    register_preprocessing_shared_adapter,
    run_preprocessing_shared_job,
)


def _write(path, value):
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    return path


def _manifests(tmp_path):
    approved = _write(tmp_path / "approved.json", {
        "task_type": "preprocessing", "examples": [
            {"split": "train"}, {"split": "train"}, {"split": "dev"}, {"split": "test"},
        ],
    })
    run = _write(tmp_path / "run.json", {
        "schema_version": 1, "task_type": "preprocessing_sft", "base_model": "local-qwen",
        "approved_manifest_sha256": hashlib.sha256(approved.read_bytes()).hexdigest(),
        "train_file": "train.jsonl", "evaluation_file": "test.jsonl", "output_dir": "candidate",
        "preprocessing_target": {
            "model_family": "qwen3.5-4b", "base_model_revision": "a" * 40,
            "deployment_quantization": "Q4_K_M", "sidecars": [{"name": "tokenizer", "sha256": "b" * 64}],
            "draft": {"family": "DFlash2", "compatibility": "verified"},
        },
        "training": {"quantization": "4bit", "device": "cuda", "seed": 7, "epoch_checkpoints": True},
    })
    return run, approved


def test_contract_pins_manifests_and_reports_real_trainer_blockers(tmp_path):
    run, approved = _manifests(tmp_path)
    contract = preprocessing_job_contract(run, target="qwen35_4b_q4_dflash2", approved_manifest_path=approved)
    assert contract["run_manifest_sha256"] == hashlib.sha256(run.read_bytes()).hexdigest()
    assert contract["approved_manifest_sha256"] == hashlib.sha256(approved.read_bytes()).hexdigest()
    assert contract["training_seed"] == 7
    assert contract["approved_split_counts"] == {"train": 2, "dev": 1, "test": 1}
    assert contract["model_resume_supported"] is True
    assert contract["training_runnable"] is True
    assert contract["runnable"] is True
    assert contract["training_blockers"] == []
    assert contract["export_runnable"] is False
    assert any("candidate-bound DFlash2 compatibility probe receipt" in blocker
               for blocker in contract["export_blockers"])
    assert any("deployment conversion" in blocker for blocker in contract["export_blockers"])
    assert not any("checkpoint resume" in blocker for blocker in contract["training_blockers"])


def test_contract_hashes_the_same_bytes_it_parses(tmp_path, monkeypatch):
    from pathlib import Path

    run, approved = _manifests(tmp_path)
    original_read = Path.read_bytes
    reads = {}

    def read_once(path):
        reads[path] = reads.get(path, 0) + 1
        if reads[path] > 1:
            return b'{}'
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", read_once)
    contract = preprocessing_job_contract(run, target="qwen35_4b_q4_dflash2", approved_manifest_path=approved)
    assert reads == {run.resolve(): 1, approved.resolve(): 1}
    assert contract["approved_split_counts"]["train"] == 2


def test_manifest_mutation_invalidates_pinned_approval(tmp_path):
    run, approved = _manifests(tmp_path)
    value = json.loads(run.read_text(encoding="utf-8"))
    value["approved_manifest_sha256"] = "0" * 64
    _write(run, value)
    contract = preprocessing_job_contract(run, target="qwen35_4b_q4_dflash2", approved_manifest_path=approved)
    assert "run manifest must pin the exact approved_manifest_sha256" in contract["blockers"]


def test_shared_runner_requires_current_admission(tmp_path):
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "jobs.sqlite"))
    with pytest.raises(ValueError, match="admission"):
        run_preprocessing_shared_job(orchestrator, "job-1", admit=None)


def test_non_runnable_target_is_failed_before_training_callback(tmp_path):
    run, approved = _manifests(tmp_path)
    value = json.loads(run.read_text(encoding="utf-8"))
    value["training"]["device"] = "cpu"
    _write(run, value)
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "jobs.sqlite"))
    called = []
    trainer_id = register_preprocessing_shared_adapter(
        orchestrator, target="qwen35_4b_q4_dflash2", run_manifest_path=run,
        approved_manifest_path=approved,
        train=lambda *_args, **_kwargs: called.append(True),
    )
    orchestrator.enqueue("job-1", {"trainer": trainer_id}, hashlib.sha256(run.read_bytes()).hexdigest())
    with pytest.raises(RuntimeError, match="not runnable"):
        run_preprocessing_shared_job(orchestrator, "job-1", admit=lambda _recipe: True)
    assert called == []
    assert orchestrator.store.get_job("job-1")["state"] == "failed"


def test_blocked_contract_is_not_queued(tmp_path):
    run, approved = _manifests(tmp_path)
    value = json.loads(run.read_text(encoding="utf-8"))
    value["training"].pop("seed")
    _write(run, value)
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "jobs.sqlite"))
    with pytest.raises(RuntimeError, match="not runnable"):
        enqueue_preprocessing_shared_job(
            orchestrator, "job-1", target="qwen35_4b_q4_dflash2",
            run_manifest_path=run, approved_manifest_path=approved,
        )
    assert orchestrator.store.get_job("job-1") is None


def test_unsupported_target_fails_before_registration(tmp_path):
    run, approved = _manifests(tmp_path)
    orchestrator = TrainingOrchestrator(ModelPipelineStore(tmp_path / "jobs.sqlite"))
    called = []
    with pytest.raises(ValueError, match="unsupported preprocessing target"):
        register_preprocessing_shared_adapter(orchestrator, target="other", run_manifest_path=run,
                                              approved_manifest_path=approved,
                                              train=lambda *_args, **_kwargs: called.append(True))
    assert called == []
