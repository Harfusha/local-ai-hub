from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from unittest.mock import MagicMock

import pytest

from local_ai_hub import http_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.services import LocalAIServices


@pytest.mark.parametrize("endpoint", [
    "/api/chat", "/api/generate", "/api/chat/completions", "/v1/chat/completions",
])
def test_proxy_generation_fails_before_cache_scheduler_or_backend(endpoint):
    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "model:test"}}
    service.semantic_cache = MagicMock(enabled=True)
    service.generation_cache = MagicMock()
    service.scheduler = MagicMock()
    service.runtime = MagicMock()
    service.model_policy = MagicMock()

    result = service.proxy_request(
        endpoint,
        {"model": "model:test", "prompt": "Generate a reply"},
        source="proxy:stale-client",
        repository_root="C:/repo",
        model_route_requested=True,
    )

    assert result["success"] is False
    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert result["request_not_sent"] is True
    assert result["terminal"] is True
    assert result["retryable"] is False
    service.semantic_cache.get.assert_not_called()
    service.semantic_cache.set.assert_not_called()
    service.generation_cache.get_or_compute.assert_not_called()
    service.scheduler.submit.assert_not_called()
    service.runtime.request.assert_not_called()
    service.model_policy.apply_payload.assert_not_called()


def test_non_generation_proxy_endpoint_still_uses_existing_scheduler():
    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "model:test"}, "server": {"request_timeout_seconds": 10}}
    service.semantic_cache = MagicMock(enabled=False)
    service.generation_cache = MagicMock()
    service.generation_cache.get_or_compute.side_effect = lambda _key, compute, **_kwargs: (compute(), False, False)
    service.runtime = MagicMock()
    service.runtime.request.return_value = {"version": "0.1"}

    def submit(_model, *, execute, **_kwargs):
        return execute()

    service.scheduler = MagicMock()
    service.scheduler.submit.side_effect = submit

    result = service.proxy_request("/api/version", {}, source="proxy:metadata")

    assert result["version"] == "0.1"
    service.scheduler.submit.assert_called_once()
    service.runtime.request.assert_called_once()


def test_http_raw_generation_and_openai_proxy_are_fail_closed(tmp_path, monkeypatch):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join([
            "[local_ai_hub]", "config_schema_version = 1", "",
            "[server]", 'bind = "127.0.0.1"', "port = 11436",
            f'state_dir = "{(tmp_path / "state").as_posix()}"',
            "[security]", f'allowed_roots = ["{tmp_path.as_posix()}"]',
        ]),
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    previous_app = http_server.APP
    monkeypatch.setattr(http_server, "APP", app)
    model = app.config["models"]["general"]
    monkeypatch.setattr(app.runtime, "installed_models", lambda: {model})
    backend_calls = []
    monkeypatch.setattr(app.runtime, "request", lambda *a, **k: backend_calls.append((a, k)))
    monkeypatch.setattr(app.runtime, "request_interruptible", lambda *a, **k: backend_calls.append((a, k)))
    queue_calls = []
    monkeypatch.setattr(app.scheduler, "submit", lambda *a, **k: queue_calls.append((a, k)))
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        requests = [
            ("/api/chat", {"model": model, "messages": [{"role": "user", "content": "Hello there"}]}, 503),
            ("/api/generate", {"model": model, "prompt": "Generate a response"}, 503),
            ("/api/chat/completions", {"model": model, "messages": [{"role": "user", "content": "Hello there"}]}, 503),
            ("/api/chat", {"model": model, "stream": True, "messages": [{"role": "user", "content": "Hello there"}]}, 400),
            ("/api/chat/completions", {"model": model, "stream": True, "messages": [{"role": "user", "content": "Hello there"}]}, 503),
        ]
        results = []
        for path, body, expected_status in requests:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}{path}",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST",
            )
            try:
                response = urllib.request.urlopen(request)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                results.append((response.status, json.loads(response.read().decode("utf-8"))))

        assert [status for status, _result in results] == [expected for _path, _body, expected in requests]
        for status, result in results[:3] + results[4:]:
            assert status == 503
            assert result["error_code"] == "backend_digest_pin_unavailable"
            assert result["request_not_sent"] is True
        assert "streaming is intentionally disabled" in results[3][1]["error"]
        assert backend_calls == []
        assert queue_calls == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        monkeypatch.setattr(http_server, "APP", previous_app)
        app.close()
