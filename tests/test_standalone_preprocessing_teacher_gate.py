"""CPU-only checks of direct preprocessing teacher gates."""

import pytest

from tools.model_training import train, train_gemma_qat as gemma, shared_training_service as shared


def test_qwen_gate_precedes_runtime(tmp_path, monkeypatch):
    manifest = tmp_path / "run.json"
    manifest.write_text("{}", encoding="utf-8")
    config = {"task_type": "preprocessing_sft", "approved_manifest_sha256": "a" * 64,
              "training": {"data_class": "operator-reviewed-local", "teacher_quality": {"fixture": True}}}
    approved = {"sha256": "b" * 64}
    monkeypatch.setattr(train, "load_run_manifest", lambda *a, **k: config)
    monkeypatch.setattr("tools.model_training.preprocessing_training_inputs.preprocessing_training_pins", lambda *a: {})
    monkeypatch.setattr("tools.model_training.artifact_identity.read_pinned_json", lambda *a: approved)
    calls = []

    def deny(settings, source):
        calls.append((settings, source))
        raise ValueError("review denied")

    monkeypatch.setattr(shared, "_require_teacher_quality", deny)
    monkeypatch.setattr(train, "resolve_runtime", lambda **_: pytest.fail("runtime reached"))
    with pytest.raises(ValueError, match="review denied"):
        train.train_from_manifest(manifest, approved_manifest_path=tmp_path / "approved.json")
    assert calls == [({"training": config["training"]}, approved)]


@pytest.mark.parametrize("data_class", ["operator-reviewed-local", "synthetic-fixture"])
def test_gemma_gate_before_model_or_admission(tmp_path, monkeypatch, data_class):
    approved = {"sha256": "a" * 64}
    monkeypatch.setattr(gemma, "validate_qat_settings", lambda **_: None)
    monkeypatch.setattr(gemma, "_within", lambda path, root: path)
    monkeypatch.setattr(gemma, "read_pinned_json", lambda *a: approved)
    monkeypatch.setattr(gemma, "validate_pipeline_manifest", lambda *a, **k: None)
    monkeypatch.setattr(gemma, "validate_preprocessing_data_class", lambda *a: None)
    calls = []

    def deny(settings, source):
        calls.append((settings, source))
        raise ValueError("review denied")

    monkeypatch.setattr(shared, "_require_teacher_quality", deny)
    monkeypatch.setattr(gemma, "export_preprocessing_sft_rows",
                        lambda _: (_ for _ in ()).throw(ValueError("synthetic reached export")))
    args = dict(base=tmp_path / "base", base_sha256="b" * 64, base_revision="c" * 40,
                approved=tmp_path / "approved", approved_sha256="a" * 64, output=tmp_path / "output",
                rank=1, alpha=1, epochs=1, learning_rate=.001, accumulation=1, max_length=16,
                seed=1, data_class=data_class, admitted=lambda _: pytest.fail("admission reached"),
                teacher_quality={"fixture": True})
    with pytest.raises(ValueError, match="review denied" if data_class == "operator-reviewed-local" else "synthetic reached export"):
        gemma.train_gemma_qat(**args)
    assert bool(calls) == (data_class == "operator-reviewed-local")


def test_gemma_worker_forwards_quality(monkeypatch, tmp_path):
    captured = {}
    class Orchestrator:
        def register(self, name, fn):
            captured["run"] = fn

    manifest = {"task_type": "preprocessing_sft", "base_model": "base", "output_dir": "output",
                "approved_manifest_sha256": "a" * 64, "preprocessing_target": {
                    "model_family": "gemma4-e2b", "deployment_quantization": "QAT-Q4_0",
                    "base_model": "google/gemma-4-E2B-it", "base_snapshot_sha256": "b" * 64,
                    "base_model_revision": "c" * 40},
                "training": {"rank": 1, "alpha": 1, "epochs": 1, "learning_rate": .001,
                    "gradient_accumulation_steps": 1, "max_length": 16, "seed": 1,
                    "data_class": "operator-reviewed-local", "teacher_quality": {"fixture": True}}}
    monkeypatch.setattr(gemma, "_pinned", lambda *a: None)
    monkeypatch.setattr(gemma, "read_pinned_json", lambda *a: manifest)

    def stop(**kwargs):
        captured["quality"] = kwargs["teacher_quality"]
        raise ValueError("stopped before training")

    monkeypatch.setattr(gemma, "train_gemma_qat", stop)
    gemma.register_gemma_qat_trainer(Orchestrator(), admitted=lambda _: False)
    with pytest.raises(ValueError, match="stopped before training"):
        captured["run"]({"recipe": {"task_type": "preprocessing_sft", "run_manifest_path": str(tmp_path / "run"),
                                  "approved_manifest_path": str(tmp_path / "approved")}, "manifest_sha256": "d" * 64})
    assert captured["quality"] == {"fixture": True}
