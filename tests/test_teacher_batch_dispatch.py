from concurrent.futures import ThreadPoolExecutor
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.training_teacher_service import schedule_teacher_queue_batch, schedule_teacher_queue_item


def fixture():
    calls = []

    def enqueue(_model, **kwargs):
        job = SimpleNamespace(id=len(calls) + 1, done=threading.Event())
        calls.append((job, kwargs))
        return job

    store = SimpleNamespace(get_teacher_job=lambda key, **_: {"status": "queued", "task": "decision"} if key != "f" * 32 else None)
    app = SimpleNamespace(model_pipeline=store, scheduler=SimpleNamespace(enqueue=enqueue),
        runtime=SimpleNamespace(chat=lambda *_: None),
        config={"training_capture": {"teacher": {"enabled": True, "model": "fixture", "revision": "r1"}}})
    return app, calls


def test_batch_validates_ids_before_scheduling_and_reports_partial_results():
    app, calls = fixture()
    with pytest.raises(ValueError):
        schedule_teacher_queue_batch(app, ["a" * 32, "a" * 32])
    assert not calls
    result = schedule_teacher_queue_batch(app, ["a" * 32, "f" * 32, "b" * 32])
    assert result["scheduled_count"] == 2
    assert [row["status"] for row in result["results"]] == ["scheduled", "not_found", "scheduled"]
    assert all(call[1]["background"] and call[1]["priority"] == 0 for call in calls)
    for job, _ in calls:
        job.done.set()


def test_concurrent_single_and_batch_reuse_live_scheduler_handle():
    app, calls = fixture()
    key = "c" * 32
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: schedule_teacher_queue_item(app, key), range(32)))
    assert len(calls) == 1
    assert {row["scheduler_job_id"] for row in results} == {1}
    calls[0][0].done.set()
    assert schedule_teacher_queue_batch(app, [key])["scheduled_count"] == 1
    assert len(calls) == 2
    calls[1][0].done.set()


def test_teacher_repair_limit_matches_validator_before_scheduling():
    app, calls = fixture()
    app.config["training_capture"]["teacher"]["max_repairs"] = 4
    with pytest.raises(ValueError, match="max_repairs"):
        schedule_teacher_queue_item(app, "a" * 32)
    assert not calls


def test_disabled_teacher_never_schedules_batch():
    app, calls = fixture()
    app.config = {}
    with pytest.raises(PermissionError):
        schedule_teacher_queue_batch(app, ["a" * 32])
    assert not calls


def test_http_batch_uses_existing_operator_route(monkeypatch):
    from local_ai_hub import http_server
    app, calls = fixture()
    monkeypatch.setattr(http_server, "APP", app)
    handler = http_server.Handler.__new__(http_server.Handler)
    responses = []
    handler._send = lambda status, body: responses.append((status, body))
    handler._handle_post_model_training_teacher_run({"queue_ids": ["a" * 32]})
    assert responses[-1][0] == 202
    assert responses[-1][1]["scheduled_count"] == 1
    handler._handle_post_model_training_teacher_run({"queue_ids": ["a" * 32], "queue_id": "b" * 32})
    assert responses[-1][0] == 400
    assert len(calls) == 1
    calls[0][0].done.set()
