import sqlite3
from types import SimpleNamespace

from local_ai_hub import http_api_get


def test_queue_status_exposes_only_control_metadata(monkeypatch):
    rows = [
        {"queue_id": "a" * 32, "task": "decision", "status": "queued", "revision": 1,
         "source": "private text"},
        {"queue_id": "bad", "task": "decision", "status": "queued", "revision": 1},
        {"queue_id": "b" * 32, "task": "decision", "status": [], "revision": 1},
    ]
    store = SimpleNamespace(list_teacher_queue=lambda **kwargs: rows)
    app = SimpleNamespace(model_pipeline=store, _model_training_pipeline_status=lambda: {
        "storage_status": "available", "teacher_queue_count": 3,
    })
    monkeypatch.setattr(http_api_get.services_module, "APP", app)
    handler = http_api_get.HttpGetMixin()
    responses = []
    handler._send = lambda code, body: responses.append(body)
    handler._handle_get_model_training_status({})
    assert responses[0]["teacher_queue"]["items"] == [
        {"queue_id": "a" * 32, "task": "decision", "status": "queued", "revision": 1}
    ]

    def unavailable(**kwargs):
        raise sqlite3.OperationalError("private path")

    store.list_teacher_queue = unavailable
    handler._handle_get_model_training_status({})
    assert responses[1]["teacher_queue"]["items"] is None
