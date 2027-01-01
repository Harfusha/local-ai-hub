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


def test_grounded_capture_review_and_preprocessing_export(tmp_path, monkeypatch):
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
    corrupted = deepcopy(manifest)
    corrupted["examples"][0]["sample"]["input"]["source"] += "changed"
    with pytest.raises(ValueError):
        export_preprocessing_sft_rows(corrupted)
