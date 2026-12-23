"""Exercise the normal local HTTP export route with isolated synthetic state."""

import http.client
import json
import logging
import threading
from types import SimpleNamespace

import pyzipper

from local_ai_hub import http_server
from local_ai_hub.diagnostics_export import create_diagnostics_archive
from local_ai_hub.diagnostics_import import inspect_archive


def test_local_export_route_downloads_redacted_installation_archive(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    source = tmp_path / "hub"
    package = source / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "example.py").write_text("value = 1\n", encoding="utf-8")
    (source / "other-project").mkdir()
    (source / "other-project" / "private.py").write_text("private = True\n", encoding="utf-8")
    config = {
        "security": {},
        "server": {"state_dir": str(state), "provider_secret": "synthetic-private-value"},
        "telemetry": {"mode": "full"},
    }
    app = SimpleNamespace(
        config=config,
        logger=logging.getLogger(__name__),
        export_diagnostics=lambda cancelled, candidate_export: create_diagnostics_archive(
            state, config=config, source_root=source, temp_dir=tmp_path, cancelled=cancelled,
        ),
    )
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection(*server.server_address, timeout=10)
    try:
        connection.request("POST", "/api/diagnostics/export", body=b"{}", headers={
            "Content-Type": "application/json", "X-LocalAI-Client": "desktop",
        })
        response = connection.getresponse()
        assert response.status == 200
        assert "no-store" in {part.strip() for part in response.getheader("Cache-Control").split(",")}
        password = response.getheader("X-Local-AI-Export-Password")
        assert password
        destination = tmp_path / "download.zip"
        destination.write_bytes(response.read())
        assert password.encode("ascii") not in destination.read_bytes()
        report = inspect_archive(destination, password)
        assert report["scope"] == "installation_all_projects"
        with pyzipper.AESZipFile(destination) as archive:
            archive.setpassword(password.encode("ascii"))
            manifest = json.loads(archive.read("manifest.json"))
            exported_config = archive.read("config/effective_config.redacted.json")
            assert manifest["redacted_config"] is True
            assert b"synthetic-private-value" not in exported_config
            assert "hub/other-project/private.py" not in archive.namelist()
            assert "hub/src/local_ai_hub/example.py" in archive.namelist()
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
    assert not thread.is_alive()
