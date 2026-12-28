"""Explicit opt-in Magnitude end-to-end synthetic ownership, never a real process/model."""
from contextlib import contextmanager
import json
import io
from types import SimpleNamespace
import time
from unittest.mock import patch

import pytest
from local_ai_hub import magnitude_provider as provider
from local_ai_hub.basalt_capacity import scoped_native_capacity_grant
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected
from local_ai_hub.tiered_ollama import TieredOllamaRuntime
from test_magnitude_provider import route, grant  # existing actual synthetic file fixture


def config_for(route, *, ollama=False):
    return {"server": {"state_dir": str(route.model_store / "state"), "ollama_url": "http://127.0.0.1:11434"},
            "ollama": {"enabled": ollama}, "llama_cpp": {"mode": "off"},
            "models": {"general": route.model},
            "magnitude": {"enabled": True, "model": route.model, "revision": route.revision, "sha256": route.sha256,
                         "model_path": str(route.model_path), "model_store": str(route.model_store),
                         "executable": str(route.executable), "installation": str(route.installation),
                         "cache_root": str(route.cache_root), "port": route.port, "context_tokens": route.context,
                         "vram_cap_bytes": route.vram_cap_bytes, "vram_reserve_mib": route.vram_reserve_mib}}


@pytest.fixture
def fake_service(route, monkeypatch):
    calls = []
    class Guard:
        instance_id = "owned-fixture"
        valid = True
        def __call__(self, _peer): return self.valid
    guard = Guard()
    class Service:
        def __init__(self, **kwargs):
            assert kwargs["admission_valid"]()
            self.guard = guard
            calls.append("construct")
        def start(self): calls.append("start")
        def wait_listener(self, **kw): calls.append("listen")
        def inspect_protocol(self, **kw): calls.append("protocol")
        def find_local_model(self, path, size, **kw):
            assert path == route.model_path and size == route.model_path.stat().st_size
            return "local:fixture"
        def configure_context(self, native_id, context, **kw):
            assert native_id == "local:fixture" and context == route.context
            calls.append("context")
        def plan_load(self, *a, **kw): return "plan"
        def ensure_instance(self, plan, **kw):
            assert plan == "plan" and kw["grant"].lease_id == "lease"
            calls.append("load")
            return {"lifecycle": {"device": {"backend": "cuda", "id": "cuda:fixture"}}}
        def model_properties(self, native_id, **kw):
            assert native_id == "local:fixture"
            calls.append("properties")
            return {"model_path": str(route.model_path), "model_size_bytes": route.model_path.stat().st_size,
                    "chat_template": "fixture template", "build_info": "fixture runtime"}
        def stream_opener(self):
            @contextmanager
            def opener(path, body, *, on_dispatch, **kw):
                assert path == "/v1/chat/completions" and body["model"] == "local:fixture"
                calls.append("dispatch")
                on_dispatch(time.monotonic())
                yield iter([b'data: {"id":"owned-request","model":"local:fixture","choices":[{"index":0,"delta":{"content":"ok"}}]}\n',
                            b'data: {"id":"owned-request","model":"local:fixture","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n',
                            b'data: {"id":"owned-request","model":"local:fixture","choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}}\n', b'data: [DONE]\n'])
            return opener
        def close(self, *, timeout=10.0): calls.append("close")
    monkeypatch.setattr(provider, "MagnitudeOwnedService", Service)
    def inspect(*args, **kwargs):
        calls.append("verify")
        return {"model_bytes": route.model_path.stat().st_size, "model_sha256": route.sha256,
                "executable_sha256": "c" * 64, "manifest_sha256": "d" * 64}
    monkeypatch.setattr(provider, "inspect_magnitude_candidate", inspect)
    return calls, guard


def _runtime(route, monkeypatch, *, ollama=False):
    runtime = OllamaRuntime(config_for(route, ollama=ollama))
    monkeypatch.setattr(runtime.llama_cpp, "is_online", lambda: False)
    monkeypatch.setattr("local_ai_hub.ollama.urlopen", lambda *a, **k: pytest.fail("ordinary Ollama transport reached"))
    monkeypatch.setattr("local_ai_hub.ollama._open_interruptible_response", lambda *a, **k: pytest.fail("ordinary/native HTTP reached"))
    return runtime


def test_full_explicit_prepare_dispatch_metadata_owner_and_close(route, fake_service, monkeypatch):
    calls, _guard = fake_service
    runtime = _runtime(route, monkeypatch)
    native = runtime.magnitude
    assert native is not None and native.supports(route.model)
    assert runtime.supports_post_unload_admission(route.model) and runtime.requires_post_unload_admission(route.model)
    before = runtime.request("/api/version")
    assert before["provider"] == "magnitude" and before["identity_verified"] is False and before["model_loaded"] is False
    assert runtime.ensure_running() is False and runtime.version() is None
    assert runtime.request("/api/show", {"model": route.model})["digest"] is None
    with pytest.raises(ModelPreparationAdmissionRejected):
        runtime.prepare_model(route.model, post_unload_admission=lambda: {"state": "admitted"}, deadline=time.monotonic()+3)
    assert calls == []
    with scoped_native_capacity_grant(grant(route)):
        def admitted():
            calls.append("admit")
            return {"state": "admitted"}
        assert runtime.prepare_model(route.model, post_unload_admission=admitted, deadline=time.monotonic()+3) == []
        assert calls == ["verify", "admit", "construct", "start", "listen", "protocol", "context", "load"]
        assert runtime.ensure_running() is True and runtime.version() == "Magnitude native provider (verified candidate)"
        assert runtime.request("/api/version")["model_loaded"] is True
        assert runtime.model_digest(route.model) == route.sha256
        with patch.object(native, "listing", wraps=native.listing) as listing:
            entries = runtime.model_listing_inventory()
            assert entries["complete"] is True and entries["models"][0]["digest"] == route.sha256
            assert listing.call_count == 1
        snapshot = runtime.loaded_model_inventory()
        assert snapshot["complete"] is True and snapshot["models"][0]["backend"] == "magnitude"
        row = snapshot["models"][0]
        assert runtime.request("/api/ps")["models"][0]["digest"] == route.sha256
        with patch.object(native, "inventory", wraps=native.inventory) as inventory:
            assert runtime.loaded_model_details(force_refresh=True)[0]["endpoint_id"] == "owned-fixture"
            assert inventory.call_count == 1
        assert runtime.loaded_model_inventory(include_llama=False, include_basalt=False)["models"] == []
        chunks, attempts = [], []
        result = runtime.request_stream("/api/generate", {"model": route.model, "prompt": "x", "options": {"num_predict": 8}},
            chunks.append, on_request_attempt=lambda *args: attempts.append(args))
        assert result["done"] and result["response"] == "ok" and result["_lah_provider"] == "magnitude"
        assert chunks == ["ok"] and len(attempts) == 1 and attempts[0][1] is True
        for extra in ({"tools": []}, {"images": ["synthetic"]}, {"raw": True}):
            blocked = runtime.request("/api/generate", {"model": route.model, "prompt": "x", **extra})
            assert blocked["success"] is False and blocked["operation_not_started"] is True
        assert runtime.request("/api/embed", {"model": route.model, "input": "x"})["operation_not_started"] is True
        assert calls.count("dispatch") == 1
        assert runtime.unload_model(route.model) is False
        assert runtime.unload_inventory_model({**row, "endpoint_id": "foreign"}) is False
        assert runtime.unload_inventory_model(row) is True
        assert calls[-1] == "close" and native.service is None
    assert runtime.loaded_model_inventory()["models"] == []
    assert runtime.stop_managed_server() is True and calls.count("close") == 1


def test_preflight_denial_never_evicts_or_loads_and_cpu_is_rejected(route, fake_service, monkeypatch):
    calls, _ = fake_service
    runtime = _runtime(route, monkeypatch)
    with patch.object(runtime, "loaded_model_inventory") as inventory, patch.object(runtime, "unload_inventory_model") as unload:
        for extra in ({}, {"cpu_only": True}):
            with pytest.raises(ModelPreparationAdmissionRejected):
                runtime.prepare_model(route.model, post_unload_admission=lambda: {"state": "admitted"},
                                      deadline=time.monotonic()+3, **extra)
        inventory.assert_not_called(); unload.assert_not_called()
    assert calls == []
    with scoped_native_capacity_grant(grant(route)):
        before = runtime.magnitude
        with pytest.raises(ModelPreparationAdmissionRejected, match="magnitude_post_unload_admission_rejected"):
            runtime.prepare_model(route.model, post_unload_admission=lambda: {"state": "rejected"}, deadline=time.monotonic()+3)
        assert calls == ["verify"] and before.service is None


def test_mixed_explicit_route_cannot_fallback_or_duplicate_sidecar(route, fake_service, monkeypatch):
    calls, _ = fake_service
    runtime = _runtime(route, monkeypatch, ollama=True)
    # Even though the ordinary Ollama alias could exist, the explicit native
    # route rejects before transport when its lease is absent.
    result = runtime.request_stream("/api/generate", {"model": route.model, "prompt": "x"}, None)
    assert result["request_not_sent"] is True and result["_lah_provider"] == "magnitude"
    denied = runtime.request_stream("/api/generate", {"model": route.model, "prompt": "x"}, None, force_ollama=True)
    assert denied["request_not_sent"] is True and denied["_lah_provider"] == "magnitude"
    assert calls == []
    cfg = config_for(route, ollama=True);cfg["models"]["general"] = "ordinary"
    cfg["smart_ollama"] = {"enabled": True, "model": route.model}
    tier = TieredOllamaRuntime(cfg, fast_runtime=runtime, smart_runtime=SimpleNamespace())
    assert tier.magnitude is runtime.magnitude and tier._smart_config()["magnitude"]["enabled"] is False
    assert tier._runtime_for_model(route.model)[1] is runtime
    assert cfg["magnitude"]["enabled"] is True


def test_pause_only_unloads_exact_owned_magnitude_and_unknown_fails_closed(route, fake_service, monkeypatch):
    calls, guard = fake_service
    runtime = _runtime(route, monkeypatch)
    with scoped_native_capacity_grant(grant(route)):
        runtime.prepare_model(route.model, post_unload_admission=lambda: {"state": "admitted"}, deadline=time.monotonic()+3)
        native = runtime.magnitude
        guard.valid = False
        failed = runtime.unload_configured_models(timeout_seconds=2)
        assert failed["success"] is False and failed["complete"] is False
        assert failed["physical_vram_reclaimed"] is False and native.service is not None
        assert "close" not in calls
        guard.valid = True
        result = runtime.unload_configured_models(timeout_seconds=2)
        assert result["success"] is True and result["complete"] is True and result["verified"] is True
        assert result["physical_vram_reclaimed"] is False and native.service is None
        assert calls.count("close") == 1


def test_explicit_magnitude_route_disallows_duplicate_native_setup(route):
    cfg = config_for(route)
    cfg["llama_cpp"] = {"mode": "on", "models": {route.model: {"url": "http://127.0.0.1:12438"}}}
    with pytest.raises(ValueError, match="another native provider"):
        OllamaRuntime(cfg)
    cfg = config_for(route);cfg["magnitude"]["model"] = "basalt:reserved"
    with pytest.raises(ValueError, match="another native provider"):
        OllamaRuntime(cfg)
    cfg = config_for(route);cfg["magnitude"]["enabled"] = False
    assert OllamaRuntime(cfg).magnitude is None


def test_tier_shutdown_closes_only_native_owner_not_user_managed_fast_ollama(route, fake_service, monkeypatch):
    calls, _ = fake_service
    runtime = _runtime(route, monkeypatch)
    with scoped_native_capacity_grant(grant(route)):
        runtime.prepare_model(route.model, post_unload_admission=lambda: {"state": "admitted"}, deadline=time.monotonic()+3)
        smart_calls = []
        tier = TieredOllamaRuntime(config_for(route), fast_runtime=runtime,
                                  smart_runtime=SimpleNamespace(stop_managed_server=lambda: smart_calls.append(True) or True))
        with patch.object(runtime, "stop_managed_server", side_effect=AssertionError("user-managed fast server must not stop")):
            assert tier.stop_managed_server() is True
        assert smart_calls == [True] and calls.count("close") == 1 and runtime.magnitude.service is None


def test_magnitude_explicit_alias_can_release_exact_old_ollama_owner_but_not_fallback(route, fake_service, monkeypatch):
    calls, _ = fake_service
    runtime = _runtime(route, monkeypatch, ollama=True)
    old = {"name": route.model, "model": route.model, "backend": "ollama", "endpoint_id": runtime.base_url,
           "digest": "e" * 64, "context_length": 4096}
    with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [old]}) as inventory,
          patch.object(runtime, "model_digest") as digest,
          patch("local_ai_hub.ollama.urlopen", return_value=io.BytesIO(b'{"done":true,"done_reason":"unload"}\n')) as transport):
        assert runtime.unload_inventory_model(old) is True
        assert inventory.call_count == 2 and digest.call_count == 0 and transport.call_count == 1
        assert json.loads(transport.call_args.args[0].data)["keep_alive"] == 0
        assert runtime.unload_model(route.model) is True  # native service never started
        result = runtime.request_stream("/api/generate", {"model": route.model, "prompt": "x"}, None, force_ollama=True)
        assert result["request_not_sent"] is True and result["_lah_provider"] == "magnitude"
        assert transport.call_count == 1
    assert calls == []
