import pytest
from types import SimpleNamespace

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_queue_controls import control_teacher_queue


@pytest.fixture
def queued(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    record = store.record({
        "input": {"source": "A local source fixture with a named function."},
        "contract_version": "fixture-v1",
        "model_version": "fixture",
        "provenance": {"source": "synthetic-fixture"},
        "group_id": "fixture-group",
        "task_types": ["preprocessing"],
    }, capture_authorized=True)
    job = store.enqueue_teacher(record["record_id"], "preprocessing", capture_authorized=True)
    return store, job["queue_id"], job["revision"]


def _control(store, queue_id, revision, operation):
    return control_teacher_queue(store, queue_id=queue_id, operation=operation,
                                 expected_revision=revision, confirm=operation)


def test_pause_resume_cancel_are_revision_fenced_and_persistent(queued):
    store, queue_id, revision = queued
    paused = _control(store, queue_id, revision, "pause")
    assert paused["status"] == "paused"
    with pytest.raises(ValueError):
        _control(store, queue_id, revision, "resume")
    resumed = _control(store, queue_id, paused["revision"], "resume")
    assert resumed["status"] == "queued"
    cancelled = _control(store, queue_id, resumed["revision"], "cancel")
    assert store.get_teacher_job(queue_id, retrieval_authorized=True)["status"] == "cancelled"
    with pytest.raises(ValueError):
        _control(store, queue_id, cancelled["revision"], "resume")


def test_running_worker_cannot_be_interrupted_and_confirmation_is_required(queued):
    store, queue_id, revision = queued
    with pytest.raises(ValueError):
        control_teacher_queue(store, queue_id=queue_id, operation="cancel",
                              expected_revision=revision, confirm="pause")
    claim = store.claim_teacher_job(queue_id, "fixture-worker")
    for operation in ("pause", "resume", "cancel", "requeue"):
        with pytest.raises(ValueError):
            _control(store, queue_id, claim["revision"], operation)
    assert store.get_teacher_job(queue_id, retrieval_authorized=True)["status"] == "running"


def test_http_control_requires_exact_fields_and_returns_conflicts(queued, monkeypatch):
    from local_ai_hub import http_api_post

    store, queue_id, revision = queued
    monkeypatch.setattr(http_api_post, "services_module", SimpleNamespace(APP=SimpleNamespace(model_pipeline=store)))

    class Handler(http_api_post.HttpPostHelpersMixin):
        def _send(self, code, body):
            self.response = code, body

    handler = Handler()
    request = {"action": "control", "queue_id": queue_id, "operation": "pause",
               "expected_revision": revision, "confirm": "pause"}
    handler._handle_post_model_training_teacher_queue({**request, "extra": True})
    assert handler.response[0] == 400
    handler._handle_post_model_training_teacher_queue(request)
    assert handler.response[0] == 200 and handler.response[1]["status"] == "paused"
    handler._handle_post_model_training_teacher_queue(request)
    assert handler.response[0] == 409
