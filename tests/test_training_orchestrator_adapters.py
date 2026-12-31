from __future__ import annotations

import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training.orchestrator_adapters import (
    enqueue_preprocessing_sft,
    register_preprocessing_sft_trainer,
    run_preprocessing_sft,
)


def _manifest(path) -> str:
    raw = json.dumps({"task_type": "preprocessing_sft", "output_dir": "adapter"}).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_preprocessing_job_pins_manifest_requires_admission_and_resumes(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "run.json"
    manifest_hash = _manifest(manifest_path)
    calls = []

    def fake_train(path, *, allow_model_download):
        calls.append((path, allow_model_download))
        return {"task_type": "preprocessing_sft", "adapter_path": str(tmp_path / "adapter")}

    register_preprocessing_sft_trainer(orchestrator, train=fake_train)
    queued = enqueue_preprocessing_sft(orchestrator, "job-preprocess-1", manifest_path)
    assert queued["state"] == "queued"
    with pytest.raises(ValueError, match="admission callback"):
        run_preprocessing_sft(orchestrator, "job-preprocess-1", admit=None)
    result = run_preprocessing_sft(orchestrator, "job-preprocess-1", admit=lambda _recipe: True)
    assert result["state"] == "complete"
    assert result["training_receipt"]["task_type"] == "preprocessing_sft"
    assert result["run_manifest_sha256"] == manifest_hash
    assert calls == [(manifest_path.resolve(), False)]


def test_preprocessing_job_rejects_changed_run_manifest(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "run.json"
    _manifest(manifest_path)
    register_preprocessing_sft_trainer(
        orchestrator,
        train=lambda _path, **_kwargs: {"task_type": "preprocessing_sft"},
    )
    enqueue_preprocessing_sft(orchestrator, "job-preprocess-2", manifest_path)
    manifest_path.write_text('{"task_type":"preprocessing_sft","different":true}', encoding="utf-8")
    with pytest.raises(ValueError, match="identity does not match"):
        run_preprocessing_sft(orchestrator, "job-preprocess-2", admit=lambda _recipe: True)


def test_preprocessing_job_rejects_other_backend_before_training(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "run.json"
    manifest_path.write_text(
        '{"task_type":"preprocessing_sft","backend":"laya"}', encoding="utf-8",
    )
    calls = []
    register_preprocessing_sft_trainer(
        orchestrator,
        train=lambda *_args, **_kwargs: calls.append(True),
    )
    enqueue_preprocessing_sft(orchestrator, "job-preprocess-3", manifest_path)
    with pytest.raises(ValueError, match="transformers_lora backend"):
        run_preprocessing_sft(orchestrator, "job-preprocess-3", admit=lambda _recipe: True)
    assert calls == []
