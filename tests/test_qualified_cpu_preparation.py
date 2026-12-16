from __future__ import annotations

import copy
import json
import time
from types import SimpleNamespace

import pytest

from capability_evidence_support import config as evidence_config
from local_ai_hub.model_capability_matrix import execution_settings_identity
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected, ModelPreparationCancelled
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.tiered_ollama import TieredOllamaRuntime


def prepared_runtime(tmp_path, *, existing=None, loaded_vram=0, loaded_context=4096):
    cfg = {**evidence_config(),
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 5},
        "ollama": {"enabled": True}, "llama_cpp": {"mode": "off"}, "scheduler": {"switch_cooldown_seconds": 0},
        "models": {"fast_code": "small:1.5b"}, "model_execution": {"fast": {"context_tokens": 4096, "max_context_tokens": 4096}}}
    payload = {"model": "small:1.5b", "prompt": "ERROR", "system": "", "stream": False,
               "options": {"num_ctx": 4096, "num_predict": 64, "num_gpu": 0, "num_thread": 1}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text("{}")
    resource = {"route_kind": "runtime_cpu", "model": payload["model"], "provider": "ollama",
        "device_kind": "cpu", "model_digest": "a" * 64, "model_size_bytes": 90_000_000,
        "required_memory_bytes": 256_000_000, "cpu_threads": 1,
        "execution_settings_hash": execution_settings_identity(payload), "payload": payload}
    backend = object.__new__(OllamaRuntime)
    backend.config, backend.timeout, backend.base_url = cfg, 5, "http://127.0.0.1:11434"
    backend.model_policy = ModelExecutionPolicy(cfg)
    backend._meta_cache, backend._meta_cache_at = {}, {}
    backend._mixed_fallback_model, backend._mixed_fallback_guard = "", None
    backend._is_embedding_model = lambda _model: False
    backend.llama_cpp = SimpleNamespace(ensure_model=lambda *_a, **_kw: pytest.fail("CPU request attempted a GPU/native fallback"))
    rows = [] if existing is None else [dict(existing)]
    calls = []

    def request(endpoint, payload=None, **kwargs):
        calls.append((endpoint, payload, kwargs))
        if endpoint == "/api/ps":
            return {"models": copy.deepcopy(rows)}
        if endpoint == "/api/tags":
            return {"models": [{"name": "small:1.5b", "size": 90_000_000, "digest": "a" * 64}]}
        if endpoint == "/api/version":
            return {"version": "test-runtime.1"}
        pytest.fail("unexpected metadata operation: " + endpoint)

    def load(endpoint, payload, _callback, **kwargs):
        calls.append((endpoint, copy.deepcopy(payload), kwargs))
        assert kwargs["force_ollama"] is True and payload["options"]["num_predict"] == 0
        rows[:] = [{"name": "small:1.5b", "model": "small:1.5b", "size": 90_000_000,
                    "size_vram": loaded_vram, "context_length": loaded_context}]
        return {"done": True, "done_reason": "load"}

    backend.request = request
    backend._request_stream_tracked = load
    backend.resource_status = lambda: {"available": False}
    backend.cpu_resource_status = lambda: {"available": True, "sample_age_seconds": 0,
        "cpu_usage_percent": 5, "logical_cores": 4, "memory_total_bytes": 8 * 1024**3,
        "memory_available_bytes": 6 * 1024**3}
    return backend, resource, calls, path


def admitted(resource):
    return {**resource, "state": "accepted", "owner": "cpu-session", "lease_id": "owned-lease"}


def test_configured_cpu_prepare_uses_runtime_identity_and_resource_lease_not_qualification(tmp_path):
    runtime, resource, calls, path = prepared_runtime(tmp_path)
    path.write_text("{}")
    assert runtime.prepare_model(resource["model"], execution_admission=admitted(resource)) == []

    loads = [row for row in calls if row[0] == "/api/generate"]
    assert len(loads) == 1 and loads[0][1]["options"]["num_gpu"] == 0


def test_configured_cpu_prepare_forces_cpu_and_preserves_deadline(tmp_path):
    runtime, resource, calls, _path = prepared_runtime(tmp_path)
    limit = time.monotonic() + 2
    assert runtime.prepare_model(resource["model"], execution_admission=admitted(resource), deadline=limit) == []
    loads = [row for row in calls if row[0] == "/api/generate"]
    assert len(loads) == 1
    assert loads[0][1]["options"] == {"num_ctx": 4096, "num_predict": 0, "num_gpu": 0, "num_thread": 1}
    assert loads[0][2]["deadline"] == limit


def test_cpu_model_load_does_not_need_a_quality_manifest(tmp_path):
    runtime, resource, calls, path = prepared_runtime(tmp_path)
    path.write_text("not a qualification manifest")

    assert runtime.prepare_model(resource["model"], execution_admission=admitted(resource)) == []
    assert len([row for row in calls if row[0] == "/api/generate"]) == 1


def test_changed_cpu_model_identity_cannot_load(tmp_path):
    runtime, resource, calls, path = prepared_runtime(tmp_path)
    resource["model_digest"] = "b" * 64
    with pytest.raises(ModelPreparationAdmissionRejected) as error:
        runtime.prepare_model(resource["model"], execution_admission=admitted(resource))
    assert error.value.admission["reason"] == "cpu_runtime_model_changed"
    assert error.value.operation_not_started is True and calls


@pytest.mark.parametrize("vram", [1, 90_000_000])
def test_cpu_prepare_never_relocates_existing_mixed_or_gpu_model(tmp_path, vram):
    row = {"name": "small:1.5b", "size": 90_000_000, "size_vram": vram, "context_length": 4096}
    runtime, resource, calls, _path = prepared_runtime(tmp_path, existing=row)
    with pytest.raises(ModelPreparationAdmissionRejected) as error:
        runtime.prepare_model(resource["model"], execution_admission=admitted(resource))
    assert error.value.admission["reason"] == "cpu_runtime_residency_conflict"
    assert error.value.operation_not_started is True
    assert all(endpoint != "/api/generate" for endpoint, _, _ in calls)


def test_cpu_prepare_does_not_claim_success_when_backend_ignores_cpu_placement(tmp_path):
    runtime, resource, _calls, _path = prepared_runtime(tmp_path, loaded_vram=90_000_000)
    with pytest.raises(ModelPreparationAdmissionRejected) as error:
        runtime.prepare_model(resource["model"], execution_admission=admitted(resource))
    assert error.value.admission["reason"] == "cpu_runtime_residency_unverified"
    assert error.value.operation_not_started is False and error.value.evicted_models == []


def test_real_scheduler_prepares_qualified_cpu_without_gpu_capacity_and_retains_resident_ram(tmp_path):
    runtime, resource, calls, _path = prepared_runtime(tmp_path)
    scheduler = AffinityScheduler(runtime, runtime.config)
    budget = ExecutionBudget.from_request(runtime.config)
    try:
        with execution_budget_scope(budget):
            result = scheduler.submit(resource["model"], source="cpu-boundary-test", wait_timeout=2,
                execution_resource=resource, execute=lambda: {"success": True})
        assert result["success"] is True
        loads = [payload for endpoint, payload, _ in calls if endpoint == "/api/generate"]
        assert len(loads) == 1 and loads[0]["options"]["num_gpu"] == 0
        assert len(scheduler._background_cpu_leases) == 1, "resident model still owns its measured RAM"
        assert scheduler._internal_gpu_digest is None
        assert budget.snapshot()["usage"]["model_calls"] == 0, "a pure preload performs no inference"
    finally:
        scheduler.close()


def test_cpu_prepare_resizes_only_confirmed_cpu_residency_to_exact_request_context(tmp_path):
    row = {"name": "small:1.5b", "size": 90_000_000, "size_vram": 0, "context_length": 8192}
    runtime, resource, calls, _path = prepared_runtime(tmp_path, existing=row)
    assert runtime.prepare_model(resource["model"], execution_admission=admitted(resource)) == []
    loads = [payload for endpoint, payload, _ in calls if endpoint == "/api/generate"]
    assert len(loads) == 1 and loads[0]["options"]["num_ctx"] == 4096


def test_cpu_prepare_rejects_ignored_context_before_generation_can_reload(tmp_path):
    runtime, resource, _calls, _path = prepared_runtime(tmp_path, loaded_context=8192)
    with pytest.raises(ModelPreparationAdmissionRejected) as error:
        runtime.prepare_model(resource["model"], execution_admission=admitted(resource))
    assert error.value.admission["reason"] == "cpu_runtime_residency_unverified"
    assert error.value.operation_not_started is False


def native_runtime(tmp_path, monkeypatch, *, warm=False):
    from local_ai_hub import backend_execution_identity as identity_module

    runtime, base_resource, _calls, _path = prepared_runtime(tmp_path)
    runtime.config["llama_cpp"]["mode"] = "on"
    payload = copy.deepcopy(base_resource["payload"])
    payload["options"]["native_backend_settings_hash"] = "e" * 64
    plan = {
        "model": payload["model"], "model_digest": "c" * 64, "provider": "llama.cpp-cpu",
        "device_kind": "cpu", "device": "cpu:x86_64", "runtime_version": "native-test:sha256:" + "f" * 64,
        "provider_settings_hash": "e" * 64, "cpu_threads": 1, "max_context_tokens": 8192,
        "allocated_context_tokens": 8192, "endpoint_url": "http://127.0.0.1:8080",
        "served_model": "native-small", "model_path": "/managed/model.gguf",
        "identity_source": "owned_managed_cpu_load_plan", "semantic_qualified": False,
    }
    observed = {**plan, "quantization": "Q4_K_M", "tokenizer_digest": "1" * 64,
                "template_digest": "2" * 64}
    resource = {
        "route_kind": "managed_native_cpu", "model": payload["model"], "provider": "llama.cpp-cpu",
        "device_kind": "cpu", "model_digest": plan["model_digest"], "device": plan["device"],
        "runtime_version": plan["runtime_version"], "provider_settings_hash": plan["provider_settings_hash"],
        "execution_settings_hash": execution_settings_identity(payload), "required_memory_bytes": 256_000_000,
        "cpu_threads": 1, "payload": payload,
    }
    state = {"loaded": warm, "plan": plan, "observed": observed,
             "during_load": lambda: None, "load_result": True}
    events = []

    def observe(_runtime, model, **kwargs):
        events.append(("observe", model, kwargs))
        return state["observed"] if state["loaded"] else None

    def verify(_runtime, model, **kwargs):
        events.append(("plan", model, kwargs))
        return state["plan"]

    def load(model, **kwargs):
        events.append(("load", model, kwargs))
        state["during_load"]()
        state["loaded"] = True
        return state["load_result"]

    monkeypatch.setattr(identity_module, "observe_llama_cpp_identity", observe)
    monkeypatch.setattr(identity_module, "verify_llama_cpp_cpu_load_plan", verify)
    runtime.llama_cpp = SimpleNamespace(ensure_model=load)
    runtime.cpu_route_device_for_model = lambda _model: "none"
    runtime.cpu_memory_estimate_for_model = lambda _model, _context, **_kwargs: {
        "required_memory_bytes": resource["required_memory_bytes"],
    }
    runtime.request = lambda endpoint, *_args, **_kwargs: ({"models": []} if endpoint == "/api/ps"
        else pytest.fail("native CPU preparation attempted Ollama metadata/fallback"))
    runtime._request_stream_tracked = lambda *_args, **_kwargs: pytest.fail("native CPU preparation attempted Ollama inference")
    return runtime, resource, state, events, _path


def test_real_scheduler_prepares_native_cpu_from_verified_plan_and_retains_ram(tmp_path, monkeypatch):
    runtime, resource, _state, events, _path = native_runtime(tmp_path, monkeypatch)
    scheduler = AffinityScheduler(runtime, runtime.config)
    budget = ExecutionBudget.from_request(runtime.config)
    try:
        with execution_budget_scope(budget):
            result = scheduler.submit(resource["model"], source="native-cpu-boundary-test", wait_timeout=2,
                execution_resource=resource, execute=lambda: {"success": True})
        assert result["success"] is True
        assert [event[0] for event in events] == ["observe", "plan", "load", "observe"]
        limits = {event[2]["deadline"] for event in events}
        assert len(limits) == 1 and next(iter(limits)) <= budget.deadline.deadline
        assert len(scheduler._background_cpu_leases) == 1
        assert scheduler._internal_gpu_digest is None
        assert budget.snapshot()["usage"]["model_calls"] == 0
    finally:
        scheduler.close()


def test_warm_native_cpu_identity_needs_no_load_or_fallback(tmp_path, monkeypatch):
    runtime, resource, _state, events, _path = native_runtime(tmp_path, monkeypatch, warm=True)
    assert runtime.prepare_model(resource["model"], execution_admission=admitted(resource)) == []
    assert [event[0] for event in events] == ["observe"]


def test_native_cpu_missing_owned_load_plan_cannot_start(tmp_path, monkeypatch):
    runtime, resource, state, events, _path = native_runtime(tmp_path, monkeypatch)
    state["plan"] = None
    with pytest.raises(ModelPreparationAdmissionRejected) as error:
        runtime.prepare_model(resource["model"], execution_admission=admitted(resource))
    assert error.value.admission["reason"] == "cpu_runtime_plan_unavailable"
    assert error.value.operation_not_started is True
    assert all(event[0] != "load" for event in events)


def test_native_cpu_allocation_above_measured_context_cannot_load(tmp_path, monkeypatch):
    runtime, resource, state, events, _path = native_runtime(tmp_path, monkeypatch)
    state["plan"]["max_context_tokens"] = 2048
    with pytest.raises(ModelPreparationAdmissionRejected) as error:
        runtime.prepare_model(resource["model"], execution_admission=admitted(resource))
    assert error.value.admission["reason"] == "cpu_runtime_plan_unavailable"
    assert error.value.operation_not_started is True and all(event[0] != "load" for event in events)


@pytest.mark.parametrize("changed_field,value", [("provider", "llama.cpp-sycl"), ("runtime_version", "changed-runtime")])
def test_native_cpu_observed_identity_change_retains_uncertain_scheduler_lease(tmp_path, monkeypatch, changed_field, value):
    runtime, resource, state, _events, _path = native_runtime(tmp_path, monkeypatch)
    state["observed"][changed_field] = value
    scheduler = AffinityScheduler(runtime, runtime.config)
    try:
        result = scheduler.submit(resource["model"], source="native-cpu-rejection-test", wait_timeout=2,
            execution_resource=resource, execute=lambda: pytest.fail("unverified native execution was dispatched"))
        assert result["success"] is False
        assert len(scheduler._background_cpu_leases) == 1
        assert any(record["outcome_unknown"] for record in scheduler._cpu_model_leases.values())
        assert scheduler._internal_gpu_digest is None
    finally:
        scheduler.close()


def test_native_cpu_revocation_during_load_is_rechecked_before_inference(tmp_path, monkeypatch):
    runtime, resource, state, _events, _path = native_runtime(tmp_path, monkeypatch)
    state["during_load"] = lambda: state["observed"].update(model_digest="d" * 64)
    with pytest.raises(ModelPreparationAdmissionRejected) as error:
        runtime.prepare_model(resource["model"], execution_admission=admitted(resource))
    assert error.value.admission["reason"] == "cpu_runtime_identity_unverified"
    assert error.value.operation_not_started is False


def test_native_cpu_cancellation_after_load_keeps_operation_started(tmp_path, monkeypatch):
    runtime, resource, state, events, _path = native_runtime(tmp_path, monkeypatch)
    state["cancelled"] = False
    state["during_load"] = lambda: state.update(cancelled=True)
    with pytest.raises(ModelPreparationCancelled) as error:
        runtime.prepare_model(resource["model"], execution_admission=admitted(resource), should_stop=lambda: state["cancelled"])
    assert error.value.operation_not_started is False
    assert [event[0] for event in events] == ["observe", "plan", "load"]


def tiered_cpu_runtime(tmp_path):
    from test_tiered_ollama_runtime import FakeRuntime

    backend, resource, calls, path = prepared_runtime(tmp_path)
    peer = FakeRuntime([{"name": "externally-owned-gpu-model"}])
    runtime = TieredOllamaRuntime(backend.config, fast_runtime=backend, smart_runtime=peer)
    return runtime, backend, peer, resource, calls, path


def test_tiered_exact_cpu_prepare_and_all_dispatch_methods_preserve_external_gpu(tmp_path):
    runtime, backend, peer, resource, _calls, _path = tiered_cpu_runtime(tmp_path)
    limit = time.monotonic() + 2
    stop = lambda: False
    assert runtime.prepare_model(resource["model"], execution_admission=admitted(resource),
        should_stop=stop, deadline=limit) == []
    dispatches = []

    def dispatch(endpoint, payload, *_args, **kwargs):
        dispatches.append((endpoint, payload, kwargs))
        return {"done": True, "response": "ok"}

    backend.request = backend.request_stream = backend.request_interruptible = dispatch
    payload = copy.deepcopy(resource["payload"])
    assert runtime.request("/api/generate", payload, timeout=1, should_stop=stop, deadline=limit)["done"]
    assert runtime.request_stream("/api/generate", payload, lambda _chunk: None,
        timeout=1, should_stop=stop, deadline=limit)["done"]
    assert runtime.request_interruptible("/api/generate", payload, stop, timeout=1, deadline=limit)["done"]
    assert len(dispatches) == 3 and all(row[2]["deadline"] <= limit for row in dispatches)
    assert peer.events == [] and peer.loaded == [{"name": "externally-owned-gpu-model"}]
    assert runtime._handoff_count == 0


def test_tiered_cpu_unprepared_and_changed_context_never_dispatch_manifest_is_not_runtime_authority(tmp_path):
    runtime, backend, peer, resource, calls, path = tiered_cpu_runtime(tmp_path)
    payload = copy.deepcopy(resource["payload"])
    result = runtime.request("/api/generate", payload)
    assert result["error_code"] == "execution_contract_mismatch" and calls == []
    runtime.prepare_model(resource["model"], execution_admission=admitted(resource))
    backend.request = lambda *_args, **_kwargs: {"done": True}
    changed = copy.deepcopy(payload)
    changed["options"]["num_ctx"] = 8192
    result = runtime.request("/api/generate", changed)
    assert result["error_code"] == "execution_contract_mismatch" and result["operation_not_started"]
    path.write_text("{}")
    backend.request_interruptible = lambda *_args, **_kwargs: {"done": True}
    result = runtime.request_interruptible("/api/generate", payload, lambda: False, timeout=1)
    assert result["done"] is True
    assert peer.events == [] and runtime._handoff_count == 0


def test_tiered_metadata_with_model_field_never_loads_or_unloads_either_tier(tmp_path):
    runtime, backend, peer, resource, _calls, _path = tiered_cpu_runtime(tmp_path)
    metadata = []
    backend.request = lambda endpoint, payload, *_args, **_kwargs: metadata.append((endpoint, payload)) or {"ok": True}
    for endpoint in ("/api/show", "/api/tags", "/api/version", "/api/ps"):
        assert runtime.request(endpoint, {"model": resource["model"]})["ok"]
    assert len(metadata) == 4 and peer.events == [] and runtime._handoff_count == 0
