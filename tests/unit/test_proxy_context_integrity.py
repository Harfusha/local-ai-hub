from types import SimpleNamespace

import pytest

from local_ai_hub.services import LocalAIServices


@pytest.mark.parametrize("endpoint,payload", [
    ("/api/generate", {"model": "local", "prompt": "important " * 200}),
    ("/api/chat", {"model": "local", "system": "important " * 200,
                   "messages": [{"role": "user", "content": "continue"}]}),
    ("/api/chat", {"model": "local", "messages": [
        {"role": "system", "content": "Keep all instructions."},
        {"role": "user", "content": "important " * 200},
        {"role": "assistant", "content": "previous answer"},
        {"role": "user", "content": "continue"},
    ], "tools": [{"type": "function", "function": {"name": "inspect", "description": "tool " * 100}}]}),
])
def test_proxy_rejects_oversized_input_without_clipping_or_dispatch(endpoint, payload):
    from copy import deepcopy

    original = deepcopy(payload)
    service = object.__new__(LocalAIServices)
    service.config = {"models": {"general": "local"}}
    service._proxy_timeout_seconds = lambda *_: 30
    service._battery_context_budget_factor = lambda: 1.0
    service._available_vram_mb = lambda: None
    service.runtime = SimpleNamespace(cpu_route_device_for_model=lambda _model: None)
    service.model_policy = SimpleNamespace(
        apply_payload=lambda _model, clean, **_kwargs: (clean, SimpleNamespace(prompt_budget_tokens=80)),
    )
    result = service.proxy_request(endpoint, payload, source="proxy:opencode")
    assert result["error_code"] == "context_budget_exceeded"
    assert result["operation_not_started"] is True
    assert result["retryable"] is False
    assert payload == original

def test_opencode_reports_context_error_as_bad_request(monkeypatch, tmp_path):
    from local_ai_hub.http_routes_post import HTTPPostRoutesMixin
    from local_ai_hub.http_server_proxy import services_module

    app = SimpleNamespace(
        config={"models": {"opencode": "local"}},
        runtime=SimpleNamespace(installed_models=lambda: ["local"]),
        services=SimpleNamespace(proxy_request=lambda *_a, **_kw: {
            "success": False, "error_code": "context_budget_exceeded",
            "error": "Input does not fit", "operation_not_started": True,
        }),
    )
    monkeypatch.setattr(services_module, "APP", app)

    class Handler(HTTPPostRoutesMixin):
        def _bind_repository_root_payload(self, payload):
            return payload.get("root") == str(tmp_path)

        def _send(self, status, body, **_kwargs):
            self.response = (status, body)

    handler = Handler()
    handler._handle_post_opencode_gateway({
        "root": str(tmp_path), "model": "auto",
        "messages": [{"role": "user", "content": "continue"}],
    })
    status, body = handler.response
    assert status == 400
    assert body["error_code"] == "context_budget_exceeded"
    assert body["operation_not_started"] is True
