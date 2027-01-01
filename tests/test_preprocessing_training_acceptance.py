"""Synthetic-only source capture through grounded preprocessing export."""
from copy import deepcopy
import hashlib

import pytest

from file_card_fixture import file_card_response
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker
from tools.model_training.pipeline_export import (
    export_preprocessing_sft_rows, validate_preprocessing_data_class, write_preprocessing_sft_dataset,
)


def test_grounded_capture_review_and_preprocessing_export(tmp_path, monkeypatch, capsys):
    pipeline = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    record = pipeline.record

    def synthetic_record(sample, **kwargs):
        sample = deepcopy(sample)
        sample["provenance"]["synthetic"] = True
        return record(sample, **kwargs)

    monkeypatch.setattr(pipeline, "record", synthetic_record)
    owner = object.__new__(PreprocessCardStoreMixin)
    owner.model_pipeline = pipeline
    sources = (
        "def reserve_slot(capacity):\n    return capacity > 0\n",
        "class Invoice:\n    def total(self): return sum(self.lines)\n",
        "def render_tree(node):\n    return node.name.upper()\n",
    )
    queues = []
    for index, source in enumerate(sources):
        root = tmp_path / f"project-{index}"
        path = root / "src" / "module.py"
        path.parent.mkdir(parents=True)
        path.write_text(source, encoding="utf-8")
        owner.config = {"training_capture": {"enabled": True, "mode": "personal", "personal_roots": [str(root)]}}
        captured = owner._capture_preprocessing_training_example(
            str(root), {"path": "src/module.py"}, "f" * 64, {"summary": "Synthetic draft"},
            "fixture-preprocessor@r1", hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        assert captured is not None
        queues.append(captured["queue_id"])

    def generate(_task, prompt):
        source = prompt["input"]["source"]
        return {**file_card_response(source), "reason": "Synthetic source-grounded correction", "confidence": .9}

    worker = TeacherQueueWorker(pipeline, "fixture", generate, model_id="primary",
                                model_revision="r1", admit=lambda _: True)
    for queue_id in queues:
        assert worker.run_one(queue_id)["status"] == "verified"
        handle = prepare_review(pipeline, queue_id, "secondary", "r2")
        assert run_review(pipeline, handle, generate)["status"] == "agreement"
        revision = review_status(pipeline, queue_id)[0]["revision"]
        adjudicate_review(pipeline, queue_id, "secondary", "r2", handle["primary_sha256"],
                          expected_revision=revision, decision="primary", reviewer="fixture-human",
                          reason="Synthetic source checked", human_confirmed=True)
    manifest = pipeline.build_manifest(task_type="preprocessing")
    validate_preprocessing_data_class(manifest, "synthetic-fixture")
    with pytest.raises(ValueError, match="synthetic"):
        validate_preprocessing_data_class(manifest, "operator-reviewed-local")
    splits = export_preprocessing_sft_rows(manifest)
    assert all(len(splits[split]) == 1 for split in ("train", "dev", "test"))
    assert all(row["source_text"] in sources for rows in splits.values() for row in rows)
    written = write_preprocessing_sft_dataset(manifest, tmp_path / "export")
    assert set(written) == {"train", "dev", "test"}
    import json
    from tools.model_training.portable_preprocessing import main, train_synthetic_preprocessing

    trained = train_synthetic_preprocessing(manifest)
    assert trained == train_synthetic_preprocessing(manifest)
    assert trained["deployable"] is False and trained["qualification"] == "not_assessed"
    assert trained["metrics"]["test"]["count"] == 1
    assert len(trained["artifact_sha256"]) == 64
    from local_ai_hub.training_orchestrator import TrainingOrchestrator
    from tools.model_training.portable_preprocessing import orchestrator_adapter

    bound_manifest = deepcopy(manifest)
    adapter = orchestrator_adapter(bound_manifest)
    bound_manifest["examples"].clear()
    with pytest.raises(ValueError, match="digest"):
        adapter({"manifest_sha256": "0" * 64, "recipe": {"trainer": "portable_preprocessing_smoke"}})
    with pytest.raises(ValueError, match="recipe"):
        adapter({"manifest_sha256": manifest["sha256"], "recipe": {"trainer": "other"}})
    orchestrator = TrainingOrchestrator(pipeline)
    orchestrator.enqueue("portable-preprocess", {"trainer": "portable_preprocessing_smoke"}, manifest["sha256"])
    restarted = TrainingOrchestrator(ModelPipelineStore(tmp_path / "pipeline.sqlite3"))
    restarted.register("portable_preprocessing_smoke", adapter)
    with pytest.raises(ValueError, match="resource admission denied"):
        restarted.run("portable-preprocess", admit=lambda _: False)
    receipt = restarted.run("portable-preprocess", admit=lambda _: True)
    assert receipt["state"] == "complete", receipt
    assert receipt["output_sha256"] == trained["artifact_sha256"]
    assert receipt["runtime_eligible"] is False
    manifest_file = tmp_path / "synthetic-manifest.json"
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    digest = hashlib.sha256(manifest_file.read_bytes()).hexdigest()
    output = tmp_path / "smoke.json"
    assert main(["--manifest", str(manifest_file), "--manifest-file-sha256", digest,
                 "--output", str(output)]) == 0
    assert json.loads(capsys.readouterr().out)["artifact_sha256"] == trained["artifact_sha256"]
    assert json.loads(output.read_text(encoding="utf-8")) == trained
    real = deepcopy(manifest)
    real["examples"][0]["sample"]["provenance"].pop("synthetic", None)
    with pytest.raises(ValueError):
        train_synthetic_preprocessing(real)
    corrupted = deepcopy(manifest)
    corrupted["examples"][0]["sample"]["input"]["source"] += "changed"
    with pytest.raises(ValueError):
        export_preprocessing_sft_rows(corrupted)
