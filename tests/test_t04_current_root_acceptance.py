from __future__ import annotations

import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

import pytest


@pytest.fixture
def live_api(tmp_path, monkeypatch):
    yield from _live_api_resources(tmp_path, monkeypatch)


def _live_api_resources(tmp_path, monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    app = None
    client = None
    thread = None
    try:
        config = tmp_path / "config.toml"
        config.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
            '[local_ai_hub]\nconfig_schema_version = 1\n\n'
            f'[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
            f'state_dir = "{(tmp_path / "state").as_posix()}"\n',
=======
            '[local_ai_hub]\nconfig_schema_version = 1\n' + (f'[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
            f'state_dir = "{(tmp_path / "state").as_posix()}"\n'),
>>>>>>> origin/feat/git-change-intelligence
=======
            ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + (f'[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
            f'state_dir = "{(tmp_path / "state").as_posix()}"\n')),
>>>>>>> origin/feat/verified-execution-engine
            encoding="utf-8",
        )
        app = LocalAIApp(str(config))
        monkeypatch.setattr(http_server, "APP", app)
        client = HubClient(config_path=str(config), auto_start=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        for _ in range(100):
            try:
                res = client.get("/health")
                if res.get("success"):
                    break
            except Exception:
                pass
            time.sleep(0.01)
        yield app, client
    finally:
        if client is not None:
            client.close()
        if thread is not None and thread.is_alive():
            server.shutdown()
        server.server_close()
        if thread is not None:
            thread.join(timeout=3)
        if app is not None:
            app.close()


def test_resolve_imports_get_and_post_share_auto_default(live_api):
    from urllib.parse import urlencode

    app, client = live_api
    root = str(Path(app.config["server"]["state_dir"]).parent.resolve())
    calls = []

    def resolve_imports(root, symbols, language):
        calls.append((root, symbols, language))
        return {"success": True, "language": language}

    app.services.resolve_imports = resolve_imports
    get_result = client.get("/api/resolve_imports?" + urlencode({"root": root, "symbols": "Thing"}))
    post_result = client.post("/api/resolve_imports", {"root": root, "symbols": ["Thing"]})

    assert get_result.get("success") is True, get_result
    assert post_result.get("success") is True, post_result
    assert get_result["language"] == "auto"
    assert post_result["language"] == "auto"
    assert calls == [(root, ["Thing"], "auto"), (root, ["Thing"], "auto")]


<<<<<<< HEAD
<<<<<<< HEAD
def test_chat_completions_rejects_unconfigured_model(live_api):
    _app, client = live_api
    result = client.post("/api/chat/completions", {
        "model": "not-configured",
        "messages": [{"role": "user", "content": "hello"}],
    })
=======
def test_retired_v1_chat_completions_rejects_valid_payload(live_api):
    _app, client = live_api
    result = client.post("/v1/chat/completions", {"messages": [{"role": "user", "content": "hello"}]})
>>>>>>> origin/feat/verified-execution-engine
    assert result["success"] is False
    assert result["status_code"] == 400
    assert "model" in result["error"]


<<<<<<< HEAD
@pytest.mark.parametrize("messages", ["not-a-list", [], [{}] * 513])
def test_chat_completions_rejects_invalid_messages(live_api, messages):
    app, client = live_api
    app.config["models"]["general"] = "qwen2.5-coder:7b"
    result = client.post("/api/chat/completions", {
        "model": "qwen2.5-coder:7b",
        "messages": messages,
    })
=======
@pytest.mark.parametrize("messages", ["not-a-list", [], [{}] * 129])
def test_retired_v1_chat_completions_invalid_payloads_reach_404(live_api, messages):
    _app, client = live_api
    result = client.post("/v1/chat/completions", {"messages": messages})
>>>>>>> origin/feat/verified-execution-engine
    assert result["success"] is False
    assert result["status_code"] == 400
    assert "messages" in result["error"]


<<<<<<< HEAD
def test_chat_completions_rejects_oversized_declared_body_before_reading(live_api):
=======
def test_retired_v1_chat_completions_rejects_large_declared_body_before_reading(live_api):
>>>>>>> origin/feat/verified-execution-engine
    _app, client = live_api
=======
def test_chat_completions_rejects_oversized_declared_body_before_reading(live_api):
    app, client = live_api
    app.config.setdefault("server", {})["max_request_body_bytes"] = 1024
>>>>>>> origin/feat/git-change-intelligence
    target = urlsplit(client.base_url)
    assert target.hostname is not None
    assert target.port is not None

    connection = HTTPConnection(target.hostname, target.port, timeout=5)
    try:
        connection.putrequest("POST", "/v1/chat/completions")
        connection.putheader("Content-Type", "application/json")
<<<<<<< HEAD
        connection.putheader("Content-Length", str(16 * 1024 * 1024 + 1))
=======
        connection.putheader("Content-Length", "1025")
>>>>>>> origin/feat/git-change-intelligence
        connection.endheaders()
        response = connection.getresponse()
        assert response.status == 413
        response.read()
    finally:
        connection.close()


def test_client_list_tasks_serializes_query_and_preserves_positional_args(tmp_path, monkeypatch):
    from local_ai_hub.client import HubClient

    config = tmp_path / "config.toml"
    config.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
        "[local_ai_hub]\nconfig_schema_version=1\n\n"
        f"[server]\nport=39123\nstate_dir='{(tmp_path / 'state').as_posix()}'\n",
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n' + (f"[server]\nport=39123\nstate_dir='{(tmp_path / 'state').as_posix()}'\n"),
>>>>>>> origin/feat/git-change-intelligence
=======
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + (f"[server]\nport=39123\nstate_dir='{(tmp_path / 'state').as_posix()}'\n")),
>>>>>>> origin/feat/verified-execution-engine
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=False)
    calls = []
    monkeypatch.setattr(client, "post", lambda path, payload, **_kwargs: calls.append((path, dict(payload))) or {"success": True})

    client.list_tasks("active", 12)
    client.list_tasks("active", 12, query="needle")

    assert calls == [
        ("/api/agent-state/tasks", {"action": "list", "limit": 12, "status": "active"}),
        ("/api/agent-state/tasks", {"action": "list", "limit": 12, "status": "active", "query": "needle"}),
    ]
