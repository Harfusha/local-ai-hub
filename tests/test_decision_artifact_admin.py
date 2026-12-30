from __future__ import annotations

import http.client
import json
from urllib.parse import urlsplit

from tests.test_http_route_operation_acceptance import running_http_hub


def _request(base_url, payload, *, headers=None):
    endpoint = urlsplit(base_url)
    connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=10)
    request_headers = {"Content-Type": "application/json", "X-LocalAI-Client": "desktop"}
    if headers:
        request_headers.update(headers)
    try:
        connection.request("POST", "/api/models/manage", body=json.dumps(payload), headers=request_headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _activate_payload(**overrides):
    value = {
        "action": "activate_decision_candidate",
        "role": "context_budget",
        "artifact_path": "model-training/context_budget.candidate.json",
        "qualification_path": "model-training/context_budget.qualification.json",
        "contract_version": "laya-decision-v1",
        "operator_reason": "reviewed paired candidate",
        "expected_revision": 3,
        "confirm_role": "context_budget",
    }
    value.update(overrides)
    return value


def test_local_admin_api_dispatches_activate_with_exact_cas_and_confirmation(running_http_hub, monkeypatch):
    from local_ai_hub import decision_artifacts

    base_url, app = running_http_hub
    calls = []

    def activate(state_dir, **kwargs):
        calls.append((state_dir, kwargs))
        return {"revision": 4, "role": kwargs["role"], "artifact_sha256": "a" * 64,
                "qualification_id": "b" * 64}

    monkeypatch.setattr(decision_artifacts, "activate_candidate", activate)
    status, result = _request(base_url, _activate_payload())

    assert status == 200 and result["success"] is True
    assert result["action"] == "activate_decision_candidate"
    assert isinstance(result.get("request_id"), str) and result["request_id"]
    assert "artifact_path" not in result and "qualification_path" not in result and "sample" not in result
    assert calls == [(app.config["server"]["state_dir"], {
        "role": "context_budget",
        "artifact_path": "model-training/context_budget.candidate.json",
        "qualification_path": "model-training/context_budget.qualification.json",
        "contract_version": "laya-decision-v1",
        "operator_reason": "reviewed paired candidate",
        "operator_approved": True,
        "expected_revision": 3,
    })]


def test_local_admin_api_dispatches_rollback_with_exact_cas_and_confirmation(running_http_hub, monkeypatch):
    from local_ai_hub import decision_artifacts

    base_url, app = running_http_hub
    calls = []

    def rollback_role(state_dir, **kwargs):
        calls.append((state_dir, kwargs))
        return {"revision": 5, "role": kwargs["role"], "restored_revision": kwargs["target_revision"],
                "active": True}

    monkeypatch.setattr(decision_artifacts, "rollback_role", rollback_role)
    payload = {
        "action": "rollback_decision_role", "role": "context_budget", "target_revision": 2,
        "expected_revision": 4, "operator_reason": "restore reviewed version", "confirm_role": "context_budget",
    }
    status, result = _request(base_url, payload)

    assert status == 200 and result["success"] is True
    assert result["action"] == "rollback_decision_role"
    assert isinstance(result.get("request_id"), str) and result["request_id"]
    assert calls == [(app.config["server"]["state_dir"], {
        "role": "context_budget", "target_revision": 2, "expected_revision": 4,
        "operator_reason": "restore reviewed version",
    })]


def test_decision_admin_rejects_non_desktop_or_cross_origin_request(running_http_hub, monkeypatch):
    from local_ai_hub import decision_artifacts

    base_url, _app = running_http_hub
    calls = []
    monkeypatch.setattr(decision_artifacts, "activate_candidate", lambda *a, **k: calls.append((a, k)))
    status, result = _request(base_url, _activate_payload(), headers={"X-LocalAI-Client": "cli"})
    assert status == 403 and result["error_code"] == "decision_artifact_local_operator_required"
    status, result = _request(base_url, _activate_payload(), headers={"Origin": "https://example.invalid"})
    assert status == 403
    assert calls == []


def test_decision_admin_requires_exact_schema_and_role_confirmation(running_http_hub, monkeypatch):
    from local_ai_hub import decision_artifacts

    base_url, _app = running_http_hub
    calls = []
    monkeypatch.setattr(decision_artifacts, "activate_candidate", lambda *a, **k: calls.append((a, k)))

    status, malformed = _request(base_url, _activate_payload(extra="rejected"))
    assert status == 400 and malformed["error_code"] == "decision_artifact_request_invalid"
    assert malformed["operation_not_started"] is True

    status, mismatch = _request(base_url, _activate_payload(confirm_role="retrieval"))
    assert status == 403 and mismatch["error_code"] == "decision_artifact_role_confirmation_required"

    status, bad_revision = _request(base_url, _activate_payload(expected_revision=True))
    assert status == 400 and bad_revision["error_code"] == "decision_artifact_request_invalid"
    status, blank_reason = _request(base_url, _activate_payload(operator_reason="   "))
    assert status == 400 and blank_reason["error_code"] == "decision_artifact_request_invalid"
    assert calls == []


def test_decision_admin_rejects_rollback_confirmation_and_extra_fields(running_http_hub, monkeypatch):
    from local_ai_hub import decision_artifacts

    base_url, _app = running_http_hub
    calls = []
    monkeypatch.setattr(decision_artifacts, "rollback_role", lambda *a, **k: calls.append((a, k)))
    base = {
        "action": "rollback_decision_role", "role": "context_budget", "target_revision": 2,
        "expected_revision": 4, "operator_reason": "restore reviewed version", "confirm_role": "wrong",
    }
    status, mismatch = _request(base_url, base)
    assert status == 403 and mismatch["error_code"] == "decision_artifact_role_confirmation_required"
    base["confirm_role"] = "context_budget"
    base["unexpected"] = True
    status, extra = _request(base_url, base)
    assert status == 400 and extra["error_code"] == "decision_artifact_request_invalid"
    assert calls == []
