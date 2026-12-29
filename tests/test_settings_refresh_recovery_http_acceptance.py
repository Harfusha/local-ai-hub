from __future__ import annotations

import hashlib
import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest

from local_ai_hub import agent_asset_sync, http_server
from local_ai_hub.config import load_config, save_runtime_overrides
from local_ai_hub.generator import generate_skill_markdown


@pytest.mark.parametrize("action", ["update", "reset"])
def test_committed_settings_survive_refresh_failure_and_restart(tmp_path: Path, monkeypatch, action):
    config = tmp_path / "config.toml"
    config.write_text('[local_ai_hub]\nconfig_schema_version = 1\n[hardware]\nprofile = "balanced"\n',
                      encoding="utf-8")
    base = config.read_bytes()
    if action == "reset":
        save_runtime_overrides(config, {"hardware": {"profile": "low"}})
    overrides = config.with_name("config.runtime.toml")

    def reload_config():
        return load_config(config, probe_hardware=False, include_capability_evidence=False)

    def revision():
        return hashlib.sha256(overrides.read_bytes() if overrides.exists() else b"").hexdigest()

    app = SimpleNamespace(config=reload_config(), telemetry=None, logger=None)
    monkeypatch.setattr(http_server, "APP", app)
    skill = tmp_path / "SKILL.md"
    skill.write_text(generate_skill_markdown(app.config), encoding="utf-8")
    old_skill = skill.read_bytes()
    fail = True

    def refresh_skills(effective):
        if fail:
            raise PermissionError("injected asset write failure")
        skill.write_text(generate_skill_markdown(effective), encoding="utf-8")
        return {"updated": ["SKILL.md"]}

    refresh = agent_asset_sync.refresh_agent_assets_after_config_change
    monkeypatch.setattr(agent_asset_sync, "refresh_installed_skills", refresh_skills)
    monkeypatch.setattr(agent_asset_sync, "refresh_agent_assets_after_config_change",
                        lambda path, effective: refresh(path, effective, apply_policy=False))

    class Handler(http_server.Handler):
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

    def post(port, expected):
        payload = {"action": action, "expected_revision": expected}
        if action == "update":
            payload["settings"] = {"hardware.profile": "low"}
        connection = HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            connection.request("POST", "/api/config/update", json.dumps(payload),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            status, result = post(server.server_port, revision())
            assert status == 200 and result["success"] and result["restart_required"], result
            assert result["agent_assets_refresh"]["skills"]["error"] == "PermissionError"
            assert config.read_bytes() == base
            assert result["revision"] == revision()
            assert skill.read_bytes() == old_skill
            expected_profile = "low" if action == "update" else "balanced"
            assert reload_config()["hardware"]["profile"] == expected_profile
            assert app.config["hardware"]["profile"] != expected_profile

            # Simulate restart, then retry after repairing asset permissions.
            app.config = reload_config()
            fail = False
            status, retried = post(server.server_port, result["revision"])
            assert status == 200 and retried["success"], retried
            assert retried["agent_assets_refresh"]["skills"]["updated"] == ["SKILL.md"]
            assert skill.read_text(encoding="utf-8") == generate_skill_markdown(reload_config())
            assert config.read_bytes() == base
        finally:
            server.shutdown()
            worker.join(5)
