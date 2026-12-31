from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_teacher_service import schedule_teacher_queue_item


def _queued_store(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    source = "class Alpha: source defines the stable card name and type."
    saved = store.record({
        "task_types": ["preprocessing"],
        "input": {"source": source},
        "result": {"raw_output": "malformed card"},
        "contract_version": "file-card-v1",
        "model_version": "preprocessor-v1",
        "group_id": "fixture-project-alpha",
        "provenance": {"source": "authorized-local-fixture", "source_sha256": hashlib.sha256(source.encode()).hexdigest()},
    }, capture_authorized=True)
    queue = store.enqueue_teacher(saved["record_id"], "preprocessing", capture_authorized=True)
    return store, queue["queue_id"], source


def _proposal(source):
    return {
        "ideal_output": '{"name":"Alpha"}',
        "label": {"name": "Alpha"},
        "reason": "The source declaration names Alpha.",
        "confidence": 0.9,
        "evidence": [{"start": 0, "end": len(source), "quote": source}],
    }


def test_service_schedules_low_priority_and_runs_only_inside_scheduler_callback(tmp_path) -> None:
    store, queue_id, source = _queued_store(tmp_path)
    calls = []

    class Scheduler:
        def enqueue(self, model, **kwargs):
            calls.append((model, kwargs))
            return SimpleNamespace(id=71)

    class Runtime:
        def chat(self, model, **kwargs):
            calls.append(("chat", model, kwargs))
            return {"message": {"content": json.dumps(_proposal(source))}}

    app = SimpleNamespace(
        model_pipeline=store,
        scheduler=Scheduler(),
        runtime=Runtime(),
        config={"training_capture": {"teacher": {
            "enabled": True, "model": "teacher-4b", "revision": "local-r7",
        }}},
    )

    result = schedule_teacher_queue_item(app, queue_id)

    assert result == {
        "success": True, "status": "scheduled", "queue_id": queue_id,
        "scheduler_job_id": 71, "background": True,
    }
    assert calls[0][0] == "teacher-4b"
    assert calls[0][1]["background"] is True
    assert calls[0][1]["priority"] == 0
    assert not any(item[0] == "chat" for item in calls)
    completed = calls[0][1]["execute"]()
    assert completed["status"] == "verified"
    assert any(item[0] == "chat" for item in calls)


def test_service_rejects_disabled_or_missing_teacher_without_scheduling(tmp_path) -> None:
    store, queue_id, _source = _queued_store(tmp_path)
    calls = []
    scheduler = SimpleNamespace(enqueue=lambda *_args, **_kwargs: calls.append(True))
    app = SimpleNamespace(model_pipeline=store, scheduler=scheduler, runtime=object(), config={})

    with pytest.raises(PermissionError, match="disabled by configuration"):
        schedule_teacher_queue_item(app, queue_id)
    assert calls == []


def test_service_rejects_unbounded_teacher_generation_settings(tmp_path) -> None:
    store, queue_id, _source = _queued_store(tmp_path)
    calls = []
    app = SimpleNamespace(
        model_pipeline=store,
        scheduler=SimpleNamespace(enqueue=lambda *_args, **_kwargs: calls.append(True)),
        runtime=SimpleNamespace(chat=lambda *_args, **_kwargs: None),
        config={"training_capture": {"teacher": {
            "enabled": True, "model": "teacher-4b", "revision": "local-r7", "max_repairs": 100,
        }}},
    )
    with pytest.raises(ValueError, match="max_repairs"):
        schedule_teacher_queue_item(app, queue_id)
    assert calls == []
