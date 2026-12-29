from __future__ import annotations

import hashlib
import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest

from local_ai_hub import agent_asset_sync, http_server, operator_settings_contracts
from local_ai_hub.config import load_config


def test_http_settings_revision_survives_reload_and_protects_prior_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = tmp_path / "config.toml"
    overrides = tmp_path / "config.runtime.toml"
    header = b"[local_ai_hub]\nconfig_schema_version = 1\n[hardware]\n"
    original = header + b'profile = "balanced"\nauto_tune = true\n'
    config.write_bytes(original)
    overrides.write_bytes(header + b"auto_tune = false\n")
    prior_revision = hashlib.sha256(overrides.read_bytes()).hexdigest()

    def reload_config():
        return load_config(config, probe_hardware=False, include_capability_evidence=False)

    app = SimpleNamespace(config=reload_config(), telemetry=None, logger=None)
    monkeypatch.setattr(http_server, "APP", app)
    refreshed = []

    def record_refresh(path, effective):
        assert Path(path) == config
        refreshed.append(effective["hardware"]["profile"])
        return {"skipped": True}

    monkeypatch.setattr(agent_asset_sync, "refresh_agent_assets_after_config_change", record_refresh)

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

    def post(action, revision, **extra):
        payload = {"action": action, "expected_revision": revision, **extra}
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            connection.request(
                "POST", "/api/config/update", json.dumps(payload), {"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def get_saved_profile():
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            connection.request("GET", "/api/config")
            response = connection.getresponse()
            assert response.status == 200
            provenance = json.loads(response.read())["settings_provenance"]
        finally:
            connection.close()
        profile = next(row for row in provenance["entries"] if row["key"] == "hardware.profile")
        return profile["saved_override"], provenance["revision"]

    with ThreadingHTTPServer(("127.0.0.1", 0), TestHandler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        worker.start()
        try:
            status, update = post("update", prior_revision, settings={"hardware.profile": "low"})
            assert status == 200 and update["success"], update
            persisted = overrides.read_bytes()
            revision = hashlib.sha256(persisted).hexdigest()
            assert update["revision"] == revision != prior_revision
            assert config.read_bytes() == original
            hardware = reload_config()["hardware"]
            assert hardware["profile"] == "low"
            assert hardware["auto_tune"] is False

            for action, extra in (("update", {"settings": {"hardware.profile": "high"}}), ("reset", {})):
                status, conflict = post(action, prior_revision, **extra)
                assert status == 409 and conflict["error_code"] == "revision_conflict", conflict
                assert overrides.read_bytes() == persisted
                assert config.read_bytes() == original

            # A user edit can leave a bad base value masked by the saved override.
            app.config = reload_config()
            active = app.config
            invalid_base = original.replace(b'"balanced"', b'"invalid-profile"')
            config.write_bytes(invalid_base)
            status, rejected = post("reset", revision)
            assert status == 400 and rejected["success"] is False, rejected
            assert rejected["failure_stage"] == "reload"
            assert rejected["error_code"] == "config_update_rejected"
            assert config.read_bytes() == invalid_base
            assert overrides.read_bytes() == persisted
            assert app.config is active and active["hardware"]["profile"] == "low"
            assert reload_config()["hardware"]["profile"] == "low"
            assert refreshed == []

            config.write_bytes(original)
            unlink = Path.unlink

            def deny_override_unlink(path, *args, **kwargs):
                if path == overrides:
                    raise PermissionError(f"cannot unlink {path}")
                return unlink(path, *args, **kwargs)

            with monkeypatch.context() as blocked:
                blocked.setattr(Path, "unlink", deny_override_unlink)
                status, failed = post("reset", revision)
            assert status == 400 and failed["success"] is False, failed
            assert failed["failure_stage"] == "persistence"
            assert failed["error_code"] == "config_update_rejected"
            assert failed["error_type"] == "PermissionError"
            assert failed["terminal"] is True and failed["retryable"] is False
            assert str(tmp_path) not in str(failed["error"])
            assert config.read_bytes() == original
            assert overrides.read_bytes() == persisted
            assert app.config is active and active["hardware"]["profile"] == "low"
            assert refreshed == []

            # After correcting permissions the operator reloads before retrying.
            saved_profile, recovered_revision = get_saved_profile()
            assert saved_profile == "low" and recovered_revision == revision
            status, reset = post("reset", recovered_revision)
            assert status == 200 and reset["success"] and reset["reset"], reset
            assert reset["revision"] == hashlib.sha256(b"").hexdigest()
            assert not overrides.exists()
            assert config.read_bytes() == original
            hardware = reload_config()["hardware"]
            assert hardware["profile"] == "balanced"
            assert hardware["auto_tune"] is True
            assert refreshed == []

            # Replace the overrides between parsing and returning the GET response.
            # Its revision must still name the snapshot shown to the operator.
            overrides.write_bytes(persisted)
            competing = header + b'profile = "high"\n'
            project = operator_settings_contracts.operator_settings_provenance

            def replace_during_projection(**kwargs):
                replacement = tmp_path / "replacement.toml"
                replacement.write_bytes(competing)
                replacement.replace(overrides)
                return project(**kwargs)

            monkeypatch.setattr(
                operator_settings_contracts, "operator_settings_provenance", replace_during_projection,
            )
            saved_profile, snapshot_revision = get_saved_profile()
            assert saved_profile == "low" and snapshot_revision == revision
            assert overrides.read_bytes() == competing
            status, conflict = post("reset", snapshot_revision)
            assert status == 409 and conflict["error_code"] == "revision_conflict"
            assert overrides.read_bytes() == competing
            assert refreshed == []

            # Multiple saves may await restart. Validation must include all persisted
            # changes while the active config and agent assets stay put.
            snapshots = []
            validate = http_server.validate_config

            def observe_validation(effective):
                validate(effective)
                snapshots.append(effective)

            with monkeypatch.context() as pending:
                pending.setattr(http_server, "validate_config", observe_validation)
                revision = hashlib.sha256(competing).hexdigest()
                status, first = post("update", revision, settings={"hardware.profile": "low"})
                assert status == 200 and first["restart_required"], first
                status, second = post("update", first["revision"], settings={"features.repo": False})
                assert status == 200 and second["restart_required"], second
            assert snapshots[-1]["hardware"]["profile"] == "low"
            assert snapshots[-1]["features"]["repo"] is False
            assert reload_config()["hardware"]["profile"] == "low"
            assert reload_config()["features"]["repo"] is False
            assert refreshed == []
            assert app.config is active and active["hardware"]["profile"] == "low"
        finally:
            server.shutdown()
            worker.join(timeout=5)
