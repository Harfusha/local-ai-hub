from pathlib import Path
from types import SimpleNamespace
import time

import pytest

from local_ai_hub import magnitude_provider as provider
from local_ai_hub.basalt_capacity import NativeCapacityGrant, scoped_native_capacity_grant


@pytest.fixture
def route(tmp_path, monkeypatch):
    monkeypatch.setattr(provider, "_host_memory_available", lambda: 100 * 1024**3)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUFtest")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "runtime").write_bytes(b"runtime")
    (tmp_path / "installation.json").write_text("{}", encoding="utf-8")
    return provider.MagnitudeRoute("nemo95", model, "a" * 40, "b" * 64,
                                   tmp_path / "bin" / "runtime", tmp_path / "installation.json",
                                   tmp_path, tmp_path, 18080, 4096, 1000000000, 100)


@pytest.mark.parametrize("changed", ["model_path", "executable", "installation"])
def test_candidate_cache_tracks_every_input(route, monkeypatch, changed):
    calls = []

    def inspect(*args, **kwargs):
        calls.append(True)
        return {"model_bytes": 8, "executable_sha256": "c" * 64, "manifest_sha256": "d" * 64}

    monkeypatch.setattr(provider, "inspect_magnitude_candidate", inspect)
    instance = provider.MagnitudeProvider(route)
    kwargs = {"deadline": time.monotonic() + 10}
    instance.verify_candidate(**kwargs)
    instance.verify_candidate(**kwargs)
    assert len(calls) == 1
    getattr(route, changed).write_bytes(b"changed input size")
    instance.verify_candidate(**kwargs)
    assert len(calls) == 2


def test_preflight_rechecks_store_containment(route, monkeypatch):
    from dataclasses import replace

    outside = replace(route, model_store=route.model_store / "other-store")
    monkeypatch.setattr(provider, "inspect_magnitude_candidate",
                        lambda *a, **k: pytest.fail("outside model must not be inspected"))
    with pytest.raises(ValueError, match="configured model store"):
        provider.MagnitudeProvider(outside).verify_candidate(deadline=time.monotonic() + 10)


def test_candidate_change_during_inspection_is_not_cached(route, monkeypatch):
    def inspect(*args, **kwargs):
        route.installation.write_bytes(b"changed manifest")
        return {"model_bytes": 8}

    monkeypatch.setattr(provider, "inspect_magnitude_candidate", inspect)
    instance = provider.MagnitudeProvider(route)
    with pytest.raises(ValueError, match="changed during verification"):
        instance.verify_candidate(deadline=time.monotonic() + 10)
    assert instance._candidate is None


def grant(route, valid=lambda: True):
    return NativeCapacityGrant(route.model, route.context, route.kv, route.vram_cap_bytes,
                               route.vram_reserve_mib * 1024**2, "lease", lambda *a, **k: True, valid)


def test_provider_requires_live_grant_and_owns_only_its_service(route, monkeypatch):
    calls = []

    class Service:
        def __init__(self, **kwargs):
            calls.append("construct")

        def start(self):
            calls.append("start")

        def wait_listener(self, **kwargs):
            calls.append("listen")

        def inspect_protocol(self, **kwargs):
            calls.append("protocol")

        def find_local_model(self, *args, **kwargs):
            return "local:abc"

        def configure_context(self, *args, **kwargs):
            calls.append("context")

        def plan_load(self, *args, **kwargs):
            return "plan"

        def ensure_instance(self, plan, **kwargs):
            assert plan == "plan" and kwargs["grant"].lease_id == "lease"
            calls.append("load")
            return {"id": "instance"}

        def close(self, *, timeout=10.0):
            calls.append("close")

    monkeypatch.setattr(provider, "MagnitudeOwnedService", Service)
    monkeypatch.setattr(provider, "inspect_magnitude_candidate", lambda *a, **k: {
        "model_bytes": 8, "executable_sha256": "c" * 64, "manifest_sha256": "d" * 64,
        "runtime_closure_verified": True,
        "runtime_files": [{"path": str(route.executable), "sha256": "c" * 64,
                           "size_bytes": route.executable.stat().st_size}]})
    instance = provider.MagnitudeProvider(route)
    kwargs = dict(deadline=time.monotonic() + 20, should_stop=None,
                  post_unload_admission=lambda: {"state": "admitted"})
    with pytest.raises(PermissionError):
        instance.prepare(route.model, **kwargs)
    with scoped_native_capacity_grant(grant(route, lambda: False)), pytest.raises(PermissionError):
        instance.prepare(route.model, **kwargs)
    assert not calls
    with scoped_native_capacity_grant(grant(route)):
        instance.prepare(route.model, **kwargs)
        with pytest.raises(PermissionError, match="another job"):
            instance.prepare(route.model, **kwargs)
    assert calls == ["construct", "start", "listen", "protocol", "context", "load"]
    instance.close()
    assert calls[-1] == "close" and instance.service is None


def test_missing_runtime_closure_blocks_service_creation(route, monkeypatch):
    calls = []

    class Service:
        def __init__(self, **kwargs):
            calls.append("construct")

    monkeypatch.setattr(provider, "MagnitudeOwnedService", Service)
    monkeypatch.setattr(provider, "inspect_magnitude_candidate", lambda *a, **k: {
        "model_bytes": 8, "executable_sha256": "c" * 64, "manifest_sha256": "d" * 64,
        "runtime_closure_verified": False, "runtime_files": []})
    instance = provider.MagnitudeProvider(route)
    with scoped_native_capacity_grant(grant(route)), pytest.raises(PermissionError, match="dependency closure"):
        instance.prepare(route.model, deadline=time.monotonic() + 10, should_stop=None,
                         post_unload_admission=lambda: {"state": "admitted"})
    assert calls == []


def test_failed_load_closes_owned_service_and_revoked_grant_blocks_request(route, monkeypatch):
    calls = []

    class Service:
        def __init__(self, **kwargs): pass
        def start(self): pass
        def wait_listener(self, **kwargs): pass
        def inspect_protocol(self, **kwargs): pass
        def find_local_model(self, *args, **kwargs): return "local:abc"
        def configure_context(self, *args, **kwargs): pass
        def plan_load(self, *args, **kwargs): raise ValueError("no fit")
        def close(self, *, timeout=10.0): calls.append("close")

    monkeypatch.setattr(provider, "MagnitudeOwnedService", Service)
    monkeypatch.setattr(provider, "inspect_magnitude_candidate", lambda *a, **k: {
        "model_bytes": 8, "executable_sha256": "c" * 64, "manifest_sha256": "d" * 64,
        "runtime_closure_verified": True,
        "runtime_files": [{"path": str(route.executable), "sha256": "c" * 64,
                           "size_bytes": route.executable.stat().st_size}]})
    instance = provider.MagnitudeProvider(route)
    with scoped_native_capacity_grant(grant(route)), pytest.raises(ValueError, match="no fit"):
        instance.prepare(route.model, deadline=time.monotonic() + 10, should_stop=None,
                         post_unload_admission=lambda: {"state": "admitted"})
    assert calls == ["close"] and instance.service is None
    instance.service, instance.native_id, instance.instance = object(), "local:abc", {}
    instance.grant = grant(route, lambda: False)
    assert instance.request("/api/chat", {"model": route.model})["request_not_sent"]


def test_listing_does_not_claim_unverified_digest_and_inventory_fails_closed(route):
    instance = provider.MagnitudeProvider(route)
    assert instance.listing()["digest"] is None
    assert instance.inventory() == {"complete": True, "models": []}
    instance.service = SimpleNamespace(guard=None)
    assert instance.inventory() == {"complete": False, "models": []}
    class Guard:
        instance_id = "owned"
        def __call__(self, peer): return True

    instance.service.guard = Guard()
    instance.instance = {"id": "ready"}
    instance.grant = grant(route)
    assert instance.inventory()["models"][0]["endpoint_id"] == "owned"
    instance.service = None
    route.model_path.unlink()
    assert instance.listing() is None


def test_inventory_requires_live_grant_and_observed_cuda_device(route):
    class Guard:
        instance_id = "owned"
        def __call__(self, peer): return True

    instance = provider.MagnitudeProvider(route)
    instance.service = SimpleNamespace(guard=Guard())
    instance.instance = {"lifecycle": {}}
    instance.grant = grant(route, lambda: False)
    assert instance.inventory() == {"complete": False, "models": []}
    instance.grant = grant(route)
    assert instance.inventory()["models"][0]["placement_observed"] is False
    instance.instance = {"lifecycle": {"device": {"backend": "cuda", "id": "cuda:0"}}}
    assert instance.inventory()["models"][0]["placement_observed"] is True

    from local_ai_hub.resident_model_projection import resident_model_snapshot

    runtime = SimpleNamespace(loaded_model_inventory=lambda **kwargs: {
        **instance.inventory(), "backend_available": True})
    snapshot = resident_model_snapshot(runtime)
    assert snapshot["loaded_models_available"] is True
    row = snapshot["loaded_model_details"][0]
    assert row["name"] == route.model and row["backend"] == "magnitude"
    assert row["placement_observed"] is True
    assert row["placement_source"] == "magnitude_native_lifecycle"


def test_magnitude_only_route_enables_text_tasks_without_ollama(route):
    from local_ai_hub.features import FeatureSet

    config = {"models": {"general": route.model}, "ollama": {"enabled": False},
              "llama_cpp": {"mode": "off"}, "magnitude": {"enabled": True, "model": route.model}}
    assert FeatureSet(config).tasks is True
    config["magnitude"]["enabled"] = False
    assert FeatureSet(config).tasks is False


def test_host_reserve_rejects_low_or_unknown_memory(route, monkeypatch):
    instance = provider.MagnitudeProvider(route)
    monkeypatch.setattr(provider, "_host_memory_available", lambda: route.host_reserve_bytes - 1)
    assert not instance._host_memory_admitted()
    monkeypatch.setattr(provider, "_host_memory_available", lambda: None)
    assert not instance._host_memory_admitted()
    monkeypatch.setattr(provider, "_host_memory_available", lambda: route.host_reserve_bytes)
    assert instance._host_memory_admitted()


def test_route_requires_explicit_complete_configuration(route):
    assert provider.MagnitudeRoute.from_config({}) is None
    with pytest.raises(ValueError):
        provider.MagnitudeRoute.from_config({"magnitude": {"enabled": True}})
    config = {"enabled": True, "model": route.model, "model_path": str(route.model_path),
              "revision": route.revision, "sha256": route.sha256, "executable": str(route.executable),
              "installation": str(route.installation), "model_store": str(route.model_store),
              "cache_root": str(route.cache_root), "port": route.port, "context_tokens": route.context,
              "vram_cap_bytes": route.vram_cap_bytes, "vram_reserve_mib": route.vram_reserve_mib}
    assert provider.MagnitudeRoute.from_config({"magnitude": config}) == route
    for invalid_model in (" fixture", "fixture ", "fixture\x00"):
        with pytest.raises(ValueError, match="exact model identity"):
            provider.MagnitudeRoute.from_config({"magnitude": {**config, "model": invalid_model}})
    for invalid_index in (False, 0.0, "0", 1):
        with pytest.raises(ValueError, match="capacity configuration"):
            provider.MagnitudeRoute.from_config({"magnitude": {**config, "gpu_index": invalid_index}})
    config["model_store"] = str(route.model_path.parent / "other-store")
    with pytest.raises(ValueError, match="configured model store"):
        provider.MagnitudeRoute.from_config({"magnitude": config})
    config["model_path"] = str(route.model_path.parent / "other-store" / ".." / "outside.gguf")
    with pytest.raises(ValueError, match="configured model store"):
        provider.MagnitudeRoute.from_config({"magnitude": config})


def test_execution_identity_requires_native_properties_and_owned_ready_device(route, monkeypatch):
    from local_ai_hub import backend_execution_identity

    instance = provider.MagnitudeProvider(route)
    instance._model_stat = provider.model_file_stat_identity(route.model_path)
    instance._candidate = {"model_bytes": 8, "executable_sha256": "c" * 64}
    instance.grant = grant(route)
    instance.native_id = "local:abc"
    instance.instance = {"lifecycle": {"device": {"backend": "cuda", "id": "cuda:abc"}}}
    properties = {"model_path": str(route.model_path), "model_size_bytes": 8,
                  "chat_template": "template", "build_info": "build"}
    instance.service = SimpleNamespace(guard=lambda peer: True, model_properties=lambda *a, **k: properties)
    monkeypatch.setattr(backend_execution_identity, "_file_identity", lambda *a, **k: {
        "digest": route.sha256, "quantization": "GGUF:1", "tokenizer_digest": "d" * 64, "size_bytes": 8})
    identity = instance.execution_identity(route.model)
    assert identity["model_digest"] == route.sha256 and identity["device"] == "cuda:abc"
    assert instance.execution_identity(route.model, {"options": {"num_ctx": 99999}}) is None
    assert identity["device_observation"] == "owned_ready_instance_at_creation"
    properties["chat_template"] = "changed template"
    changed = instance.execution_identity(route.model)
    assert changed["template_digest"] != identity["template_digest"]
    properties["build_info"] = "changed build"
    assert instance.execution_identity(route.model)["runtime_version"] != changed["runtime_version"]
    properties["model_path"] = str(route.model_path.parent / "other.gguf")
    assert instance.execution_identity(route.model) is None


def test_candidate_preflight_reuses_unchanged_bytes_without_starting_service(route, monkeypatch):
    calls = []

    def inspect(*args, **kwargs):
        calls.append(kwargs)
        return {"model_sha256": route.sha256}

    monkeypatch.setattr(provider, "inspect_magnitude_candidate", inspect)
    instance = provider.MagnitudeProvider(route)
    deadline = time.monotonic() + 10
    assert instance.verify_candidate(deadline=deadline)["model_sha256"] == route.sha256
    instance.verify_candidate(deadline=deadline)
    assert len(calls) == 1 and calls[0]["deadline"] == deadline and instance.service is None
    route.model_path.write_bytes(b"GGUFchanged")
    instance.verify_candidate(deadline=deadline)
    assert len(calls) == 2
    with pytest.raises(InterruptedError):
        instance.verify_candidate(deadline=deadline, should_stop=lambda: True)


def test_loaded_details_preserve_owned_magnitude_identity_and_reject_unverified_rows():
    from local_ai_hub.ollama import OllamaRuntime

    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = lambda *a, **k: {"models": [{"name": "nemo95", "size": 20, "size_vram": 20}]}
    row = {"name": "nemo95", "backend": "magnitude", "status": "loaded",
           "placement_observed": True, "placement_source": "magnitude_native_lifecycle"}
    runtime.magnitude = SimpleNamespace(supports=lambda name: name == "nemo95",
                                        inventory=lambda: {"complete": True, "models": [row]})
    assert runtime.loaded_model_details() == [row]
    runtime.magnitude.inventory = lambda: {"complete": False, "models": []}
    assert runtime.loaded_model_details(force_refresh=True) == []


def test_native_metadata_routes_include_magnitude_without_other_backends():
    from local_ai_hub.ollama import OllamaRuntime

    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}
    installed = {"name": "nemo95", "backend": "magnitude", "context_length": 4096}
    loaded = {"name": "nemo95", "backend": "magnitude", "status": "loaded", "digest": "a" * 64}
    runtime.magnitude = SimpleNamespace(supports=lambda name: name == "nemo95",
                                        listing=lambda: installed,
                                        inventory=lambda: {"complete": True, "models": [loaded]})
    assert runtime.request("/api/version")["provider"] == "magnitude"
    assert runtime.request("/api/tags")["models"] == [installed]
    assert runtime.request("/api/show", {"model": "nemo95"})["details"]["backend"] == "magnitude"
    assert runtime.request("/api/ps")["models"][0]["digest"] == "a" * 64
    runtime.magnitude.inventory = lambda: {"complete": False, "models": []}
    assert "error" in runtime.request("/api/ps")


def test_cached_execution_identity_requires_live_grant(route):
    from local_ai_hub.model_file_identity import model_file_stat_identity

    instance = provider.MagnitudeProvider(route)
    live = [True]
    instance.grant = grant(route, valid=lambda: live[0])
    properties = {"model_path": str(route.model_path), "model_size_bytes": 8,
                  "chat_template": "template", "build_info": "build"}
    instance.service = SimpleNamespace(guard=lambda peer: True, model_properties=lambda *a, **k: properties)
    instance.instance = {"lifecycle": {"device": {"backend": "cuda", "id": "cuda:abc"}}}
    instance.native_id = "local:test"
    instance._candidate = {"model_sha256": route.sha256, "model_bytes": 8, "executable_sha256": "c" * 64}
    instance._model_stat = model_file_stat_identity(route.model_path)
    instance._execution_proof = {"model_digest": route.sha256, "quantization": "GGUF:1",
                                 "tokenizer_digest": "d" * 64, "size_bytes": 8}
    assert instance.execution_identity(route.model)["model_digest"] == route.sha256
    live[0] = False
    assert instance.execution_identity(route.model) is None


def test_configured_runtime_rejects_unadmitted_magnitude_dispatch(tmp_path, monkeypatch):
    from local_ai_hub import ollama
    from local_ai_hub.ollama import OllamaRuntime

    def unexpected_http(*args, **kwargs):
        pytest.fail("unadmitted Magnitude request reached an HTTP backend")

    monkeypatch.setattr(ollama, "_open_interruptible_response", unexpected_http)
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"enabled": False}, "llama_cpp": {"mode": "off"},
        "magnitude": {
            "enabled": True, "model": "nemo95", "revision": "a" * 40, "sha256": "b" * 64,
            "model_path": str(tmp_path / "models" / "model.gguf"),
            "model_store": str(tmp_path / "models"), "executable": str(tmp_path / "runtime.exe"),
            "installation": str(tmp_path / "installation.json"), "cache_root": str(tmp_path / "cache"),
            "port": 18080, "context_tokens": 4096, "vram_cap_bytes": 1000000000,
            "vram_reserve_mib": 100,
        },
    }
    runtime = OllamaRuntime(config)
    assert runtime.magnitude is not None and runtime.magnitude.supports("nemo95")
    result = runtime.request("/api/generate", {"model": "nemo95", "prompt": "fixture"}, timeout=3)
    assert result["success"] is False and result["request_not_sent"] is True
    assert result["operation_not_started"] is True and result["retryable"] is False
    assert result["error"] == "Magnitude instance is not admitted"
    assert runtime.magnitude.service is None


def test_unload_requires_exact_owned_inventory(route, monkeypatch):
    instance = provider.MagnitudeProvider(route)
    row = {"name": route.model, "model": route.model, "backend": "magnitude", "endpoint_id": "owned", "digest": route.sha256}
    closed = []
    instance.service = SimpleNamespace(close=lambda **kw: closed.append(kw))
    monkeypatch.setattr(instance, "inventory", lambda: {"complete": True, "models": [row]})
    assert not instance.unload({**row, "endpoint_id": "foreign"})
    assert not instance.unload(row, deadline=time.monotonic() - 1)
    assert not closed
    assert instance.unload(row, deadline=time.monotonic() + 2)
    assert len(closed) == 1 and instance.service is None
