from __future__ import annotations

import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training import orchestrator_adapters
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


def test_nomic_runner_rejects_manifest_replaced_between_digest_and_parse(tmp_path, monkeypatch) -> None:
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
        orchestrator, "job-nomic-race", manifest_path, dataset_path=dataset_path,
    )

    load_manifest = orchestrator_adapters._load_nomic_manifest

    def replace_before_parse(path):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
        body["training_seed"] = 23
        path.write_text(json.dumps(_seal_manifest(body), sort_keys=True), encoding="utf-8")
        return load_manifest(path)

    monkeypatch.setattr(orchestrator_adapters, "_load_nomic_manifest", replace_before_parse)
    with pytest.raises(ValueError, match="identity does not match"):
        run_nomic_contrastive(orchestrator, "job-nomic-race", admit=lambda _recipe: True)
    assert calls == []


def test_preprocessing_runner_rechecks_manifest_before_training(tmp_path, monkeypatch) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "run.json"
    manifest_hash = _manifest(manifest_path)
    calls = []
    register_preprocessing_sft_trainer(
        orchestrator,
        train=lambda *_args, **_kwargs: calls.append(True),
    )
    enqueue_preprocessing_sft(orchestrator, "job-preprocess-race", manifest_path)

    path_type = type(manifest_path)
    original_read_bytes = path_type.read_bytes
    changed = False

    def replace_after_single_read(path):
        nonlocal changed
        raw = original_read_bytes(path)
        if path.resolve() == manifest_path.resolve() and not changed:
            changed = True
            path.write_text(
                '{"task_type":"preprocessing_sft","backend":"transformers_lora","training_seed":23}',
                encoding="utf-8",
            )
        return raw

    monkeypatch.setattr(path_type, "read_bytes", replace_after_single_read)
    with pytest.raises(ValueError, match="changed during identity validation"):
        run_preprocessing_sft(orchestrator, "job-preprocess-race", admit=lambda _recipe: True)
    assert manifest_hash != orchestrator_adapters._sha256(manifest_path)
    assert calls == []


def test_preprocessing_runner_rejects_manifest_changed_during_train(tmp_path) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "run.json"
    _manifest(manifest_path)
    calls = []

    def mutate_during_train(path, *, allow_model_download):
        calls.append((path, allow_model_download))
        path.write_text(
            '{"task_type":"preprocessing_sft","backend":"transformers_lora","training_seed":23}',
            encoding="utf-8",
        )
        return {"task_type": "preprocessing_sft"}

    register_preprocessing_sft_trainer(orchestrator, train=mutate_during_train)
    enqueue_preprocessing_sft(orchestrator, "job-preprocess-mutated", manifest_path)
    with pytest.raises(ValueError, match="changed while trainer was running"):
        run_preprocessing_sft(orchestrator, "job-preprocess-mutated", admit=lambda _recipe: True)
    assert calls == [(manifest_path.resolve(), False)]
    assert store.get_job("job-preprocess-mutated")["state"] == "failed"


def test_preprocessing_manifest_hashes_the_exact_bytes_it_parses(tmp_path, monkeypatch) -> None:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    manifest_path = tmp_path / "run.json"
    _manifest(manifest_path)
    calls = []
    register_preprocessing_sft_trainer(
        orchestrator,
        train=lambda *_args, **_kwargs: calls.append(True),
    )
    enqueue_preprocessing_sft(orchestrator, "job-preprocess-byte-race", manifest_path)

    path_type = type(manifest_path)
    original_read_bytes = path_type.read_bytes
    substituted = b'{"task_type":"preprocessing_sft","backend":"transformers_lora","training_seed":23}'

    def read_substituted(path):
        if path.resolve() == manifest_path.resolve():
            return substituted
        return original_read_bytes(path)

    monkeypatch.setattr(path_type, "read_bytes", read_substituted)
    with pytest.raises(ValueError, match="identity does not match"):
        run_preprocessing_sft(orchestrator, "job-preprocess-byte-race", admit=lambda _recipe: True)
    assert calls == []
    assert store.get_job("job-preprocess-byte-race")["state"] == "failed"
