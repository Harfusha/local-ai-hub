from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub import http_api_post
from local_ai_hub.http_api_post import HttpPostHelpersMixin
from local_ai_hub.http_route_registry import select_http_routes, select_post_handler
from local_ai_hub.http_server import _http_mode_policy
from local_ai_hub.model_pipeline import ModelPipelineStore


class _CaptureHandler(HttpPostHelpersMixin):
    def _send(self, status_code: int, payload: dict) -> None:
        self.sent = status_code, payload


def _store(tmp_path, state: str = "queued") -> ModelPipelineStore:
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    store.save_job("job-control", {"trainer": "synthetic", "role": "fixture"}, "a" * 64, state)
    return store


def _invoke(monkeypatch, store, payload):
    monkeypatch.setattr(http_api_post.services_module, "APP", SimpleNamespace(model_pipeline=store))
    handler = _CaptureHandler()
    handler._handle_post_model_training_control(payload)
    return handler.sent


def test_feedback_http_is_opt_in_unreviewed_and_blocked_in_gaming(tmp_path, monkeypatch):
    store = _store(tmp_path)
    sample = {
        "task_types": ["decision"], "role": "context_budget",
        "input": {"features": {"tokens": 100}}, "allowed_options": ["compact", "standard"],
        "contract_version": "laya-decision-v1", "group_id": "fixture",
        "provenance": {"source": "synthetic-fixture"}, "result": {"suggestion": "compact"},
    }
    record = store.record(sample, capture_authorized=True)
    payload = {
        "action": "feedback", "record_id": record["record_id"], "confirm_record_id": record["record_id"],
        "task": "decision", "correction": {"selected": "standard"},
        "reviewer": "fixture", "reason": "Synthetic correction",
    }
    path = "/api/model-training/teacher/queue"
    assert select_post_handler(select_http_routes("POST", path)) == "_handle_post_model_training_teacher_queue"
    assert _http_mode_policy("POST", path, payload) == "blocked"
    app = SimpleNamespace(model_pipeline=store, config={"training_capture": {"enabled": False}})
    monkeypatch.setattr(http_api_post.services_module, "APP", app)
    handler = _CaptureHandler()
    handler._handle_post_model_training_teacher_queue(payload)
    assert handler.sent[0] == 403
    app.config["training_capture"] = {"enabled": True, "mode": "personal"}
    invalid = store.record({**sample, "allowed_options": []}, capture_authorized=True)
    count = store.summary()["example_count"]
    handler._handle_post_model_training_teacher_queue({
        **payload, "record_id": invalid["record_id"], "confirm_record_id": invalid["record_id"],
    })
    assert handler.sent[0] == 400 and store.summary()["example_count"] == count
    handler._handle_post_model_training_teacher_queue({**payload, "confirm_record_id": "wrong"})
    assert handler.sent[0] == 400
    handler._handle_post_model_training_teacher_queue(payload)
    status, body = handler.sent
    assert status == 200 and body["feedback"]["teacher"]["status"] == "queued"
    corrected = store.get_record(body["feedback"]["record_id"], retrieval_authorized=True)
    assert corrected["stage"] == "normalized"
    assert corrected["sample"]["feedback"]["reviewer"] == "http-client:fixture"
    assert store.get_record(record["record_id"], retrieval_authorized=True)["stage"] == "raw"
    handler._handle_post_model_training_teacher_queue(payload)
    assert handler.sent[1]["feedback"]["teacher"]["queue_id"] == body["feedback"]["teacher"]["queue_id"]


def test_control_route_is_registered_and_gaming_allows_exact_lightweight_controls() -> None:
    path = "/api/model-training/control"
    route_ids = select_http_routes("POST", path)
    assert select_post_handler(route_ids) == "_handle_post_model_training_control"
    for operation in ("pause", "resume", "cancel"):
        assert _http_mode_policy("POST", path, {
            "job_id": "job-control", "operation": operation, "expected_revision": 1,
        }) == "existing_job"
    assert _http_mode_policy("POST", path, {"operation": "start"}) == "blocked"
    assert _http_mode_policy("POST", path, ["job_id", "operation", "expected_revision"]) == "blocked"


def test_queued_pause_resume_cancel_use_revision_fences_without_starting_work(tmp_path, monkeypatch):
    store = _store(tmp_path)

    status, body = _invoke(monkeypatch, store, {
        "job_id": "job-control", "operation": "pause", "expected_revision": 1,
    })
    assert status == 200 and body["job"]["state"] == "paused"
    assert store.get_job("job-control")["revision"] == 2

    status, body = _invoke(monkeypatch, store, {
        "job_id": "job-control", "operation": "resume", "expected_revision": 2,
    })
    assert status == 200 and body["job"]["state"] == "queued"
    assert store.get_job("job-control")["revision"] == 3

    status, body = _invoke(monkeypatch, store, {
        "job_id": "job-control", "operation": "cancel", "expected_revision": 3,
    })
    assert status == 200 and body["job"]["state"] == "cancelled"


def test_running_control_stays_running_and_stale_revision_is_rejected(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.save_job("job-control", {"trainer": "synthetic", "role": "fixture"},
                   "a" * 64, "running", expected_revision=1)

    status, body = _invoke(monkeypatch, store, {
        "job_id": "job-control", "operation": "cancel", "expected_revision": 2,
    })
    assert status == 200
    assert body["job"] == {
        "job_id": "job-control", "state": "running", "revision": 3,
        "control_request": "cancel", "reused": False, "requested_operation": "cancel",
    }
    assert store.get_job("job-control")["state"] == "running"

    status, body = _invoke(monkeypatch, store, {
        "job_id": "job-control", "operation": "pause", "expected_revision": 2,
    })
    assert status == 409 and body["success"] is False
    assert store.get_job("job-control")["control_request"] == "cancel"


def test_control_rejects_malformed_requests_missing_store_and_missing_job(tmp_path, monkeypatch):
    store = _store(tmp_path)
    for payload in (
        {"job_id": "job-control", "operation": "pause", "expected_revision": True},
        {"job_id": "job-control", "operation": "start", "expected_revision": 1},
        {"job_id": "job-control", "operation": "pause", "expected_revision": 1, "extra": 1},
        ["job_id", "operation", "expected_revision"],
    ):
        status, body = _invoke(monkeypatch, store, payload)
        assert status == 400 and body["success"] is False

    empty_store = ModelPipelineStore(tmp_path / "empty.sqlite")
    status, body = _invoke(monkeypatch, empty_store, {
        "job_id": "missing-job", "operation": "cancel", "expected_revision": 1,
    })
    assert status == 404 and body["success"] is False

    monkeypatch.setattr(http_api_post.services_module, "APP", SimpleNamespace())
    handler = _CaptureHandler()
    handler._handle_post_model_training_control({
        "job_id": "job-control", "operation": "pause", "expected_revision": 1,
    })
    assert handler.sent[0] == 503
    assert handler.sent[1]["success"] is False
