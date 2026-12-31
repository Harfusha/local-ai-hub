from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from local_ai_hub.recipe_nomic_settings_http import handle_nomic_settings


def handler():
    return SimpleNamespace(_authorization_actor="local", _loopback_client=lambda: True,
        _journal_request_id="a" * 32, _journal_finished=False,
        headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Cancel-On-Disconnect": "1",
                 "X-LocalAI-Request-ID": "a" * 32})


def payload(action, request):
    return {"action": "qualified_nomic_cpu_settings", "confirm": True, "run_id": "a" * 32,
            "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            "settings_action": action, "settings_request": request}


def test_nomic_apply_requires_local_journal_and_revalidates_owned_evidence(tmp_path, monkeypatch):
    from local_ai_hub import http_server, recipe_stock_activation_evidence as evidence, state_paths

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={
        "_config_path": str(tmp_path / "hub.toml"), "recipe_discovery": {"trusted_public_keys": ["key"]}}))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    calls = []
    monkeypatch.setattr(evidence, "apply_owned_nomic_cpu_config",
                        lambda *a, **k: calls.append((a, k)) or {"runtime_active": False})
    request = {"qualified_version": "b" * 64, "install_receipt_sha256": "c" * 64,
               "expected_plan_sha256": "d" * 64, "expected_projection_sha256": "e" * 64,
               "url": "http://127.0.0.1:1234", "verify_local_files": True}
    h = handler()
    h.headers["Origin"] = "https://example.org"
    assert handle_nomic_settings(h, payload("apply", request))["status_code"] == 403
    h.headers.pop("Origin")
    h._journal_finished = True
    assert handle_nomic_settings(h, payload("apply", request))["status_code"] == 400
    h._journal_finished = False
    assert handle_nomic_settings(h, payload("apply", request))["runtime_active"] is False
    assert len(calls) == 1
    assert calls[0][1]["settings_write_authorized"] is True
    assert calls[0][1]["trusted_public_keys"] == ("key",)
    assert "verify_local_files" not in calls[0][1]


def test_nomic_rollback_is_revision_receipt_bound(tmp_path, monkeypatch):
    from local_ai_hub import http_server, recipe_stock_activation as activation

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"_config_path": str(tmp_path / "hub.toml")}))
    calls = []
    monkeypatch.setattr(activation, "rollback_qualified_nomic_cpu_config",
                        lambda *a, **k: calls.append((a, k)) or "f" * 64)
    request = {"receipt": {"receipt_sha256": "b" * 64}, "expected_receipt_sha256": "b" * 64}
    result = handle_nomic_settings(handler(), payload("rollback", request))
    assert result["status"] == "settings_restored"
    assert calls[0][1] == {"expected_receipt_sha256": "b" * 64, "rollback_authorized": True}
    assert not result["runtime_active"]
