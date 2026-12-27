"""Exercise bounded affected-test selections over the actual MCP HTTP wire."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


def _exercise(directory: Path) -> None:
    import socket
    import threading
    import time

    import httpx
    import uvicorn

    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_http import create_app

    upstream = {"success": True, "selection_complete": True,
                "test_files": [f"tests/test_{i}.py" for i in range(12)],
                "suggested_command": "pytest " + " ".join(f"tests/test_{i}.py" for i in range(12))}
    mcp_server.CLIENT.post = lambda *args, **kwargs: dict(upstream)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    runner = uvicorn.Server(uvicorn.Config(create_app(), log_level="error", lifespan="on"))
    thread = threading.Thread(target=runner.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not runner.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert runner.started
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/mcp"
        headers = {"Accept": "application/json, text/event-stream"}
        with httpx.Client(timeout=15, trust_env=False) as client:
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-03-26", "capabilities": {},
                    "clientInfo": {"name": "affected-tests-wire", "version": "1"}}})
            response.raise_for_status()
            headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            response.raise_for_status()
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                    "name": "local_ai_repo", "arguments": {"action": "affected_tests",
                        "root": str(directory), "path": "src/a.py", "max_response_tokens": 1100}}})
            response.raise_for_status()
            result = response.json()["result"]["structuredContent"]
            assert result.get("success") is True, result
            assert result["test_files"] == upstream["test_files"][:8], result
            assert result["test_files_omitted_count"] == 4, result
            assert result["selection_complete"] is False, result
            assert "suggested_command" not in result, result
    finally:
        runner.should_exit = True
        thread.join(timeout=5)
        listener.close()
        assert not thread.is_alive()


def test_affected_tests_mcp_wire(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root / "src")
    result = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), str(tmp_path)],
                            cwd=root, env=env, capture_output=True, text=True, timeout=40)
    assert result.returncode == 0, (result.stdout[-2000:], result.stderr[-4000:])


if __name__ == "__main__":
    _exercise(Path(sys.argv[1]))
