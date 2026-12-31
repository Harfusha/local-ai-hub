from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from local_ai_hub import recipe_preprocessing_activation as activation
from local_ai_hub import state_paths
from local_ai_hub.recipe_preprocessing_settings_http import handle_preprocessing_settings


def _handler():
    return SimpleNamespace(_authorization_actor="local", _loopback_client=lambda: True,
        _journal_request_id="a" * 32, _journal_finished=False,
        headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Cancel-On-Disconnect": "1",
                 "X-LocalAI-Request-ID": "a" * 32})


def _payload(action, request):
    return {"action": "qualified_cpu_preprocessing_settings", "confirm": True, "run_id": "a" * 32,
            "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            "settings_action": action, "settings_request": request}


def test_settings_are_local_journaled_and_dispatched_to_revision_owner(tmp_path, monkeypatch):
    from local_ai_hub import http_server

    path = tmp_path / "hub.toml"
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"_config_path": str(path)}))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_kw: tmp_path)
    calls = []
    monkeypatch.setattr(activation, "preview_preprocessing_activation",
        lambda *a, **kw: calls.append(("preview", a, kw)) or {"projection_sha256": "d" * 64})
    monkeypatch.setattr(activation, "apply_preprocessing_activation",
        lambda *a, **kw: calls.append(("apply", a, kw)) or {"status": "pending_activation"})
    monkeypatch.setattr(activation, "rollback_preprocessing_activation",
        lambda *a, **kw: calls.append(("rollback", a, kw)) or {"status": "settings_restored"})
    request = {"expected_plan_sha256": "b" * 64, "install_receipt_sha256": "c" * 64, "memory_limit_mib": 4096}
    handler = _handler()
    handler.headers["Origin"] = "https://example.org"
    assert handle_preprocessing_settings(handler, _payload("preview", request))["status_code"] == 403
    handler = _handler()
    handler._journal_finished = True
    assert handle_preprocessing_settings(handler, _payload("apply", request))["error_code"] == "recipe_cpu_durable_request_required"
    handler = _handler()
    assert handle_preprocessing_settings(handler, _payload("preview", request))["success"]
    assert not handle_preprocessing_settings(handler, _payload("apply", request))["success"]
    assert handle_preprocessing_settings(handler, _payload("apply", {**request, "expected_projection_sha256": "d" * 64}))["success"]
    assert handle_preprocessing_settings(handler, _payload("rollback", {"receipt": {"receipt_sha256": "e" * 64}}))["success"]
    assert [row[0] for row in calls] == ["preview", "apply", "rollback"]
    assert calls[1][2]["settings_write_authorized"] is True
    assert calls[2][2]["settings_write_authorized"] is True


def test_uncertain_write_is_never_reported_as_not_started(tmp_path, monkeypatch):
    from local_ai_hub import http_server

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"_config_path": str(tmp_path / "hub.toml")}))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_kw: tmp_path)
    def failed(*_a, **_kw):
        raise OSError("write failed")
    monkeypatch.setattr(activation, "apply_preprocessing_activation", failed)
    request = {"expected_plan_sha256": "b" * 64, "install_receipt_sha256": "c" * 64,
               "expected_projection_sha256": "d" * 64, "memory_limit_mib": 4096}
    result = handle_preprocessing_settings(_handler(), _payload("apply", request))
    assert result["outcome_unknown"] and not result.get("operation_not_started")
