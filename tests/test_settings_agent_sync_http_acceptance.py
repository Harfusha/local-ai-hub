from __future__ import annotations

import json
from http.server import ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.request import Request, urlopen

import pytest

from local_ai_hub import agent_asset_sync, http_server


@pytest.mark.parametrize("action", ["update", "reset", "live_telemetry"])
def test_config_http_defers_agent_sync_until_active_generation(monkeypatch, tmp_path, action: str) -> None:
    config_path = str(tmp_path / "config.toml")
    app = SimpleNamespace(config={"_config_path": config_path},
                          telemetry=SimpleNamespace(mode="minimal") if action == "live_telemetry" else None,
                          logger=None)
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "operator_settings_patch", lambda requested: requested, raising=False)
    monkeypatch.setattr(http_server, "deep_merge", lambda _base, patch: {**_base, **patch})
    monkeypatch.setattr(http_server, "validate_config", lambda _config: None)
    monkeypatch.setattr(http_server, "_save_settings_with_revision", lambda *args, **kwargs: None, raising=False)
    monkeypatch.setattr(http_server, "_apply_live_debug_trace_toggle",
                        lambda *_args: action == "live_telemetry")
    monkeypatch.setattr(http_server, "_safe_config_file_label", lambda _path: "config.toml")
    monkeypatch.setattr(http_server, "load_config", lambda *_args, **_kwargs: {"reloaded": True})

    saved = []
    def save_with_revision(path, patch, *, reset=False, expected_revision=None):
        saved.append((path, patch, reset, expected_revision))
        return ("C:/temporary/runtime.toml", "a" * 64)

    def refresh(path, effective_config):
        saved.append(("sync", path, effective_config))
        raise AssertionError("settings persistence cannot publish agent assets")

    monkeypatch.setattr("local_ai_hub.http_admin._save_settings_with_revision", save_with_revision)
    monkeypatch.setattr(agent_asset_sync, "refresh_agent_assets_after_config_change", refresh)

    class TestHandler(http_server.Handler):
        def _begin_trace(self, *_args):
            return None

        def _validate_host_and_origin(self):
            return True

        def _require_authorized(self, *_args, **_kwargs):
            return True

        def _validate_payload(self, *_args):
            return None

        def log_message(self, _format, *_args):
            return None

    payload = {"action": "update" if action == "live_telemetry" else action}
    if action == "update":
        payload["settings"] = {"hardware.profile": "low"}
    elif action == "live_telemetry":
        payload["settings"] = {"telemetry.mode": "minimal"}

    server = ThreadingHTTPServer(("127.0.0.1", 0), TestHandler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        request = Request(
            f"http://127.0.0.1:{server.server_port}/api/config/update",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=5) as response:
            status = response.status
            body = json.loads(response.read())
    finally:
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()

    assert status == 200
    response = body
    assert response["success"] is True
    revision = "a" * 64
    assert response["revision"] == revision
    assert len(saved) == 1 and saved[0][2] is (action == "reset")
    if action == "live_telemetry":
        assert response["restart_required"] is False and response["applied_live"] is True
        assert response["agent_assets"] == {"status": "not_required_for_this_update",
                                             "settings_revision": revision, "published": False}
        assert "agent_assets_refresh" not in response
    else:
        assert response["restart_required"] is True
        assert response["agent_assets"] == {"status": "pending_restart_and_refresh",
                                             "settings_revision": revision, "published": False}
        assert response["agent_assets_refresh"] == {
            "skipped": True, "reason": "pending_restart_and_refresh",
            "settings_revision": revision, "published": False,
            "skills": {"skipped": True, "updated": []}, "policy": {"skipped": True},
        }
