from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub.cache import stable_hash
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.pipeline import LocalAgentPipeline
from local_ai_hub.prompt_contracts import MODEL_SUBSTITUTION_CONTRACT_VERSION
from tests.test_local_model_availability import _offline_services


@pytest.mark.parametrize(("changes", "explicit", "recovers"), [
    ({}, False, True),
    ({}, True, False),
    ({"outcome_unknown": True}, False, False),
    ({"cleanup_unconfirmed": True}, False, False),
    ({"terminal": False}, False, False),
    ({"error_code": "gpu_outcome_unknown"}, False, False),
])
def test_model_capacity_fallback_requires_confirmed_unstarted_request(changes, explicit, recovers):
    requested, fallback = "primary:local", "fallback:local"
    service, calls = _service(requested, fallback)
    submitted = []

    def submit(model, *, execute, **kwargs):
        submitted.append(model)
        if model == requested:
            return {"success": False, "error": "insufficient VRAM",
                    "error_code": "vram_budget_after_unload",
                    "admission": {"state": "rejected", "reason": "vram_budget_after_unload"},
                    "operation_not_started": True, "terminal": True, "retryable": False, **changes}
        return execute()

    service.scheduler = SimpleNamespace(submit=submit)
    result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                               source="review", route={"model_override": explicit}, priority=5, use_cache=False)
    assert result["success"] is recovers
    assert submitted == ([requested, fallback] if recovers else [requested])
    assert calls == ([fallback] if recovers else [])


def _service(requested: str, fallback: str, *, fail_requested: bool = True):
    service = _offline_services()
    service.config["models"] = {
        "fast_code": "qwen2.5-coder:3b", "general": "qwen2.5-coder:3b",
        "heavy_code": requested, "reasoning": fallback,
    }
    service.config["resilience"]["model_fallbacks"] = {requested: [fallback]}
    service.model_policy = ModelExecutionPolicy(service.config)
    calls = []

    def request(_endpoint, payload, _on_chunk, **_kwargs):
        model = payload["model"]
        calls.append(model)
        if model == requested and fail_requested:
            return {"error": "model failed to load before generation started"}
        return {"response": "Fresh grounded answer.", "done": True}

    service.runtime = SimpleNamespace(is_online=lambda: True, request_stream=request)
    service.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kwargs: execute())
    return service, calls


@pytest.mark.parametrize(("explicit", "unknown", "recovers"), [
    (False, False, True), (True, False, False), (False, True, False),
])
def test_missing_basalt_pack_fallback_requires_confirmed_unstarted_request(explicit, unknown, recovers):
    requested, fallback = "primary:local", "fallback:local"
    service, calls = _service(requested, fallback)

    def request(_endpoint, payload, _on_chunk, **_kwargs):
        calls.append(payload["model"])
        if payload["model"] == requested:
            return {"error": "pack unavailable", "error_code": "basalt_model_pack_missing",
                    "admission": {"state": "rejected", "reason": "basalt_model_pack_missing"},
                    "operation_not_started": True, "terminal": True, "retryable": False,
                    "outcome_unknown": unknown}
        return {"response": "Fresh grounded answer.", "done": True}

    service.runtime.request_stream = request
    result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                               source="review", route={"model_override": explicit}, priority=5, use_cache=False)
    assert result["success"] is recovers
    assert calls == ([requested, fallback] if recovers else [requested])


@pytest.mark.parametrize("reason", ["basalt_model_pack_missing", "vram_budget_after_unload"])
def test_confirmed_model_refusal_recovers_through_real_scheduler(reason):
    from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected
    from local_ai_hub.scheduler import AffinityScheduler
    from tests.scheduler_fixture_support import fresh_gpu_resource

    requested, fallback = "primary:local", "fallback:local"
    service, calls = _service(requested, fallback)
    prepared = []

    def prepare(model, **_kwargs):
        prepared.append(model)
        if model == requested:
            raise ModelPreparationAdmissionRejected({"state": "rejected", "reason": reason,
                                                     "operation_not_started": True})
        return []

    service.runtime.prepare_model = prepare
    service.runtime.loaded_models = lambda: []
    service.runtime.loaded_model_details = lambda: []
    service.runtime.resource_status = fresh_gpu_resource
    service.scheduler = AffinityScheduler(service.runtime, {
        "scheduler": {"max_parallel": 1, "max_queue": 8, "max_loaded_models": 1},
        "preprocessing": {"idle_grace_seconds": 0, "model_switch_idle_seconds": 0},
        "models": {}, "model_execution": {},
    })
    try:
        result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                                   source="review", priority=5, use_cache=False)
        assert result["success"] is True, (result, prepared, calls)
        assert prepared == [requested, fallback]
        assert calls == [fallback]
    finally:
        service.scheduler.close()


@pytest.mark.parametrize("change", [
    {"admission": {"state": "rejected", "reason": ["basalt_model_pack_missing"]}},
    {"admission": {"state": "admitted", "reason": "basalt_model_pack_missing"}},
    {"error_code": "different_reason"}, {"success": True}, {"partial": True},
    {"incomplete": True}, {"request_sent": True}, {"generation_dispatched": True},
])
def test_missing_basalt_fallback_rejects_contradictory_evidence(change):
    from local_ai_hub.service_generation import _missing_basalt_before_dispatch

    response = {"operation_not_started": True, "error_code": "basalt_model_pack_missing",
                "admission": {"state": "rejected", "reason": "basalt_model_pack_missing"}, **change}
    assert _missing_basalt_before_dispatch(response) is False


def test_real_basalt_missing_pack_recovers_without_native_start(tmp_path, monkeypatch):
    from local_ai_hub.ollama import OllamaRuntime
    from local_ai_hub.scheduler import AffinityScheduler
    from tests.scheduler_fixture_support import fresh_gpu_resource

    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware",
                        lambda *a, **k: {"basalt": {"compatible": True, "candidate": True}})
    engine, python = tmp_path / "engine.exe", tmp_path / "python.exe"
    engine.touch()
    python.touch()
    primary, fallback = "basalt:missing", "fallback:local"
    service, calls = _service(primary, fallback)
    service.config["basalt"] = {
        "enabled": True, "executable": str(engine), "python": str(python),
        "models": {primary: {"pack": str(tmp_path / "absent.basalt"), "alias": "missing"}},
    }
    service.config["server"] = {"ollama_url": "http://127.0.0.1:1", "state_dir": str(tmp_path)}
    runtime = OllamaRuntime(service.config)
    assert runtime.basalt is not None, runtime.basalt_error
    assert runtime.basalt.preparation_blocker(primary) == "basalt_model_pack_missing"
    prepared = []

    def prepare_other(model, **_kwargs):
        prepared.append(model)
        assert model == fallback
        return []

    def request(_endpoint, payload, _on_chunk, **_kwargs):
        calls.append(payload["model"])
        return {"response": "Fallback answer.", "done": True}

    monkeypatch.setattr(runtime, "_prepare_model_impl", prepare_other)
    monkeypatch.setattr(runtime, "request_stream", request)
    monkeypatch.setattr(runtime, "is_online", lambda: True)
    monkeypatch.setattr(runtime, "loaded_model_inventory", lambda **_kwargs: {"complete": True, "models": []})
    monkeypatch.setattr(runtime, "loaded_models", lambda: [])
    monkeypatch.setattr(runtime, "loaded_model_details", lambda: [])
    monkeypatch.setattr(runtime, "resource_status", fresh_gpu_resource, raising=False)
    service.runtime = runtime
    service.scheduler = AffinityScheduler(runtime, {
        "scheduler": {"max_parallel": 1, "max_queue": 8, "max_loaded_models": 1},
        "preprocessing": {"idle_grace_seconds": 0, "model_switch_idle_seconds": 0},
        "models": {}, "model_execution": {},
    })
    try:
        result = service._generate(primary, "Review the supplied source.", "", 64, 0.0,
                                   source="review", priority=5, use_cache=False)
        assert result["success"] is True, result
        assert result["model"] == fallback and result["fallback_used"] is True
        assert prepared == [fallback] and calls == [fallback]
    finally:
        service.scheduler.close()


@pytest.mark.parametrize("contradiction", ["request_sent", "generation_dispatched", "partial", "incomplete"])
def test_missing_pack_cannot_retry_with_contradictory_dispatch(contradiction):
    requested, fallback = "primary:local", "fallback:local"
    service, calls = _service(requested, fallback)

    def request(_endpoint, payload, _on_chunk, **_kwargs):
        calls.append(payload["model"])
        return {"error": "pack unavailable", "error_code": "basalt_model_pack_missing",
                "admission": {"state": "rejected", "reason": "basalt_model_pack_missing"},
                "operation_not_started": True, "retryable": True, contradiction: True}

    service.runtime.request_stream = request
    result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                               source="review", priority=5, use_cache=False)
    assert result["success"] is False
    assert calls == [requested]


@pytest.mark.parametrize("candidate", [
    "qwen2.5-coder:0.5b", "qwen2.5-coder:1.5b", "qwen2.5-coder:3b",
    "fixture-preprocess:custom", "qwen3-vl:4b", "custom:14b",
])
@pytest.mark.parametrize("source", ["review", "delegate:reasoning", "complete_code"])
def test_backend_failure_uses_configured_fallback_without_name_qualification(candidate, source):
    from local_ai_hub.model_retirement import is_retired_model_on_host

    requested = "qwen2.5-coder:7b"
    service, calls = _service(requested, candidate)

    result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                               source=source, priority=5, use_cache=False)

    allowed = not is_retired_model_on_host(candidate)
    assert result["success"] is allowed
    assert calls == ([requested, candidate] if allowed else [requested])
    assert service.fallback_count == int(allowed)


@pytest.mark.parametrize("source", ["review", "delegate:reasoning", "complete_code", "pipeline:worker"])
def test_backend_failure_can_use_known_candidate_with_preserved_task_scope(source):
    requested = "qwen2.5-coder:7b-instruct-q4_K_M"
    fallback = "qwen2.5-coder:14b-instruct-q4_K_M"
    service, calls = _service(requested, fallback)

    result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                               source=source, priority=5, use_cache=False)

    assert result["success"] is True
    assert result["model"] == fallback
    assert result["requested_model"] == requested
    assert result["fallback_used"] is True
    assert calls == [requested, fallback]


@pytest.mark.parametrize(("route", "source"), [
    ({"task_type": "review"}, "opaque:caller"),
    ({"task_type": "undeclared"}, "review"),
    (None, "unknown:reasoning"),
    (None, "delegate:undeclared"),
    (None, "pipeline:undeclared"),
])
def test_configured_fallback_does_not_require_a_named_task_scope(route, source):
    requested, fallback = "qwen2.5-coder:7b", "qwen2.5-coder:14b"
    service, calls = _service(requested, fallback)

    result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                               source=source, route=route, priority=5, use_cache=False)

    assert result["success"] is True
    assert calls == [requested, fallback]


@pytest.mark.parametrize("fail_requested", [True, False])
def test_explicit_custom_model_executes_without_inventing_an_automatic_replacement(fail_requested):
    requested = "custom:7b"
    service, calls = _service(requested, "qwen2.5-coder:14b", fail_requested=fail_requested)

    result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                               source="review", route={"model_override": True}, priority=5, use_cache=False)

    assert result["success"] is (not fail_requested)
    assert calls == [requested]


def test_generation_cache_does_not_reuse_pre_scope_contract_entry(monkeypatch):
    from local_ai_hub import service_generation

    requested = "qwen2.5-coder:7b"
    service, calls = _service(requested, "qwen2.5-coder:14b", fail_requested=False)
    cache = {}
    observed = []
    original_key = service_generation.generation_cache_key

    def key_with_previous_entry(**kwargs):
        execution = dict(kwargs["execution"])
        observed.append(dict(execution))
        execution.pop("model_substitution_contract")
        prior = original_key(**{**kwargs, "execution": execution})
        cache[prior] = {"success": True, "text": "Old unsupported model result.", "model": "custom:14b"}
        return original_key(**kwargs)

    def cached(key, compute, **_kwargs):
        if key in cache:
            return cache[key], True, False
        return compute(), False, False

    monkeypatch.setattr(service_generation, "generation_cache_key", key_with_previous_entry)
    service.generation_cache = SimpleNamespace(get_or_compute=cached)
    result = service._generate(requested, "Review the supplied source.", "", 64, 0.0,
                               source="review", priority=5)

    assert observed[0]["model_substitution_contract"] == MODEL_SUBSTITUTION_CONTRACT_VERSION
    assert result["text"] == "Fresh grounded answer."
    assert calls == [requested]
    assert all(value["text"] == "Old unsupported model result." for value in cache.values())


def test_pipeline_stage_cache_does_not_reuse_pre_scope_contract_result(tmp_path):
    policy = {"fast": {"context_tokens": 4096}}
    pipeline = LocalAgentPipeline({"server": {"state_dir": str(tmp_path)}, "model_execution": policy}, None, None)
    stage = {"role": "worker", "model": "qwen2.5-coder:7b", "task": "Review source", "context": "evidence"}
    old_key = stable_hash({**stage, "execution": stable_hash(policy)})
    pipeline.cache.cache.set(old_key, {"success": True, "text": "Old unsupported model result."})
    calls = []

    def generate():
        calls.append(True)
        return {"success": True, "text": "Fresh grounded answer."}

    result = pipeline._stage({**stage, "execution": pipeline.execution_policy_fp}, generate)

    assert result["text"] == "Fresh grounded answer."
    assert calls == [True]
