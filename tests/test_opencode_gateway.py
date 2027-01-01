from __future__ import annotations

import json
import socket
import threading
import tomllib
from pathlib import Path

import pytest

from local_ai_hub.opencode_gateway import openai_sse, to_ollama_chat, to_openai_completion


def test_openai_request_maps_to_hub_queued_ollama_chat_without_streaming_upstream():
    request = {
        "model": "gemma4:12b-128k",
        "messages": [
            {"role": "system", "content": "Follow repository instructions."},
            {"role": "user", "content": "Fix the bug."},
        ],
        "stream": True,
        "max_tokens": 321,
        "temperature": 0.2,
        "top_p": 0.8,
        "stop": ["<END>"],
        "tools": [{
            "type": "function",
            "function": {"name": "local_ai_status", "description": "Hub status", "parameters": {"type": "object"}},
        }],
    }

    translated, wants_stream = to_ollama_chat(request, {"gemma4:12b-128k"})

    assert wants_stream is True
    assert translated == {
        "model": "gemma4:12b-128k",
        "messages": request["messages"],
        "stream": False,
        "tools": request["tools"],
        "options": {"num_predict": 321, "temperature": 0.2, "top_p": 0.8, "stop": ["<END>"]},
    }


def test_managed_provider_prefix_is_normalized_and_still_requires_allowlist():
    messages = [{"role": "user", "content": "synthetic"}]
    allowed = {"qwen2.5-coder:3b"}
    result, _ = to_ollama_chat({"model": "local-ai-hub/qwen2.5-coder:3b", "messages": messages}, allowed)
    assert result["model"] == "qwen2.5-coder:3b"
    for model in ("other/qwen2.5-coder:3b", "local-ai-hub/not-configured", "local-ai-hub/local-ai-hub/qwen2.5-coder:3b"):
        with pytest.raises(ValueError, match="configured local OpenCode model"):
            to_ollama_chat({"model": model, "messages": messages}, allowed)


@pytest.mark.parametrize("context_override", [
    {"options": {"num_ctx": 131072}},
    {"num_ctx": 131072},
    {"context_tokens": 131072},
])
def test_openai_client_cannot_override_hub_context_policy(context_override):
    request = {
        "model": "gemma4:12b-128k",
        "messages": [{"role": "user", "content": "Use the Hub's configured context."}],
        **context_override,
    }

    with pytest.raises(ValueError, match="invalid or unsupported chat request fields"):
        to_ollama_chat(request, {"gemma4:12b-128k"})


def test_openai_tool_call_history_normalizes_arguments_for_ollama():
    messages = [
        {"role": "user", "content": "Check Hub status."},
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_123", "type": "function",
            "function": {"name": "local_ai_status", "arguments": '{"detail":"brief"}'},
        }]},
        {"role": "tool", "tool_call_id": "call_123", "name": "local_ai_status", "content": "ready"},
    ]

    translated, _ = to_ollama_chat({"model": "gemma4:12b-128k", "messages": messages}, {"gemma4:12b-128k"})

    assert translated["messages"][1]["tool_calls"][0]["function"]["arguments"] == {"detail": "brief"}
    assert messages[1]["tool_calls"][0]["function"]["arguments"] == '{"detail":"brief"}'


def test_openai_tool_call_history_rejects_malformed_arguments():
    with pytest.raises(ValueError, match="invalid assistant tool call arguments"):
        to_ollama_chat({
            "model": "gemma4:12b-128k",
            "messages": [{"role": "assistant", "tool_calls": [{
                "function": {"name": "local_ai_status", "arguments": '{"detail":'},
            }]}],
        }, {"gemma4:12b-128k"})


def test_openai_response_and_sse_preserve_tool_call_and_usage():
    completion = to_openai_completion({
        "model": "gemma4:12b-128k",
        "created_at": "2026-11-25T10:00:00Z",
        "message": {"role": "assistant", "content": "", "tool_calls": [{
            "function": {"name": "local_ai_status", "arguments": {"detail": "brief"}},
        }]},
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 42,
        "eval_count": 7,
    }, request_id="chatcmpl-test")

    assert completion["id"] == "chatcmpl-test"
    assert completion["choices"][0]["finish_reason"] == "tool_calls"
    assert completion["choices"][0]["message"]["tool_calls"][0]["function"] == {
        "name": "local_ai_status", "arguments": json.dumps({"detail": "brief"}, separators=(",", ":")),
    }
    assert completion["usage"] == {"prompt_tokens": 42, "completion_tokens": 7, "total_tokens": 49}

    frames = b"".join(openai_sse(completion)).decode("utf-8")
    assert '"object":"chat.completion.chunk"' in frames
    assert '"tool_calls"' in frames
    assert "data: [DONE]\n\n" in frames


def test_openai_sse_can_emit_final_usage_chunk():
    completion = {
        "id": "chatcmpl-x", "object": "chat.completion", "created": 1, "model": "local",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
    }
    output = list(openai_sse(completion, include_usage=True))
    assert b'"choices":[],"usage":{"prompt_tokens":2,"completion_tokens":1,"total_tokens":3}' in output[-2]
    assert output[-1] == b"data: [DONE]\n\n"


@pytest.mark.parametrize(("requested_model", "expected_model", "primary"), [
    ("auto", "smart-model", None),
    ("base-model", "base-model", None),
    ("auto", "smart-model", "primary-model"),
    ("base-model", "base-model", "primary-model"),
])
def test_opencode_model_routing_respects_explicit_choice_and_repository_scope(
    tmp_path, monkeypatch, requested_model, expected_model, primary,
):
    from types import SimpleNamespace

    from local_ai_hub import http_server
    from local_ai_hub.http_routes_post import HTTPPostRoutesMixin
    from local_ai_hub.services import LocalAIServices

    root = str(tmp_path.resolve())
    config = {"models": {"general": "base-model", "opencode": "gemma4:12b-128k"}}
    if primary:
        config["models"]["primary"] = primary
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = config
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs: (payload, None))
    service.semantic_cache = SimpleNamespace(enabled=False)
    service.router = SimpleNamespace(classify=lambda *_args: {"task_type": "code", "complexity": "fast"})
    service._resolve_local_task_project = lambda *_args: (None, None, None, None)
    service.scheduled_models = []
    routed_baselines = []

    def route_laya(_args, route, *_rest, **_kwargs):
        routed_baselines.append(route["model"])
        route["model"] = "smart-model"
        return "smart"

    service._request_laya_model_route = route_laya
    service.runtime = SimpleNamespace(
        installed_models=lambda: ["base-model", "gemma4:12b-128k", "smart-model", "primary-model"],
        request=lambda _endpoint, payload, **_kwargs: {
            "model": payload["model"], "done": True,
            "message": {"role": "assistant", "content": "routed"},
        },
    )
    service.generation_cache = SimpleNamespace(
        get_or_compute=lambda _key, compute: (compute(), False, False),
    )
    service.scheduler = SimpleNamespace(
        submit=lambda model, *, execute, **_kwargs: (service.scheduled_models.append(model), execute())[1],
    )
    app = SimpleNamespace(config=config, runtime=service.runtime, services=service)
    monkeypatch.setattr(http_server, "APP", app)

    class Handler(HTTPPostRoutesMixin):
        response = None

        def _bind_repository_root_payload(self, payload):
            return payload.get("root") == root

        def _send(self, status, body, **_kwargs):
            self.response = (status, body)

    handler = Handler()
    handler._handle_post_opencode_gateway({
        "root": root,
        "model": requested_model,
        "messages": [{"role": "user", "content": "Explain this repository module"}],
    })

    assert handler.response[0] == 200
    assert service.scheduled_models == [expected_model]
    # An explicitly configured OpenCode role takes precedence over primary.
    assert routed_baselines == (["gemma4:12b-128k"] if requested_model == "auto" else [])
def test_opencode_gateway_rejects_uninstalled_local_model_without_dispatch(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.http_routes_post import HTTPPostRoutesMixin
    from local_ai_hub.http_server_proxy import services_module

    dispatched = []
    model = "gemma4:12b-128k"
    app = SimpleNamespace(
        config={"models": {"opencode": model}},
        runtime=SimpleNamespace(installed_models=lambda: ["other-local-model"]),
        services=SimpleNamespace(proxy_request=lambda *args, **kwargs: dispatched.append(args)),
    )
    monkeypatch.setattr(services_module, "APP", app)

    class Handler(HTTPPostRoutesMixin):
        response = None

        def _bind_repository_root_payload(self, payload):
            return payload.get("root") == str(tmp_path)

        def _send(self, status, body, **_kwargs):
            self.response = (status, body)

    handler = Handler()
    handler._handle_post_opencode_gateway({
        "root": str(tmp_path),
        "model": "auto",
        "messages": [{"role": "user", "content": "Use only installed local models."}],
    })

    assert handler.response == (
        400,
        {"success": False, "error": "model is not installed locally", "terminal": True, "retryable": False},
    )
    assert dispatched == []


def test_opencode_auto_does_not_substitute_an_unrelated_role(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.http_routes_post import HTTPPostRoutesMixin
    from local_ai_hub.http_server_proxy import services_module

    dispatched = []
    app = SimpleNamespace(
        config={"models": {"opencode": "primary", "general": "other"}},
        runtime=SimpleNamespace(installed_models=lambda: ["other"]),
        services=SimpleNamespace(proxy_request=lambda *a, **k: dispatched.append(a),
                                 _fallback_models=lambda model: []),
    )
    monkeypatch.setattr(services_module, "APP", app)

    class Handler(HTTPPostRoutesMixin):
        response = None

        def _bind_repository_root_payload(self, payload):
            return True

        def _send(self, status, body, **kwargs):
            self.response = status, body

    handler = Handler()
    handler._handle_post_opencode_gateway({"root": str(tmp_path), "model": "auto",
        "messages": [{"role": "user", "content": "Explain this module."}]})
    assert handler.response[0] == 400
    assert dispatched == []


def test_opencode_gateway_fails_closed_when_local_model_inventory_is_unavailable(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.http_routes_post import HTTPPostRoutesMixin
    from local_ai_hub.http_server_proxy import services_module

    def unavailable_inventory():
        raise RuntimeError("inventory unavailable")

    dispatched = []
    model = "gemma4:12b-128k"
    app = SimpleNamespace(
        config={"models": {"opencode": model}},
        runtime=SimpleNamespace(installed_models=unavailable_inventory),
        services=SimpleNamespace(proxy_request=lambda *args, **kwargs: dispatched.append(args)),
    )
    monkeypatch.setattr(services_module, "APP", app)

    class Handler(HTTPPostRoutesMixin):
        response = None

        def _bind_repository_root_payload(self, payload):
            return payload.get("root") == str(tmp_path)

        def _send(self, status, body, **_kwargs):
            self.response = (status, body)

    handler = Handler()
    handler._handle_post_opencode_gateway({
        "root": str(tmp_path),
        "model": "auto",
        "messages": [{"role": "user", "content": "Inventory must be known."}],
    })

    assert handler.response == (
        503,
        {"success": False, "error": "local model inventory unavailable", "terminal": True, "retryable": False},
    )
    assert dispatched == []


def test_opencode_gateway_cancels_request_after_client_disconnect(monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub.http_routes_post import HTTPPostRoutesMixin
    from local_ai_hub.http_server_proxy import services_module

    captured = {}
    entered = threading.Event()

    def proxy_request(*_args, cancel_event=None, **_kwargs):
        captured["cancel_event"] = cancel_event
        entered.set()
        if cancel_event is not None and cancel_event.wait(1):
            return {"error": "caller cancelled", "preempted": True}
        return {
            "model": "gemma4:12b-128k", "done": True,
            "message": {"role": "assistant", "content": "finished"},
        }

    model = "gemma4:12b-128k"
    app = SimpleNamespace(
        config={"models": {"opencode": model}},
        runtime=SimpleNamespace(installed_models=lambda: [model]),
        services=SimpleNamespace(proxy_request=proxy_request),
    )
    monkeypatch.setattr(services_module, "APP", app)

    class Handler(HTTPPostRoutesMixin):
        headers = {"X-LocalAI-Cancel-On-Disconnect": "1"}
        response = None

        def _send(self, status, body, **_kwargs):
            self.response = (status, body)

    server, client = socket.socketpair()
    handler = Handler()
    handler.connection = server
    thread = threading.Thread(target=handler._handle_post_opencode_gateway, args=({
        "model": model,
        "messages": [{"role": "user", "content": "Check this repository."}],
    },))
    try:
        thread.start()
        assert entered.wait(1)
        client.close()
        thread.join(timeout=2)
        assert not thread.is_alive()
        assert captured["cancel_event"].is_set()
        assert handler.response[0] == 503
    finally:
        client.close()
        server.close()
        thread.join(timeout=2)


def test_proxy_request_cancellation_bypasses_cache_and_interrupts_scheduled_runtime():
    from types import SimpleNamespace

    from local_ai_hub.services import LocalAIServices

    model = "gemma4:12b-128k"
    cancel_event = threading.Event()
    observed = {}

    class Cache:
        def get_or_compute(self, *_args):
            raise AssertionError("cancelled requests must not enter shared generation cache")

    def interruptible(endpoint, payload, should_stop, *, timeout):
        cancel_event.set()
        observed["runtime_cancelled"] = should_stop()
        return {"error": "cancelled", "preempted": True}

    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"models": {"general": model}, "ollama": {"request_timeout_seconds": 60}}
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs: (payload, None))
    service.semantic_cache = SimpleNamespace(enabled=False)
    service.generation_cache = Cache()
    service.runtime = SimpleNamespace(request_interruptible=interruptible)

    def submit(_model, *, source, execute, cancel_event, **_kwargs):
        observed["scheduler_cancel_event"] = cancel_event
        observed["source"] = source
        return execute()

    service.scheduler = SimpleNamespace(submit=submit)
    result = service.proxy_request(
        "/api/chat",
        {"model": model, "messages": [{"role": "user", "content": "Check this repository."}]},
        source="proxy:opencode",
        cancel_event=cancel_event,
    )

    assert observed["scheduler_cancel_event"].is_set()
    assert observed["source"] == "proxy:opencode"
    assert observed["runtime_cancelled"] is True
    assert result["preempted"] is True


def test_proxy_request_pre_cancel_does_not_dispatch():
    from local_ai_hub.services import LocalAIServices

    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"server": {"request_timeout_seconds": 60}}
    cancel_event = threading.Event()
    cancel_event.set()

    result = service.proxy_request(
        "/api/chat", {"model": "gemma4:12b-128k", "messages": []},
        source="proxy:opencode", cancel_event=cancel_event,
    )

    assert result == {
        "success": False, "cancelled": True, "terminal": True,
        "retryable": False, "operation_not_started": True,
    }


def test_opencode_proxy_bypasses_semantic_and_generation_caches_for_live_tool_requests():
    from types import SimpleNamespace

    from local_ai_hub.services import LocalAIServices

    model = "gemma4:12b-128k"
    observed = {"semantic_get": 0, "semantic_set": 0, "generation": 0, "runtime": 0}
    runtime_payload = {}
    history = [
        {"role": "system", "content": "Use Hub tools when relevant."},
        {"role": "user", "content": "Check current status."},
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_status_1",
            "type": "function",
            "function": {"name": "local_ai_status", "arguments": '{"detail":"brief"}'},
        }]},
        {"role": "tool", "tool_call_id": "call_status_1", "name": "local_ai_status", "content": "ready"},
        {"role": "assistant", "content": "The Hub reports ready."},
        {"role": "user", "content": "Use that result for the next step."},
    ]
    tool = {
        "type": "function",
        "function": {
            "name": "local_ai_status",
            "description": "Read Hub status.",
            "parameters": {
                "type": "object",
                "properties": {"detail": {"type": "string", "enum": ["brief", "full"]}},
                "required": ["detail"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    }
    translated, _ = to_ollama_chat(
        {"model": model, "messages": history, "tools": [tool]},
        {model},
    )
    expected_messages = [
        {"role": "system", "content": "Use Hub tools when relevant."},
        {"role": "user", "content": "Check current status."},
        {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call_status_1",
            "type": "function",
            "function": {"name": "local_ai_status", "arguments": {"detail": "brief"}},
        }]},
        {"role": "tool", "tool_call_id": "call_status_1", "name": "local_ai_status", "content": "ready"},
        {"role": "assistant", "content": "The Hub reports ready."},
        {"role": "user", "content": "Use that result for the next step."},
    ]

    class SemanticCache:
        enabled = True

        def get(self, *_args):
            observed["semantic_get"] += 1
            return {"message": {"content": "stale semantic result"}}, 0.99

        def set(self, *_args):
            observed["semantic_set"] += 1

    class GenerationCache:
        def get_or_compute(self, _key, _compute):
            observed["generation"] += 1
            return {"message": {"content": "stale exact result"}}, True, False

    def request(endpoint, payload, *, timeout):
        observed["runtime"] += 1
        runtime_payload["payload"] = payload
        assert endpoint == "/api/chat"
        assert payload["model"] == model
        return {"model": model, "message": {"content": "fresh model response"}}

    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"models": {"general": model}, "ollama": {"request_timeout_seconds": 60}}
    service.model_policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs: (payload, None))
    service.semantic_cache = SemanticCache()
    service.generation_cache = GenerationCache()
    service.runtime = SimpleNamespace(request=request)
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kwargs: execute())

    result = service.proxy_request(
        "/api/chat",
        translated,
        source="proxy:opencode",
    )

    assert result["message"]["content"] == "fresh model response"
    assert runtime_payload["payload"]["messages"] == expected_messages
    assert runtime_payload["payload"]["tools"] == [tool]
    assert observed == {"semantic_get": 0, "semantic_set": 0, "generation": 0, "runtime": 1}


def test_http_server_proxy_forwards_attribute_assignment(monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.http_server_proxy import services_module

    original = http_server.APP
    sentinel = object()
    with monkeypatch.context() as patch:
        # Patch the canonical owner: proxy attributes are dynamically forwarded,
        # not entries in the proxy's instance dictionary that pytest can restore.
        patch.setattr(http_server, "APP", original)
        services_module.APP = sentinel

        assert http_server.APP is sentinel
        assert services_module.APP is sentinel

    assert http_server.APP is original
    assert services_module.APP is original


def test_http_server_proxy_patch_restores_canonical_namespace(monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.http_server_proxy import services_module

    original = http_server.APP
    with monkeypatch.context() as patch:
        patch.setattr(services_module, "APP", object())
        patch.setattr(services_module, "_proxy_test_temporary", object(), raising=False)
        assert services_module.APP is http_server.APP
        assert services_module.APP is not original
        assert hasattr(http_server, "_proxy_test_temporary")

    assert http_server.APP is original
    assert not hasattr(http_server, "_proxy_test_temporary")


@pytest.mark.parametrize("payload", [
    {"model": "cloud/model", "messages": [{"role": "user", "content": "hi"}]},
    {"model": "gemma4:12b-128k", "messages": [{"role": "user", "content": "hi"}], "stream": "yes"},
    {"model": "gemma4:12b-128k", "messages": [{"role": "user", "content": "hi"}], "n": 2},
    {"model": "gemma4:12b-128k", "messages": [{"role": "user", "content": "hi"}], "unknown": True},
])
def test_openai_gateway_rejects_unapproved_or_ambiguous_requests(payload):
    with pytest.raises(ValueError):
        to_ollama_chat(payload, {"gemma4:12b-128k"})


def test_default_opencode_route_is_resolved_by_hardware_or_operator():
    defaults = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "src/local_ai_hub/defaults.toml").read_text(encoding="utf-8")
    )

    assert defaults["models"]["opencode"] == ""
def test_auto_model_route_requires_absolute_root_and_configured_model(tmp_path):
    with pytest.raises(ValueError, match="absolute repository root"):
        to_ollama_chat({
            "model": "auto", "root": "relative/repo",
            "messages": [{"role": "user", "content": "hello"}],
        }, {"gemma4:12b-128k"}, auto_model="gemma4:12b-128k")

    with pytest.raises(ValueError, match="configured local OpenCode model"):
        to_ollama_chat({
            "model": "auto", "root": str(tmp_path.resolve()),
            "messages": [{"role": "user", "content": "hello"}],
        }, {"gemma4:12b-128k"})

    with pytest.raises(ValueError, match="unsupported chat request fields"):
        to_ollama_chat({
            "model": "gemma4:12b-128k", "root": str(tmp_path.resolve()),
            "messages": [{"role": "user", "content": "hello"}],
        }, {"gemma4:12b-128k"})


def test_opencode_exact_native_output_ceiling_never_applies_to_default_or_auto():
    payload={"model":"basalt:long","messages":[{"role":"user","content":"Synthetic request"}],"max_tokens":65536}
    with pytest.raises(ValueError,match="output token"):
        to_ollama_chat(payload,{"basalt:long"})
    translated,_=to_ollama_chat(payload,{"basalt:long"},native_output_ceiling=262144)
    assert translated["options"]["num_predict"]==65536
    with pytest.raises(ValueError,match="output token"):
        to_ollama_chat({**payload,"max_tokens":262145},{"basalt:long"},native_output_ceiling=262144)
    with pytest.raises(ValueError,match="output token"):
        to_ollama_chat({**payload,"model":"auto","root":str(Path.cwd())},{"basalt:long"},auto_model="basalt:long",native_output_ceiling=262144)
