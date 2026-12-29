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


@pytest.mark.parametrize("corrupt", [b"[hardware\n", b"\xff\xfe\x00"])
def test_corrupt_override_can_be_reset_with_exact_revision(tmp_path: Path, monkeypatch, corrupt):
    config = tmp_path / "config.toml"
    base = b'[local_ai_hub]\nconfig_schema_version = 1\n[hardware]\nprofile = "balanced"\n'
    config.write_bytes(base)
    save_runtime_overrides(config, {"hardware": {"profile": "low"}})
    active = load_config(config, probe_hardware=False, include_capability_evidence=False)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config=active, telemetry=None, logger=None))
    monkeypatch.setattr(agent_asset_sync, "refresh_agent_assets_after_config_change", lambda *_: {"skipped": True})
    override = config.with_name("config.runtime.toml")
    override.write_bytes(corrupt)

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

    def request(port, method, route, payload=None):
        connection = HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            connection.request(method, route, None if payload is None else json.dumps(payload),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            status, body = request(server.server_port, "GET", "/api/config")
            assert status == 200
            provenance = body["settings_provenance"]
            assert provenance == {"available": False, "entries": [], "recovery_required": True,
                                  "revision": hashlib.sha256(corrupt).hexdigest()}
            # A change after the read must invalidate the reset authority.
            replacement = b"[broken\n"
            override.write_bytes(replacement)
            status, body = request(server.server_port, "POST", "/api/config/update",
                                   {"action": "reset", "expected_revision": provenance["revision"]})
            assert status == 409 and body["error_code"] == "revision_conflict"
            assert override.read_bytes() == replacement
            _, body = request(server.server_port, "GET", "/api/config")
            revision = body["settings_provenance"]["revision"]
            status, body = request(server.server_port, "POST", "/api/config/update",
                                   {"action": "reset", "expected_revision": revision})
            assert status == 200 and body["success"] and body["reset"], body
            assert not override.exists() and config.read_bytes() == base
            assert load_config(config, probe_hardware=False, include_capability_evidence=False)["hardware"]["profile"] == "balanced"
        finally:
            server.shutdown()
            worker.join(5)
