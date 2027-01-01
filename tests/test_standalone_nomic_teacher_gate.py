import json

import pytest

from tools.model_training import nomic_training_runner as runner
from tools.model_training import pipeline_nomic_export, shared_training_service
from local_ai_hub import pipeline_manifest_validation


@pytest.fixture
def native_call(tmp_path, monkeypatch):
    """Mock only source validation; never load a model or use a real dataset."""
    approved_path = tmp_path / "approved.json"
    approved_path.write_text(json.dumps({"sha256": "a" * 64}), encoding="utf-8")
    manifest = {"data_class": "operator-reviewed-local", "approved_pipeline_sha256": "a" * 64,
                "base_model_revision": "b" * 40, "dataset_input": {"sha256": "c" * 64}}
    monkeypatch.setattr(runner, "_load_inputs", lambda *_: (
        manifest, {"train": [{"label_source": "human_reviewed"}]}, "d" * 64))
    monkeypatch.setattr(pipeline_nomic_export, "validate_nomic_training_approval", lambda *_: approved_path)
    monkeypatch.setattr(pipeline_manifest_validation, "validate_pipeline_manifest", lambda *_args, **_kw: None)
    train = runner.make_local_nomic_trainer(model_store_root=tmp_path,
        snapshot_root=tmp_path / "snapshots", output_root=tmp_path / "output")
    return train, approved_path


def test_standalone_requires_teacher_quality_before_model_access(native_call, tmp_path):
    train, approved = native_call
    with pytest.raises(ValueError, match="pinned teacher quality"):
        train(tmp_path / "run.json", dataset_path=tmp_path / "data.jsonl", approved_manifest_path=approved)
    assert not (tmp_path / "output").exists()


def test_standalone_binds_gate_to_exact_approved_manifest(native_call, tmp_path, monkeypatch):
    train, approved = native_call
    calls = []

    def gate(manifest, source, *, task):
        calls.append((manifest, source, task))
        raise ValueError("synthetic gate rejection")

    monkeypatch.setattr(shared_training_service, "_require_teacher_quality", gate)
    quality = {"fixture": "pinned"}
    with pytest.raises(ValueError, match="synthetic gate rejection"):
        train(tmp_path / "run.json", dataset_path=tmp_path / "data.jsonl",
              approved_manifest_path=approved, teacher_quality=quality)
    assert calls == [({"training": {"data_class": "operator-reviewed-local", "teacher_quality": quality}},
                      {"sha256": "a" * 64}, "embedding")]
    assert not (tmp_path / "output").exists()


def test_changed_approved_identity_rejected_before_gate(native_call, tmp_path, monkeypatch):
    train, approved = native_call
    approved.write_text(json.dumps({"sha256": "f" * 64}), encoding="utf-8")
    monkeypatch.setattr(shared_training_service, "_require_teacher_quality",
                        lambda *_args, **_kw: pytest.fail("gate must not run"))
    with pytest.raises(ValueError, match="pipeline identity changed"):
        train(tmp_path / "run.json", dataset_path=tmp_path / "data.jsonl", approved_manifest_path=approved)
