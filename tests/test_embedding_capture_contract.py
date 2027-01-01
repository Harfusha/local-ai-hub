from copy import deepcopy

import pytest

from local_ai_hub.embedding_capture import embedding_capture_input
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_teacher_worker import TeacherQueueWorker


def legacy(query, positive, negative, group="group"):
    return {"task_types": ["embedding"], "contract_version": "legacy-retrieval-triplet-v2",
            "input": {"query": query, "positive": positive, "negative": negative},
            "group_id": group, "provenance": {"source": "legacy-retrieval-triplets",
                                              "source_schema_version": 2, "source_sha256": "a" * 64}}


def test_legacy_order_is_not_exposed_and_bad_provenance_rejected():
    sample = legacy("railway signals", "signal manual", "bread recipe")
    swapped = deepcopy(sample)
    swapped["input"]["positive"], swapped["input"]["negative"] = (
        swapped["input"]["negative"], swapped["input"]["positive"])
    assert embedding_capture_input(sample) == embedding_capture_input(swapped)
    assert TeacherQueueWorker._captured_input("embedding", sample) == embedding_capture_input(sample)
    swapped["provenance"]["source"] = "unknown"
    with pytest.raises(ValueError):
        embedding_capture_input(swapped)
    with pytest.raises(ValueError):
        embedding_capture_input(legacy("query", "same text", " SAME TEXT "))


def test_legacy_teacher_review_and_grouped_manifest(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")

    def generate(_task, prompt):
        inputs = prompt["input"]
        return {"ideal_output": "synthetic judgment", "label": {
            "positive_ids": [inputs["candidate_ids"][0]], "negative_ids": [inputs["candidate_ids"][1]]},
            "reason": "Synthetic fixture only", "confidence": .8, "evidence": []}

    worker = TeacherQueueWorker(store, "fixture", generate, model_id="fixture", model_revision="r1",
                                admit=lambda _: True)
    for index, (query, positive, negative) in enumerate((
        ("railway signals", "signal manual", "bread recipe"),
        ("ceramic glazing", "kiln temperature", "piano tuning"),
        ("ocean tides", "lunar gravity", "silver coins"),
        ("forest ecology", "tree canopy", "copper wiring"),
        ("network sockets", "transport protocol", "garden fences"),
    )):
        record = store.record(legacy(query, positive, negative, f"group-{index}"), capture_authorized=True)
        queued = store.enqueue_teacher(record["record_id"], "embedding", capture_authorized=True)
        assert worker.run_one(queued["queue_id"])["status"] == "verified"
        store.transition(record["record_id"], "approved",
                         {"reviewer": "fixture", "reason": "synthetic review", "label": "fixture"})
    manifest = store.build_manifest(task_type="embedding")
    assert {row["split"] for row in manifest["examples"]} == {"train", "dev", "test"}
