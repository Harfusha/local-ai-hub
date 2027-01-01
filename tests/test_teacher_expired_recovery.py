import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.training_teacher_service import schedule_expired_teacher_batch
from test_training_teacher_service import _queued_store


def test_expired_recovery_uses_scheduler_and_fenced_claim(tmp_path):
    store, queue_id, _ = _queued_store(tmp_path)
    original = store.claim_teacher_job(queue_id, "old-worker", lease_seconds=10)
    calls = []

    def enqueue(model, **kwargs):
        calls.append((model, kwargs))
        return SimpleNamespace(id=1, done=threading.Event())

    app = SimpleNamespace(
        model_pipeline=store, scheduler=SimpleNamespace(enqueue=enqueue),
        runtime=SimpleNamespace(model_digest=lambda *_a, **_kw: "a" * 64,
                                chat=lambda *_a, **_kw: pytest.fail("no inference in recovery test")),
        config={"training_capture": {"teacher": {"enabled": True, "model": "fixture",
                                                 "revision": "a" * 64}}},
    )
    with pytest.raises(PermissionError):
        schedule_expired_teacher_batch(app)
    assert schedule_expired_teacher_batch(app, confirm=True)["scheduled_count"] == 0
    with store._connect() as db:
        db.execute("UPDATE teacher_queue SET lease_expires=0 WHERE queue_id=?", (queue_id,))
    result = schedule_expired_teacher_batch(app, confirm=True)
    assert result["scheduled_count"] == 1
    assert result["results"][0]["queue_id"] == queue_id
    assert len(calls) == 1
    assert schedule_expired_teacher_batch(app, confirm=True)["scheduled_count"] == 0
    assert store.get_teacher_job(queue_id, retrieval_authorized=True)["revision"] == original["revision"]


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"offset": -1}, {"task": "unknown"}])
def test_expired_recovery_rejects_invalid_bounds(kwargs):
    app = SimpleNamespace(config={"training_capture": {"teacher": {"enabled": True}}})
    with pytest.raises(ValueError):
        schedule_expired_teacher_batch(app, confirm=True, **kwargs)


def test_http_recovery_requires_confirmation_and_rejects_extra_fields(monkeypatch):
    from local_ai_hub import http_server

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}))
    handler = http_server.Handler.__new__(http_server.Handler)
    responses = []
    handler._send = lambda status, body: responses.append((status, body))
    handler._handle_post_model_training_teacher_run({"action": "schedule_expired"})
    assert responses[-1][0] == 403
    handler._handle_post_model_training_teacher_run({"action": "schedule_expired", "confirm": True, "extra": 1})
    assert responses[-1][0] == 400
