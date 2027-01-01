from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from file_card_fixture import CONTRACT, file_card_response

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_teacher_service import schedule_teacher_queue_item
from local_ai_hub import http_server
from local_ai_hub.http_route_registry import select_http_routes, select_post_handler


def _queued_store(tmp_path, task="preprocessing"):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    source = "class Alpha: source defines the stable card name and type."
    saved = store.record({
        "task_types": [task],
        "input": {"source": source, "query": "synthetic teacher route fixture"},
        "allowed_options": ["fixture-option"],
        "role": "fixture-role",
        "result": {"raw_output": "malformed card"},
        "contract_version": CONTRACT,
        "model_version": "preprocessor-v1",
        "group_id": "fixture-project-alpha",
        "provenance": {"source": "authorized-local-fixture", "source_sha256": hashlib.sha256(source.encode()).hexdigest()},
    }, capture_authorized=True)
    queue = store.enqueue_teacher(saved["record_id"], task, capture_authorized=True)
    return store, queue["queue_id"], source


def _proposal(source):
    return {**file_card_response(source), "reason": "The source declaration names Alpha.", "confidence": 0.9}


def test_service_schedules_low_priority_and_runs_only_inside_scheduler_callback(tmp_path) -> None:
    store, queue_id, source = _queued_store(tmp_path)
    calls = []

    class Scheduler:
        def enqueue(self, model, **kwargs):
            calls.append((model, kwargs))
            return SimpleNamespace(id=71)

    class Runtime:
        def model_digest(self, model, **kwargs):
            return "a" * 64

        def chat(self, model, **kwargs):
            calls.append(("chat", model, kwargs))
            return {"message": {"content": json.dumps(_proposal(source))}}

    app = SimpleNamespace(
        model_pipeline=store,
        scheduler=Scheduler(),
        runtime=Runtime(),
        config={"training_capture": {"teacher": {
            "enabled": True, "model": "teacher-4b", "revision": "a" * 64,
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


@pytest.mark.parametrize("task", ["decision", "embedding", "preprocessing"])
def test_service_selects_pinned_route_for_exact_queued_task(tmp_path, task) -> None:
    store, queue_id, _source = _queued_store(tmp_path, task)
    calls = []
    routes = {
        "decision": {"model": "decision-teacher", "revision": "decision-r3"},
        "embedding": {"model": "nomic-teacher", "revision": "nomic-r5"},
        "preprocessing": {"model": "gemma-teacher", "revision": "gemma-r2"},
    }
    app = SimpleNamespace(
        model_pipeline=store,
        scheduler=SimpleNamespace(enqueue=lambda model, **kwargs: calls.append((model, kwargs))
                                  or SimpleNamespace(id=73)),
        runtime=SimpleNamespace(chat=lambda *_args, **_kwargs: pytest.fail("must wait for scheduler")),
        config={"training_capture": {"teacher": {"enabled": True, "by_task": routes}}},
    )

    result = schedule_teacher_queue_item(app, queue_id)

    assert result["status"] == "scheduled"
    assert calls[0][0] == routes[task]["model"]
    assert calls[0][1]["execute"] is not None


@pytest.mark.parametrize("routes", [
    {"decision": {"model": "m", "revision": "r"}},
    {"preprocessing": {"model": "m", "revision": " "}},
    {"preprocessing": {"model": "m", "revision": "r", "extra": True}},
    {"unknown": {"model": "m", "revision": "r"}},
])
def test_service_rejects_missing_or_malformed_task_route_before_enqueue(tmp_path, routes) -> None:
    store, queue_id, _source = _queued_store(tmp_path)
    calls = []
    app = SimpleNamespace(
        model_pipeline=store,
        scheduler=SimpleNamespace(enqueue=lambda *_args, **_kwargs: calls.append(True)),
        runtime=SimpleNamespace(chat=lambda *_args, **_kwargs: pytest.fail("must not chat")),
        config={"training_capture": {"teacher": {"enabled": True, "by_task": routes}}},
    )

    with pytest.raises(ValueError, match="teacher.by_task"):
        schedule_teacher_queue_item(app, queue_id)
    assert calls == []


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


def test_http_route_schedules_queue_without_running_teacher(tmp_path, monkeypatch) -> None:
    store, queue_id, _source = _queued_store(tmp_path)
    calls = []

    class Scheduler:
        def enqueue(self, model, **kwargs):
            calls.append((model, kwargs))
            return SimpleNamespace(id="scheduler-1")

    app = SimpleNamespace(
        model_pipeline=store,
        scheduler=Scheduler(),
        runtime=SimpleNamespace(chat=lambda *_args, **_kwargs: pytest.fail("teacher must wait for scheduler")),
        config={"training_capture": {"teacher": {
            "enabled": True, "model": "teacher-fixture", "revision": "local-r1",
        }}},
    )
    monkeypatch.setattr(http_server, "APP", app)
    handler = http_server.Handler.__new__(http_server.Handler)
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))
    path = "/api/model-training/teacher/run"

    assert select_http_routes("POST", path) == ("post_model_training_teacher_run_1",)
    assert select_post_handler(select_http_routes("POST", path)) == "_handle_post_model_training_teacher_run"
    handler._handle_post_model_training_teacher_run({"queue_id": queue_id})

    assert responses == [(202, {
        "success": True, "status": "scheduled", "queue_id": queue_id,
        "scheduler_job_id": "scheduler-1", "background": True,
    })]
    assert len(calls) == 1
    assert calls[0][1]["priority"] == 0
    assert calls[0][1]["background"] is True


def test_http_queue_route_lists_metadata_only_in_gaming_mode(tmp_path, monkeypatch) -> None:
    store, queue_id, _source = _queued_store(tmp_path)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(model_pipeline=store))
    handler = http_server.Handler.__new__(http_server.Handler)
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))
    path = "/api/model-training/teacher/queue"

    assert http_server._http_mode_policy("POST", path, {"action": "list"}) == "gaming_read"
    assert http_server._http_mode_policy("POST", path, {"action": "get"}) == "blocked"
    assert select_http_routes("POST", path) == ("post_model_training_teacher_queue_1",)
    assert select_post_handler(select_http_routes("POST", path)) == "_handle_post_model_training_teacher_queue"
    handler._handle_post_model_training_teacher_queue({"action": "list", "limit": 10})

    status, response = responses[0]
    assert status == 200
    assert response["success"] is True
    assert response["count"] == 1
    assert response["jobs"][0]["queue_id"] == queue_id
    assert "result" not in response["jobs"][0]


def test_teacher_run_route_is_blocked_in_gaming_mode() -> None:
    assert http_server._http_mode_policy("POST", "/api/model-training/teacher/run") == "blocked"


def test_service_recovers_expired_claim_but_rejects_live_claim(tmp_path) -> None:
    store, queue_id, source = _queued_store(tmp_path)
    claim = store.claim_teacher_job(queue_id, "old-worker", lease_seconds=10)
    calls = []

    class Scheduler:
        def enqueue(self, model, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(id=72)

    class Runtime:
        def model_digest(self, model, **kwargs):
            return "a" * 64

        def chat(self, model, **kwargs):
            return {"message": {"content": json.dumps(_proposal(source))}}

    app = SimpleNamespace(model_pipeline=store, scheduler=Scheduler(), runtime=Runtime(),
        config={"training_capture": {"teacher": {
            "enabled": True, "model": "teacher-4b", "revision": "a" * 64,
        }}})
    with pytest.raises(ValueError, match="not available"):
        schedule_teacher_queue_item(app, queue_id)
    assert not calls
    with store._connect() as db:
        db.execute("UPDATE teacher_queue SET lease_expires=0 WHERE queue_id=?", (queue_id,))
    assert schedule_teacher_queue_item(app, queue_id)["status"] == "scheduled"
    assert calls[0]["execute"]()["status"] == "verified"
    recovered = store.get_teacher_job(queue_id, retrieval_authorized=True)
    assert recovered["attempts"] == claim["attempts"] + 1
    assert recovered["revision"] > claim["revision"]
