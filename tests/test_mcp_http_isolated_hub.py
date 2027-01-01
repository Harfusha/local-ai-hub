"""Run MCP HTTP against a temporary Hub, without contacting the installed Hub."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


def _exercise_isolated_hub(directory: Path) -> None:
    import hashlib
    import socket
    import threading
    import time

    import httpx
    import uvicorn

    hub_http = None
    app = None
    runner = None
    hub_thread = None
    mcp_thread = None
    listener = None
    try:
        from local_ai_hub import __version__, http_server
        from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME, RUNTIME_INSTALL_ROOT_ENV
        from local_ai_hub.runtime_source_identity import package_source_fingerprint

        # Exercise the managed startup path under a disposable installation
        # identity. Never inherit the running supervisor's ownership marker.
        install_root = directory.resolve()
        os.environ[RUNTIME_INSTALL_ROOT_ENV] = str(install_root)
        (install_root / INSTALL_MANIFEST_NAME).write_text(json.dumps({
            "schema_version": 1, "product": "local-ai-hub", "install_id": "isolated-mcp",
            "install_root": str(install_root), "managed_paths": [],
        }), encoding="utf-8")
        expected_source = package_source_fingerprint()
        hub_http = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        config = directory / "config.toml"
        fixture_root = directory / "fixture"
        fixture_root.mkdir()
        fixture_bytes = b"answer = 42\n"
        (fixture_root / "example.py").write_bytes(fixture_bytes)
        (fixture_root / ".env").write_text("TOKEN=synthetic-only\n", encoding="utf-8")
        config.write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n[server]\nauto_start_ollama = false\n"
            f"port = {hub_http.server_address[1]}\nstate_dir = {json.dumps((directory / 'state').as_posix())}\n"
            f"[mcp_http]\nenabled = true\nport = {listener.getsockname()[1]}\n"
            "[features]\nartifacts = true\n[artifacts]\nenabled = true\n"
            "[ollama]\nenabled = false\n[prewarm]\nenabled = false\n"
            "[preprocessing]\nenabled = false\nfs_watcher_enabled = false\n"
            "[resilience]\nwatchdog_enabled = false\n[code_intelligence]\nenabled = false\n"
            f"[security]\nallowed_roots = [{json.dumps(fixture_root.as_posix())}]\n", encoding="utf-8",
        )
        os.environ["LOCAL_AI_CONFIG"] = str(config)
        from local_ai_hub.app import LocalAIApp
        from local_ai_hub.client import HubClient
        from local_ai_hub.mcp_transport_identity import shared_http_bootstrap
        from local_ai_hub.mcp_http import create_app
        from tools.verify_agent_handshake import probe_mcp_http

        with shared_http_bootstrap():
            from local_ai_hub import mcp_server

        app = LocalAIApp(str(config))
        http_server.APP = app
        mcp_server.CLIENT = mcp_server._MCPHubClientAdapter(HubClient(config_path=str(config), auto_start=False))
        hub_thread = threading.Thread(target=hub_http.serve_forever, daemon=True)
        hub_thread.start()
        runner = uvicorn.Server(uvicorn.Config(create_app(), log_level="error", lifespan="on"))
        mcp_thread = threading.Thread(target=runner.run, kwargs={"sockets": [listener]}, daemon=True)
        mcp_thread.start()
        deadline = time.monotonic() + 10
        while not runner.started and mcp_thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert runner.started
        ok, detail = probe_mcp_http()
        assert ok, detail
        assert mcp_server._SHARED_HTTP_TRANSPORT
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"
        headers = {"Accept": "application/json, text/event-stream"}
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "isolated-test", "version": "1"},
        }}
        with httpx.Client(timeout=15, trust_env=False) as client:
            response = client.post(url, headers=headers, json=init)
            response.raise_for_status()
            headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "method": "notifications/initialized", "params": {},
            })
            response.raise_for_status()
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "local_ai_status", "arguments": {"detail": "brief"}},
            })
            response.raise_for_status()
            status = response.json()["result"]["structuredContent"]
            assert status.get("hub_online") is True, status
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "local_ai_artifact", "arguments": {
                    "action": "source", "root": str(fixture_root), "path": "example.py",
                    "line_start": 1, "line_end": 1,
                }},
            })
            response.raise_for_status()
            source = response.json()["result"]["structuredContent"]
            assert source.get("success") is True, source
            assert source["text"].strip() == "answer = 42"
            assert source["file_sha256"] == hashlib.sha256(fixture_bytes).hexdigest()
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "local_ai_artifact", "arguments": {
                    "action": "source", "root": str(fixture_root), "path": "../config.toml",
                    "line_start": 1, "line_end": 1,
                }},
            })
            response.raise_for_status()
            denied = response.json()["result"]["structuredContent"]
            assert denied.get("success") is False, denied
            assert "text" not in denied
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "local_ai_artifact", "arguments": {
                    "action": "source", "root": str(directory), "path": "config.toml",
                    "line_start": 1, "line_end": 1,
                }},
            })
            response.raise_for_status()
            denied_root = response.json()["result"]["structuredContent"]
            assert denied_root.get("error_code") == "root_not_allowed", denied_root
            assert "text" not in denied_root
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 6, "method": "tools/call",
                "params": {"name": "local_ai_repo", "arguments": {
                    "action": "source", "root": str(directory), "path": "config.toml",
                    "line_start": 1, "line_end": 1,
                }},
            })
            response.raise_for_status()
            denied_repo = response.json()["result"]["structuredContent"]
            assert denied_repo.get("error_code") == "root_not_allowed", denied_repo
            assert "text" not in denied_repo
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "local_ai_repo", "arguments": {
                    "action": "source", "root": str(fixture_root), "path": "example.py",
                    "line_start": 1, "line_end": 1,
                }},
            })
            response.raise_for_status()
            repo_source = response.json()["result"]["structuredContent"]
            assert repo_source.get("success") is True, repo_source
            assert repo_source["text"].strip() == "answer = 42"
            assert repo_source["file_sha256"] == hashlib.sha256(fixture_bytes).hexdigest()
            for request_id, tool in enumerate(("local_ai_artifact", "local_ai_repo"), start=8):
                response = client.post(url, headers=headers, json={
                    "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                    "params": {"name": tool, "arguments": {
                        "action": "source", "root": str(fixture_root), "path": ".env",
                        "line_start": 1, "line_end": 1,
                    }},
                })
                response.raise_for_status()
                denied_secret = response.json()["result"]["structuredContent"]
                assert denied_secret.get("success") is False, denied_secret
                assert "synthetic-only" not in json.dumps(denied_secret)
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 8, "method": "tools/call",
                "params": {"name": "local_ai_recipe_candidates", "arguments": {"action": "list"}},
            })
            response.raise_for_status()
            recipes = response.json()["result"]["structuredContent"]
            assert recipes.get("success") is True, recipes
            assert recipes["candidate_versions"] == []
            assert recipes["execution"] == {"performed": False, "activation_performed": False}
            assert client.delete(url, headers=headers).status_code in (200, 204)
            http_root = f"http://127.0.0.1:{hub_http.server_address[1]}"
            response = client.get(http_root + "/ready")
            response.raise_for_status()
            readiness = response.json()
            assert readiness["success"] is True and readiness["ready"] is True
            assert readiness["version"] == __version__
            assert readiness["install_id"] == "isolated-mcp"
            assert readiness["runtime_source_sha256"] == expected_source
            response = client.post(http_root + "/api/repo/file_info", json={
                "root": str(fixture_root), "path": "example.py",
            })
            response.raise_for_status()
            assert response.json()["exists"] is True
            response = client.post(http_root + "/api/repo/file_info", json={
                "root": str(directory), "path": "config.toml",
            })
            assert response.status_code == 403
            assert response.json()["error_code"] == "root_not_allowed"
    finally:
        if runner is not None:
            runner.should_exit = True
        if mcp_thread is not None:
            mcp_thread.join(timeout=5)
            assert not mcp_thread.is_alive()
        if listener is not None:
            listener.close()
        if hub_http is not None:
            if hub_thread is not None:
                hub_http.shutdown()
                hub_thread.join(timeout=5)
                assert not hub_thread.is_alive()
            hub_http.server_close()
        if app is not None:
            closing_ok = app.close()
            if sys.exc_info()[0] is None:
                assert closing_ok


def test_mcp_http_status_with_isolated_hub(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join((str(root / "src"), str(root)))
    env["LOCAL_AI_CONFIG"] = str(tmp_path / "config.toml")
    env.pop("LOCAL_AI_AGENT", None)
    result = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), str(tmp_path)],
        cwd=root, env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, (result.stdout[-2000:], result.stderr[-4000:])


if __name__ == "__main__":
    _exercise_isolated_hub(Path(sys.argv[1]))
