from __future__ import annotations

import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training.train_nomic_v2_moe import _seal_manifest, build_training_manifest
from tools.model_training.orchestrator_adapters import (
    enqueue_nomic_contrastive,
    enqueue_preprocessing_sft,
    register_nomic_contrastive_trainer,
    register_preprocessing_sft_trainer,
    run_nomic_contrastive,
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


def _nomic_manifest(path, dataset_path, *, revision="a" * 40) -> str:
    dataset_path.write_bytes(b'{"id":"train"}\n{"id":"validation"}\n{"id":"holdout"}\n')
    manifest = build_training_manifest(base_model_revision=revision)
    manifest["dataset_input"] = {
        "sha256": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
        "row_count": 3,
    }
    manifest["dataset_validation"] = {
        "valid": True,
        "disjoint_checks_passed": True,
        "counts": {"train": 1, "validation": 1, "holdout": 1},
    }
    path.write_text(json.dumps(_seal_manifest(manifest), sort_keys=True), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_nomic_job_pins_sealed_manifest_requires_admission_and_no_download(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "nomic.json"
    dataset_path = tmp_path / "approved-triplets.jsonl"
    manifest_hash = _nomic_manifest(manifest_path, dataset_path)
    calls = []

    def fake_train(path, *, dataset_path, allow_model_download):
        calls.append((path, dataset_path, allow_model_download))
        return {
            "task_type": "embedding_nomic_contrastive",
            "candidate_path": str(tmp_path / "candidate"),
            "artifact_sha256": "c" * 64,
        }

    register_nomic_contrastive_trainer(orchestrator, train=fake_train)
    queued = enqueue_nomic_contrastive(
        orchestrator, "job-nomic-1", manifest_path, dataset_path=dataset_path,
    )
    assert queued["state"] == "queued"
    with pytest.raises(ValueError, match="admission callback"):
        run_nomic_contrastive(orchestrator, "job-nomic-1", admit=None)
    result = run_nomic_contrastive(orchestrator, "job-nomic-1", admit=lambda _recipe: True)
    assert result["state"] == "complete"
    assert result["run_manifest_sha256"] == manifest_hash
    assert result["dataset_sha256"] == hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    assert calls == [(manifest_path.resolve(), dataset_path.resolve(), False)]


def test_nomic_job_rejects_changed_manifest_without_training(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "nomic.json"
    dataset_path = tmp_path / "approved-triplets.jsonl"
    _nomic_manifest(manifest_path, dataset_path)
    calls = []
    register_nomic_contrastive_trainer(
        orchestrator,
        train=lambda *_args, **_kwargs: calls.append(True),
    )
    enqueue_nomic_contrastive(
        orchestrator, "job-nomic-2", manifest_path, dataset_path=dataset_path,
    )
    manifest_path.write_text('{"schema":"nomic_v2_moe_training_manifest.v1"}', encoding="utf-8")
    with pytest.raises(ValueError, match="identity does not match"):
        run_nomic_contrastive(orchestrator, "job-nomic-2", admit=lambda _recipe: True)
    assert calls == []


def test_nomic_job_rejects_unpinned_base_revision_before_queue(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "nomic.json"
    dataset_path = tmp_path / "approved-triplets.jsonl"
    _nomic_manifest(manifest_path, dataset_path, revision=None)
    with pytest.raises(ValueError, match="exact 40-character base_model_revision"):
        enqueue_nomic_contrastive(
            orchestrator, "job-nomic-3", manifest_path, dataset_path=dataset_path,
        )


def test_nomic_job_rejects_changed_dataset_before_training(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "nomic.json"
    dataset_path = tmp_path / "approved-triplets.jsonl"
    _nomic_manifest(manifest_path, dataset_path)
    calls = []
    register_nomic_contrastive_trainer(
        orchestrator,
        train=lambda *_args, **_kwargs: calls.append(True),
    )
    enqueue_nomic_contrastive(
        orchestrator, "job-nomic-4", manifest_path, dataset_path=dataset_path,
    )
    dataset_path.write_text('{"id":"changed"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="dataset bytes do not match"):
        run_nomic_contrastive(orchestrator, "job-nomic-4", admit=lambda _recipe: True)
    assert calls == []
