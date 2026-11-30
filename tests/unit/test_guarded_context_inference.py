import json
import threading
from urllib.error import HTTPError
from urllib import request as urllib_request

import pytest

from local_ai_hub import http_server
from local_ai_hub.app import LocalAIApp


def test_context_changed_paths_do_not_require_guard_or_task_identity(monkeypatch, tmp_path):
    captured = {}
    class DummyClient:
        def post(self, url, payload, **kwargs):
            captured.update(payload)
            return {"success": True, "context": "test"}
    monkeypatch.setattr("local_ai_hub.mcp_server.CLIENT", DummyClient())
    from local_ai_hub.mcp_server import local_ai_repo

    res = local_ai_repo(action="context", root=str(tmp_path), query="my task", changed_paths=["src/a.py"])
    assert res.get("success") is True
    assert captured.get("guarded", False) is False
    assert captured.get("task_id", "") == ""
    assert captured.get("changed_paths") == ["src/a.py"]

def test_context_focus_does_not_require_guard_or_task_identity(monkeypatch, tmp_path):
    captured = {}
    class DummyClient:
        def post(self, url, payload, **kwargs):
            captured.update(payload)
            return {"success": True, "context": "test"}
    monkeypatch.setattr("local_ai_hub.mcp_server.CLIENT", DummyClient())
    from local_ai_hub.mcp_server import local_ai_repo

    res = local_ai_repo(action="context", root=str(tmp_path), query="my task", focus=["src/a.py"])
    assert res.get("success") is True
    assert captured.get("guarded", False) is False
    assert captured.get("task_id", "") == ""
    assert captured.get("focus") == ["src/a.py"]


@pytest.fixture
def context_http_hub(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    config_path = tmp_path / "config.toml"
    config_path.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
        "\n".join((
            "[local_ai_hub]",
            "config_schema_version = 1",
            "",
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n' + ("\n".join((
>>>>>>> origin/feat/git-change-intelligence
=======
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("\n".join((
>>>>>>> origin/feat/verified-execution-engine
            "[server]",
            'bind = "127.0.0.1"',
            "port = 11435",
            f'state_dir = "{state_dir.as_posix()}"',
            "[local_ai_hub]",
            "config_schema_version = 1",
            "[security]",
            f'allowed_roots = ["{tmp_path.as_posix()}"]',
            "[telemetry]",
            'mode = "full"',
<<<<<<< HEAD
        ))),
=======
        )))),
>>>>>>> origin/feat/verified-execution-engine
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    calls = []
    monkeypatch.setattr(
        app.services,
        "adaptive_context_pack",
        lambda request, **kwargs: calls.append((request, kwargs)) or {
            "success": True,
            "context": "isolated test context",
            "evidence": [],
        },
    )
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", calls, tmp_path
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        http_server.APP = previous_app
        app.close()


def _post_context(base_url, payload):
    request = urllib_request.Request(
        f"{base_url}/api/context/pack",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        response = urllib_request.urlopen(request)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.loads(response.read().decode("utf-8"))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("changed_paths", []),
        ("focus", []),
        ("changed_paths", ["src/example.py"]),
        ("focus", ["src/example.py"]),
    ],
)
def test_http_context_focus_and_paths_work_without_guard_identity(context_http_hub, field, value):
    base_url, calls, root = context_http_hub

    status, response = _post_context(
        base_url,
        {"root": str(root), "query": "test context", field: value},
    )

    assert status == 200, response
    assert response["success"] is True


def test_http_context_rejects_malformed_explicit_guarded_even_with_empty_paths(context_http_hub):
    base_url, calls, root = context_http_hub

    status, response = _post_context(
        base_url,
        {"root": str(root), "query": "test context", "guarded": "false", "changed_paths": []},
    )

    assert status == 400, response
    assert response["error"] == "guarded must be boolean"
    assert calls == []


@pytest.mark.parametrize("task_id", [None, "", "   "])
def test_http_context_rejects_guarded_request_without_task_id_before_retrieval(context_http_hub, task_id):
    base_url, calls, root = context_http_hub
    payload = {"root": str(root), "query": "test context", "guarded": True}
    if task_id is not None:
        payload["task_id"] = task_id

    status, response = _post_context(base_url, payload)

    assert status == 400, response
    assert response["error"] == "guarded context requires a non-empty task_id"
    assert calls == []


def test_http_context_session_id_explicitly_activates_guarded_request(context_http_hub):
    base_url, calls, root = context_http_hub

    status, response = _post_context(
        base_url,
        {"root": str(root), "query": "test context", "session_id": "session-test"},
    )

    assert status == 200, response
    assert response["success"] is True
    assert len(calls) == 1
    assert calls[0][0].session_id == "session-test"


@pytest.mark.parametrize("field", ["changed_paths", "focus"])
def test_http_context_keeps_activation_field_validation(context_http_hub, field):
    base_url, calls, root = context_http_hub

    status, response = _post_context(
        base_url,
        {
            "root": str(root), "query": "test context", "guarded": True,
            "task_id": "invalid-context-field-test", field: "not-a-list",
        },
    )

    assert status == 400, response
    assert response["error"] == f"{field} must be a list"
    assert calls == []


def test_http_context_accepts_unscoped_request_without_guard_fields(context_http_hub):
    base_url, calls, root = context_http_hub

    status, response = _post_context(
        base_url,
        {"root": str(root), "query": "test context"},
    )

    assert status == 200, response
    assert response["success"] is True
