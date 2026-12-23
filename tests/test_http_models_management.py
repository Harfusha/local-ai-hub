from __future__ import annotations

import json
from io import BytesIO
from types import SimpleNamespace

from local_ai_hub import http_server


class ResourceGuard:
    def __init__(self, active: bool):
        self.active = active
        self.begun = False
        self.ended = False

    def begin_resource_release(self):
        self.begun = True
        return "model-delete"

    def inference_actions_active(self):
        return self.active

    def end_resource_release(self, token):
        assert token == "model-delete"
        self.ended = True


def test_model_list_uses_the_configured_inference_endpoint(monkeypatch):
    monkeypatch.setattr(
        http_server,
        "APP",
        SimpleNamespace(config={"server": {"ollama_url": "http://ollama.test:12450/"}}),
    )
    seen = []

    def open_inventory(request, timeout):
        seen.append(request.full_url)
        if request.full_url.endswith("/api/tags"):
            return BytesIO(b'{"models":[{"name":"prep:3b","size":3221225472},{"name":"unknown-size"}]}')
        return BytesIO(b'{"models":[]}')

    monkeypatch.setattr(http_server.urllib.request, "urlopen", open_inventory)

    result = object.__new__(http_server.Handler)._handle_models_list()

    assert result["success"] is True
    assert result["models"][0]["name"] == "prep:3b"
    assert result["models"][0]["size_gb"] == 3.0
    assert result["models"][1]["size_gb"] is None
    assert seen == ["http://ollama.test:12450/api/tags", "http://ollama.test:12450/api/ps"]


def test_model_delete_requires_fresh_verified_nonresident_inventory(monkeypatch):
    monkeypatch.setattr(
        http_server,
        "APP",
        SimpleNamespace(
            config={"server": {"ollama_url": "http://ollama.test"}},
            async_jobs=ResourceGuard(active=False),
        ),
    )
    monkeypatch.setattr(
        http_server.Handler,
        "_handle_models_list",
        lambda _self: {
            "success": True,
            "running_status_available": True,
            "models": [{"name": "qwen:7b", "running": True}],
        },
    )
    monkeypatch.setattr(
        http_server.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("delete reached Ollama")),
    )

    handler = object.__new__(http_server.Handler)
    result = handler._handle_models_action("delete", "qwen:7b")

    assert result["success"] is False
    assert "non-resident" in result["error"]


def test_model_delete_proceeds_only_for_exact_verified_nonresident_model(monkeypatch):
    guard = ResourceGuard(active=False)
    monkeypatch.setattr(
        http_server,
        "APP",
        SimpleNamespace(
            config={"server": {"ollama_url": "http://ollama.test"}},
            async_jobs=guard,
        ),
    )
    monkeypatch.setattr(
        http_server.Handler,
        "_handle_models_list",
        lambda _self: {
            "success": True,
            "running_status_available": True,
            "models": [{"name": "qwen:7b-large", "running": False}],
        },
    )
    seen = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(
        http_server.urllib.request,
        "urlopen",
        lambda request, timeout: seen.append((request, timeout)) or Response(),
    )

    handler = object.__new__(http_server.Handler)
    result = handler._handle_models_action("delete", "qwen:7b-large")

    assert result == {"success": True, "deleted": "qwen:7b-large"}
    assert guard.begun and guard.ended
    assert len(seen) == 1
    assert seen[0][0].get_method() == "DELETE"
    assert seen[0][0].full_url == "http://ollama.test/api/delete"
    assert json.loads(seen[0][0].data) == {"name": "qwen:7b-large"}


def test_model_delete_waits_for_inference_admission_to_drain(monkeypatch):
    guard = ResourceGuard(active=True)
    monkeypatch.setattr(
        http_server,
        "APP",
        SimpleNamespace(
            config={"server": {"ollama_url": "http://ollama.test"}},
            async_jobs=guard,
        ),
    )
    monkeypatch.setattr(
        http_server.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("delete reached Ollama")),
    )

    result = object.__new__(http_server.Handler)._handle_models_action(
        "delete", "qwen:7b"
    )

    assert result["success"] is False
    assert result["retryable"] is True
    assert guard.begun and guard.ended
