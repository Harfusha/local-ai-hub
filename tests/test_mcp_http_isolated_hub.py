"""Run MCP HTTP against a temporary Hub, without contacting the installed Hub."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


def _exercise_isolated_hub(directory: Path) -> None:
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
        from local_ai_hub import http_server

        hub_http = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
        config = directory / "config.toml"
        config.write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n[server]\nauto_start_ollama = false\n"
            f"port = {hub_http.server_address[1]}\nstate_dir = {json.dumps((directory / 'state').as_posix())}\n"
            "[ollama]\nenabled = false\n[prewarm]\nenabled = false\n", encoding="utf-8",
        )
        os.environ["LOCAL_AI_CONFIG"] = str(config)
        from local_ai_hub.app import LocalAIApp
        from local_ai_hub.client import HubClient
        from local_ai_hub import mcp_server
        from local_ai_hub.mcp_http import create_app

        app = LocalAIApp(str(config))
        http_server.APP = app
        mcp_server.CLIENT = mcp_server._MCPHubClientAdapter(HubClient(config_path=str(config), auto_start=False))
        hub_thread = threading.Thread(target=hub_http.serve_forever, daemon=True)
        hub_thread.start()
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        runner = uvicorn.Server(uvicorn.Config(create_app(), log_level="error", lifespan="on"))
        mcp_thread = threading.Thread(target=runner.run, kwargs={"sockets": [listener]}, daemon=True)
        mcp_thread.start()
        deadline = time.monotonic() + 10
        while not runner.started and mcp_thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert runner.started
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
            assert app.close()


def test_mcp_http_status_with_isolated_hub(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root / "src")
    result = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), str(tmp_path)],
        cwd=root, env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, (result.stdout[-2000:], result.stderr[-4000:])


if __name__ == "__main__":
    _exercise_isolated_hub(Path(sys.argv[1]))
