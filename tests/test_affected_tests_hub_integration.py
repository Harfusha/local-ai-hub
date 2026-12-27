"""Run affected-test discovery through a temporary Hub and MCP HTTP server."""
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

    from local_ai_hub import http_server, mcp_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient
    from local_ai_hub.mcp_http import create_app

    root = directory / "fixture"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
    (root / "src/math_ops.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "tests/test_math_ops.py").write_text("def test_add(): pass\n", encoding="utf-8")
    (root / "tests/test_unrelated.py").write_text("def test_other(): pass\n", encoding="utf-8")
    for i in range(12):
        (root / f"tests/test_z_extra_{i:02}.py").write_text("def test_extra(): pass\n", encoding="utf-8")
    (root / "README.md").write_text("Resolve auth token configuration\n", encoding="utf-8")
    (root / "src/session_api.py").write_text("def resolveAuthToken(): pass\n", encoding="utf-8")
    (root / "tests/test_login_journey.py").write_text(
        "def test_login_journey():\n    resolveAuthToken()\n", encoding="utf-8")
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    config = directory / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\nauto_start_ollama = false\n"
        f"port = {server.server_address[1]}\nstate_dir = {json.dumps((directory / 'state').as_posix())}\n"
        "[ollama]\nenabled = false\n[prewarm]\nenabled = false\n"
        "[preprocessing]\nenabled = false\nfs_watcher_enabled = false\n"
        "[resilience]\nwatchdog_enabled = false\n[code_intelligence]\nenabled = false\n"
        f"[security]\nallowed_roots = [{json.dumps(root.as_posix())}]\n", encoding="utf-8")
    os.environ["LOCAL_AI_CONFIG"] = str(config)
    app = LocalAIApp(str(config))
    http_server.APP = app
    mcp_server.CLIENT = mcp_server._MCPHubClientAdapter(HubClient(config_path=str(config), auto_start=False))
    hub_thread = threading.Thread(target=server.serve_forever, daemon=True)
    hub_thread.start()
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
                    "clientInfo": {"name": "affected-tests-integration", "version": "1"}}})
            response.raise_for_status()
            headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            response.raise_for_status()
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                    "name": "local_ai_repo", "arguments": {"action": "affected_tests",
                        "root": str(root), "path": "src/math_ops.py", "max_response_tokens": 1100}}})
            response.raise_for_status()
            result = response.json()["result"]["structuredContent"]
            assert result.get("success") is True, result
            files = [p.replace("\\", "/") for p in result["test_files"]]
            assert "tests/test_math_ops.py" in files, result
            # With indexing disabled, the Hub conservatively selects the full matrix.
            assert result["selection_fallback"] == "complete_test_matrix", result
            assert result["selection_complete"] is False, result
            assert result["selection_uncertain"] is True, result
            assert "tests/test_unrelated.py" in files, result
            assert len(files) == 8, result
            assert result["test_files_omitted_count"] == 7, result

            # Index the complete fixture, then exercise the selective graph path.
            for path in ("src/math_ops.py", "src/session_api.py", "tests/test_math_ops.py",
                         "tests/test_unrelated.py", "tests/test_login_journey.py"):
                indexed = app.code_index.update_file(str(root), path)
                assert indexed["success"] is True, indexed
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                    "name": "local_ai_repo", "arguments": {"action": "affected_tests",
                        "root": str(root), "path": "src/session_api.py", "max_response_tokens": 1100}}})
            response.raise_for_status()
            indexed_result = response.json()["result"]["structuredContent"]
            assert indexed_result.get("success") is True, indexed_result
            indexed_files = [p.replace("\\", "/") for p in indexed_result["test_files"]]
            assert "tests/test_login_journey.py" in indexed_files, indexed_result
            assert "tests/test_login_journey.py" in indexed_result.get("indexed_test_candidates", []), indexed_result
            assert "tests/test_unrelated.py" in indexed_files, indexed_result
            assert indexed_result["selection_complete"] is False, indexed_result

            # The same source fixture exercises literal search over both HTTP layers.
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                    "name": "local_ai_repo", "arguments": {"action": "search",
                        "root": str(root), "query": "resolveAuthToken",
                        "search_mode": "lexical", "limit": 5}}})
            response.raise_for_status()
            search = response.json()["result"]["structuredContent"]
            assert search.get("success") is True, search
            paths = [row["path"].replace("\\", "/") for row in search["results"]]
            assert "src/session_api.py" in paths, search
            assert "README.md" not in paths, search

            # A changed consumer must not be presented as a verified candidate.
            (root / "tests/test_login_journey.py").write_text(
                "def test_login_journey():\n    pass\n", encoding="utf-8")
            response = client.post(url, headers=headers, json={
                "jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                    "name": "local_ai_repo", "arguments": {"action": "affected_tests",
                        "root": str(root), "path": "src/session_api.py", "max_response_tokens": 1100}}})
            response.raise_for_status()
            stale_result = response.json()["result"]["structuredContent"]
            assert "tests/test_login_journey.py" not in stale_result.get("indexed_test_candidates", []), stale_result
            assert stale_result["selection_complete"] is False, stale_result
    finally:
        runner.should_exit = True
        thread.join(timeout=5)
        listener.close()
        server.shutdown()
        hub_thread.join(timeout=5)
        server.server_close()
        app.close()
        assert not thread.is_alive() and not hub_thread.is_alive()


def test_affected_tests_real_hub_and_mcp(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root / "src")
    result = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), str(tmp_path)],
                            cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, (result.stdout[-2000:], result.stderr[-4000:])


if __name__ == "__main__":
    _exercise(Path(sys.argv[1]))
