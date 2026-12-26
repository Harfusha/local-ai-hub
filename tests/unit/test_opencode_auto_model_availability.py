from types import SimpleNamespace

from local_ai_hub.http_routes_post import HTTPPostRoutesMixin
from local_ai_hub.http_server_proxy import services_module


def test_auto_uses_installed_configured_baseline_without_changing_explicit_choice(monkeypatch, tmp_path):
    dispatched = []
    def proxy(_endpoint, request, **_kwargs):
        dispatched.append(request["model"])
        return {"model": request["model"], "done": True,
                "message": {"role": "assistant", "content": "ok"}}

    app = SimpleNamespace(
        config={"models": {"opencode": "missing", "general": "available"}},
        runtime=SimpleNamespace(installed_models=lambda: ["available"]),
        services=SimpleNamespace(proxy_request=proxy),
    )
    monkeypatch.setattr(services_module, "APP", app)

    class Handler(HTTPPostRoutesMixin):
        def _bind_repository_root_payload(self, payload):
            return payload.get("root") == str(tmp_path)

        def _send(self, status, body, **_kwargs):
            self.response = (status, body)

    handler = Handler()
    messages = [{"role": "user", "content": "Inspect the repository"}]
    handler._handle_post_opencode_gateway({"root": str(tmp_path), "model": "auto", "messages": messages})
    assert handler.response[0] == 200
    assert dispatched == ["available"]

    handler._handle_post_opencode_gateway({"model": "missing", "messages": messages})
    assert handler.response[0] == 400
    assert dispatched == ["available"]


def test_auto_skips_retired_models_even_when_installed(monkeypatch, tmp_path):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    dispatched = []

    def proxy(_endpoint, request, **_kwargs):
        dispatched.append(request["model"])
        return {"model": request["model"], "done": True,
                "message": {"role": "assistant", "content": "ok"}}

    app = SimpleNamespace(
        config={"models": {"opencode": "qwen2.5-coder:3b", "general": "missing", "heavy_code": "available"}},
        runtime=SimpleNamespace(installed_models=lambda: ["qwen2.5-coder:3b", "available"]),
        services=SimpleNamespace(proxy_request=proxy),
    )
    monkeypatch.setattr(services_module, "APP", app)

    class Handler(HTTPPostRoutesMixin):
        def _bind_repository_root_payload(self, payload):
            return payload.get("root") == str(tmp_path)

        def _send(self, status, body, **_kwargs):
            self.response = (status, body)

    handler = Handler()
    messages = [{"role": "user", "content": "Inspect the repository"}]
    handler._handle_post_opencode_gateway({"root": str(tmp_path), "model": "auto", "messages": messages})
    assert handler.response[0] == 200
    assert dispatched == ["available"]
    handler._handle_post_opencode_gateway({"model": "qwen2.5-coder:3b", "messages": messages})
    assert handler.response[0] == 409
    assert handler.response[1]["error_code"] == "model_retired_on_host"
    assert dispatched == ["available"]
