from __future__ import annotations

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_server import _async_job_http_status
from local_ai_hub.http_api_auth import HttpAuthorizationMixin


def test_async_job_inventory_http_payload_is_accepted():
    HttpAuthorizationMixin._validate_payload("/api/async-jobs", {
        "action": "inventory",
        "root": "C:/repo",
        "state": "",
        "job_action": "",
        "since_seconds": 0,
        "limit": 50,
        "offset": 0,
        "sort": "created_at",
        "descending": True,
    })


@pytest.mark.parametrize("field, value", [
    ("state", "unknown"),
    ("job_action", "unknown"),
    ("since_seconds", True),
    ("limit", 101),
    ("offset", -1),
    ("sort", "payload"),
    ("descending", 1),
])
def test_async_job_inventory_http_payload_rejects_invalid_filters(field, value):
    payload = {"action": "inventory", "root": "C:/repo", field: value}
    with pytest.raises(http_server.RequestBodyError):
        HttpAuthorizationMixin._validate_payload("/api/async-jobs", payload)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ({"success": False, "status_code": 423, "retryable": True}, 423),
        ({"success": False, "state": "rejected", "retryable": True}, 429),
        ({"success": False, "state": "conflict", "conflict": True}, 409),
        ({"success": False, "state": "expired"}, 410),
        ({"success": False, "state": "expired", "idempotent_replay": True}, 410),
        ({"success": False, "state": "cancelled", "idempotent_replay": True}, 409),
        ({"success": False, "state": "outcome_unknown", "idempotent_replay": True}, 409),
        ({"success": False, "state": "failed", "idempotent_replay": True}, 409),
        ({"success": False, "state": "failed", "idempotent_replay": True, "status_code": 422}, 422),
        ({"success": False, "state": "failed", "idempotent_replay": True, "status_code": 500}, 500),
        ({"success": False, "state": "failed", "idempotent_replay": True, "error_code": "local_model_error"}, 502),
        ({"success": True, "state": "done", "idempotent_replay": True}, 200),
        ({"success": False, "error": "async job not found", "terminal": True, "retryable": False}, 404),
        ({"success": True, "state": "queued"}, 200),
        ({"success": False, "status_code": True}, 200),
    ],
)
def test_async_job_http_status_preserves_contract(response, expected):
    assert _async_job_http_status(response) == expected


def test_async_job_http_status_defaults_for_non_mapping_result():
    assert _async_job_http_status(["not", "a", "mapping"]) == 200


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        ({"success": False, "error_code": "model_output_truncated", "retryable": False}, 422),
        ({"success": False, "error_code": "local_model_error", "retryable": False}, 502),
        ({"success": False, "error_code": "gpu_reserved", "retryable": False}, 503),
        ({"success": False, "error_code": "review_diff_fragment_exceeds_budget", "retryable": False}, 422),
        ({"success": False, "error_code": "invalid_project_configuration", "retryable": False}, 400),
        ({"success": False, "error_code": "migration_database_missing", "retryable": False}, 404),
        ({"success": False, "error_code": "package_manifest_unavailable", "retryable": False}, 422),
        ({"success": False, "error_code": "gpu_lease_conflict", "retryable": False}, 409),
        ({"success": False, "error_code": "gpu_outcome_unknown", "retryable": False}, 409),
    ],
)
def test_semantic_model_failures_use_client_or_upstream_status(response, expected):
    status, body = http_server._api_result_http_response(response)

    assert status == expected
    assert body["status_code"] == expected


def test_async_submit_emits_explicit_admission_status(monkeypatch):
    response = {
        "success": False,
        "state": "rejected",
        "status_code": 423,
        "retryable": True,
        "error": "accelerator release is still in progress",
    }

    class Jobs:
        ACTIONS = {"reason"}

        @staticmethod
        def submit(_action, _payload):
            return dict(response)

    class App:
        async_jobs = Jobs()

    monkeypatch.setattr(http_server, "APP", App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    handler.responses = []
    handler._send = lambda status, payload: handler.responses.append((status, payload))

    http_server.Handler._handle_post_async_jobs(
        handler, {"action": "submit", "job_action": "reason"}
    )

    assert handler.responses == [(423, {**response, "status_code": 423})]


def test_async_submit_keeps_journal_header_out_of_idempotency_payload(monkeypatch):
    submitted = {}

    class Jobs:
        ACTIONS = {"reason"}

        @staticmethod
        def submit(action, payload):
            submitted.update(action=action, payload=dict(payload))
            return {"success": True, "job_id": "job-1", "state": "queued"}

    class App:
        async_jobs = Jobs()

    monkeypatch.setattr(http_server, "APP", App())
    handler = object.__new__(http_server.Handler)
    handler.headers = {"X-LocalAI-Request-ID": "journal-id"}
    handler.responses = []
    handler._send = lambda status, payload: handler.responses.append((status, payload))

    http_server.Handler._handle_post_async_jobs(
        handler, {"action": "submit", "job_action": "reason"}
    )

    assert handler.responses[0][0] == 200
    assert submitted["action"] == "reason"
    assert "request_id" not in submitted["payload"]
