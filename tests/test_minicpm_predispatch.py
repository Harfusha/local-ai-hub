"""MiniCPM unsupported requests must not start native model preparation."""
from __future__ import annotations

from types import SimpleNamespace
import pytest

from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PROFILE
from local_ai_hub.basalt_transport import build_chat_payload
from local_ai_hub.model_policy import ModelExecutionPolicy
from test_generation_execution_policy import MODEL, PROMPT, SYSTEM, _service
from test_proxy_execution_admission import proxy_service


def _configure_mini(service, runtime, *, context=32768):
    name = MINICPM_MODEL
    service.config["basalt"] = {"enabled": True, "python": "python.exe", "models": {name: {
        "native_profile": MINICPM_PROFILE, "pack": "mini.basalt", "alias": "mini",
        "executable": "mini.exe", "cuda_dll_dir": "cuda", "identity_proof": "proof.json",
        "context_tokens": context,
    }}}
    route = SimpleNamespace(logical_model=name, native=SimpleNamespace(
        native_profile=MINICPM_PROFILE, context=context, kv="fp16", vision=False))
    runtime.basalt = SimpleNamespace(
        supports=lambda target: target == name, inventory=lambda: {"complete": True, "models": []},
        route_for_model=lambda target: route if target == name else None,
        native_admission_valid=lambda target: target == name,
    )
    service.model_policy = ModelExecutionPolicy(service.config)


@pytest.mark.parametrize("endpoint,extra", [
    ("/api/generate", {"raw": True}),
    ("/api/generate", {"format": "json"}),
    ("/api/generate", {"response_format": {"type": "json_object"}}),
    ("/api/generate", {"tools": [{"type": "function"}]}),
    ("/api/generate", {"think": "high"}),
    ("/api/generate", {"reasoning_effort": "high"}),
    ("/api/generate", {"thinking_budget_tokens": 64}),
    ("/api/generate", {"images": {}}),
    ("/api/chat", {"messages": [{"role": "developer", "content": "text"}]}),
    ("/api/chat", {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "invalid"}}]}]}),
    ("/api/chat", {"messages": [{"role": "tool", "content": "result", "tool_call_id": "id"}]}),
    ("/api/chat", {"messages": [{"role": "user", "content": "text", "images": ["YQ=="]}]}),
])
def test_proxy_mini_rejects_before_digest_or_resource_preparation(tmp_path, endpoint, extra):
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    _configure_mini(service, runtime)
    def forbidden(*args, **kwargs):
        pytest.fail("unsupported experimental request reached identity or resource preparation")
    runtime._recheck_expected_model_digest = forbidden
    service._available_vram_mb = forbidden
    payload = {"model": MINICPM_MODEL, "prompt": "plain fixture",
               "options": {"num_predict": 128}, "expected_model_digest": "a" * 64, **extra}
    result = service.proxy_request(endpoint, payload, source="proxy:agent")
    assert result["error_code"] == "basalt_mini_request_unsupported"
    assert result["operation_not_started"] and result["request_not_sent"]
    assert result["outcome_unknown"] is False and result["retryable"] is False
    assert not runtime.calls and not scheduler.calls
    with pytest.raises(ValueError):
        build_chat_payload(endpoint, payload, "mini", context=32768, native_profile=MINICPM_PROFILE)


@pytest.mark.parametrize("extra", [{"format": {"type": "object"}}, {"raw": True}])
def test_selected_mini_generation_dialect_rejected_before_cache_or_scheduler(tmp_path, extra):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime)
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5,
                               route={"model_override": True, "complexity": "fast"}, **extra)
    assert result["error_code"] == "basalt_mini_request_unsupported"
    assert result["request_not_sent"] and result["outcome_unknown"] is False
    assert not runtime.calls and not scheduler.calls


@pytest.mark.parametrize("complexity,fmt", [("heavy", None), ("fast", {"type": "object"}), (None, None)])
def test_incompatible_configured_mini_fallback_is_not_attempted(tmp_path, complexity, fmt):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime)
    fallback = "fixture-q4"
    service.config["models"]["general"] = fallback
    service.config["resilience"].update(max_model_fallbacks=2, model_fallbacks={MODEL: [MINICPM_MODEL, fallback]})
    runtime.behavior = lambda **_: ({"error": "connection refused"} if len(runtime.calls) == 1 else runtime.completed())
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {
        "max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}})
    with execution_budget_scope(budget, independent=True):
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0,
                                   source="delegate:worker", priority=5, use_cache=False,
                                   route={"task_kind": "classify", "purpose": "log_level", "domain": "general",
                                          "complexity": complexity}, format=fmt)
    assert result["success"], result
    assert [call["payload"]["model"] for call in runtime.calls] == [MODEL, fallback]
    assert [call["model"] for call in scheduler.calls] == [MODEL, fallback]


def test_automatic_mini_fast_text_uses_measured_boolean_off_and_keeps_model_identity(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime)
    service.config["models"]["fast_code"] = MINICPM_MODEL
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5, use_cache=False,
                               route={"task_kind": "classify", "purpose": "log_level", "domain": "general",
                                      "complexity": "fast"})
    assert result["success"], result
    assert result["model"] == result["requested_model"] == MINICPM_MODEL
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["think"] is False


@pytest.mark.parametrize("complexity,context", [("heavy", 32768), (None, 32768), ("fast", 131072)])
def test_automatic_mini_unqualified_complex_or_128k_not_admitted(tmp_path, complexity, context):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime, context=context)
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5,
                               route={"task_kind": "classify", "complexity": complexity})
    assert result["error_code"] == "basalt_mini_request_unsupported"
    assert result["request_not_sent"] and not runtime.calls and not scheduler.calls


def _initial_fallback_service(tmp_path, *, configured=True):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime)
    fallback = "fixture-q4"
    if configured:
        service.config["models"]["general"] = fallback
    service.config["models"]["fast_code"] = MINICPM_MODEL
    service.config["resilience"].update(max_model_fallbacks=2, model_fallbacks={MINICPM_MODEL: [fallback]})
    return service, runtime, scheduler, fallback


def _no_cache_access(service):
    def forbidden(*args, **kwargs):
        pytest.fail("known predispatch Mini fallback must not use a model cache")
    from types import SimpleNamespace
    service.generation_cache = SimpleNamespace(get_or_compute=forbidden, get_or_compute_shared=forbidden)
    service.semantic_cache = SimpleNamespace(get=forbidden, set=forbidden)
    service.stale_generation_cache = SimpleNamespace(get=forbidden, set=forbidden)


def test_known_initial_mini_schema_refusal_uses_one_configured_fallback_with_no_cache(tmp_path):
    service, runtime, scheduler, fallback = _initial_fallback_service(tmp_path)
    _no_cache_access(service)
    schema = {"type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}
    runtime.behavior = lambda **_: {**runtime.completed(), "response": '{"value":"ok"}'}
    result = service._generate(
        MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
        route={"complexity": "fast"}, format=schema, validate_output_schema=True,
    )
    assert result["success"], result
    assert result["requested_model"] == MINICPM_MODEL and result["model"] == fallback
    assert result["predispatch_selected_model"] == fallback
    assert result["predispatch_fallback_reason"] == "basalt_mini_request_unsupported"
    assert result["fallback_used"] and result["cache_layer"] == "disabled"
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == fallback
    assert runtime.calls[0]["payload"]["format"] == schema
    assert runtime.calls[0]["payload"]["prompt"] == PROMPT
    usage = runtime.calls[0]["budget"].snapshot()["usage"]
    assert usage["model_calls"] == usage["physical_calls"] == 1
    assert usage["retries"] == usage["model_switches"] == 0


def test_known_initial_mini_context_refusal_keeps_full_ordinary_fallback_prompt(tmp_path):
    from local_ai_hub.budget import estimate_tokens
    service, runtime, scheduler, fallback = _initial_fallback_service(tmp_path)
    service.config["model_execution"]["fast"] = {
        "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 65536,
        "max_prompt_tokens": 63000,
    }
    service.model_policy = ModelExecutionPolicy(service.config)
    service.vram_balancer = SimpleNamespace(status=lambda **_: {"available": True, "vram_available_mb": 15000})
    service.config["token_saving"]["max_local_input_tokens"] = 60000
    prompt = "evidence " * 20000
    assert 32768 < estimate_tokens(prompt) < 60000
    _no_cache_access(service)
    result = service._generate(MINICPM_MODEL, prompt, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5, route={"complexity": "fast"})
    assert result["success"], result
    assert result["requested_model"] == MINICPM_MODEL and result["model"] == fallback
    assert result["predispatch_fallback_reason"] == "context_budget_exceeded"
    assert not result["prompt_budget"]["truncated"]
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["prompt"] == prompt


@pytest.mark.parametrize("configured,override,adaptive", [(False, False, False), (True, True, False), (True, False, True)])
def test_initial_mini_preflight_never_substitutes_unconfigured_explicit_or_unbounded_output(tmp_path, configured, override, adaptive):
    service, runtime, scheduler, _ = _initial_fallback_service(tmp_path, configured=configured)
    _no_cache_access(service)
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5,
                               route={"model_override": override, "complexity": "fast"},
                               format="json", adaptive_output=adaptive)
    assert result["error_code"] == "basalt_mini_request_unsupported" and result["request_not_sent"]
    assert not runtime.calls and not scheduler.calls


def test_initial_mini_fallback_unknown_result_never_dispatches_second_mapping(tmp_path):
    service, runtime, scheduler, fallback = _initial_fallback_service(tmp_path)
    service.config["models"]["heavy_code"] = "another-q4"
    service.config["resilience"]["model_fallbacks"][MINICPM_MODEL].append("another-q4")
    _no_cache_access(service)
    runtime.behavior = lambda **_: {"success": False, "error": "backend outcome unknown",
                                     "outcome_unknown": True, "terminal": True, "retryable": False}
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5,
                               route={"complexity": "fast"}, format="json")
    assert result["outcome_unknown"] is True and result["retryable"] is False
    assert result["requested_model"] == MINICPM_MODEL
    assert result["predispatch_selected_model"] == fallback
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == fallback


def test_initial_mini_cancelled_never_dispatches_fallback(tmp_path):
    import threading
    service, runtime, scheduler, _ = _initial_fallback_service(tmp_path)
    cancel = threading.Event()
    cancel.set()
    _no_cache_access(service)
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5,
                               route={"complexity": "fast"}, format="json", cancel_event=cancel)
    assert not result["success"]
    assert not runtime.calls and not scheduler.calls


def test_initial_mini_fallback_rejects_known_budget_exhaustion_before_scheduler(tmp_path):
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    service, runtime, scheduler, _ = _initial_fallback_service(tmp_path)
    _no_cache_access(service)
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {
        "max_input_tokens_per_call": 512, "max_input_tokens": 512, "max_model_calls": 1}})
    with execution_budget_scope(budget, independent=True):
        result = service._generate(MINICPM_MODEL, "evidence " * 350, SYSTEM, 64, 0.0,
                                   source="delegate:worker", priority=5,
                                   route={"complexity": "fast"}, format="json")
    assert result["error_code"] == "execution_budget_exceeded"
    assert result["budget_reason"] == "input_tokens_per_call"
    assert not runtime.calls and not scheduler.calls
    assert budget.snapshot()["usage"]["model_calls"] == 0


def test_initial_mini_fallback_no_complete_candidate_returns_original_context_error(tmp_path):
    service, runtime, scheduler, _ = _initial_fallback_service(tmp_path)
    _no_cache_access(service)
    result = service._generate(MINICPM_MODEL, "evidence " * 5000, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5,
                               route={"complexity": "fast"})
    assert result["error_code"] == "context_budget_exceeded" and result["request_not_sent"]
    assert not runtime.calls and not scheduler.calls


@pytest.mark.parametrize("context", [32768, 65536])
def test_automatic_mini_fast_qualified_context_keeps_one_dispatch(tmp_path, context):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime, context=context)
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:worker", priority=5, use_cache=False,
                               route={"complexity": "fast", "task_strategy": "fast"})
    assert result["success"] and result["requested_model"] == result["model"] == MINICPM_MODEL
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["think"] is False


@pytest.mark.parametrize("flag", ["fast_plain_text_model", "resident_optimization", "laya_model_route",
                                  "advisory_execution_role", "original_model"])
def test_automatic_mini_substitution_cannot_inherit_advisory_owner(tmp_path, flag):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime, context=131072)
    _no_cache_access(service)
    def forbidden(*args, **kwargs):
        pytest.fail("a known unqualified automatic route must not probe resources")
    service.vram_balancer = SimpleNamespace(status=forbidden)
    route = {"model": MINICPM_MODEL, "advisory_model": MINICPM_MODEL, "local_only": True,
             "task_type": "code", "complexity": "fast", "task_strategy": "fast", flag: "automatic"}
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:code", priority=5, route=route)
    assert result["error_code"] == "basalt_mini_request_unsupported" and result["request_not_sent"]
    assert not runtime.calls and not scheduler.calls


@pytest.mark.parametrize("context", [32768, 131072])
def test_operator_selected_mini_advisory_keeps_exact_destination(tmp_path, context):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime, context=context)
    service.config["models"]["reasoning"] = MINICPM_MODEL
    route = {"model": MINICPM_MODEL, "advisory_model": MINICPM_MODEL, "local_only": True,
             "task_type": "reasoning", "complexity": "heavy", "task_strategy": "smart"}
    # This proves the configured destination remains callable, not that the
    # fake backend actually ran a 128K context or qualified complex quality.
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0,
                               source="delegate:reasoning", priority=5, use_cache=False, route=route)
    assert result["success"], result
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == MINICPM_MODEL


def test_ordinary_advisory_owner_does_not_authorize_mini_fallback(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime)
    fallback = "fixture-q4"
    service.config["models"]["general"] = fallback
    service.config["resilience"].update(max_model_fallbacks=2, model_fallbacks={MODEL: [MINICPM_MODEL, fallback]})
    runtime.behavior = lambda **_: ({"error": "connection refused"} if len(runtime.calls) == 1 else runtime.completed())
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {
        "max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}})
    route = {"model": MODEL, "advisory_model": MODEL, "local_only": True, "task_type": "code",
             "complexity": "heavy", "task_strategy": "smart"}
    with execution_budget_scope(budget, independent=True):
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:code",
                                   priority=5, use_cache=False, route=route)
    assert result["success"], result
    assert [call["payload"]["model"] for call in runtime.calls] == [MODEL, fallback]
    assert [call["model"] for call in scheduler.calls] == [MODEL, fallback]


@pytest.mark.parametrize("source,strategy", [("delegate:worker", "smart"), ("preprocess:file-card", "fast")])
def test_automatic_mini_cannot_use_mismatched_strategy_or_background(tmp_path, source, strategy):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime)
    _no_cache_access(service)
    def forbidden(*args, **kwargs):
        pytest.fail("a known unqualified automatic route must not probe resources")
    service.vram_balancer = SimpleNamespace(status=forbidden)
    result = service._generate(MINICPM_MODEL, PROMPT, SYSTEM, 64, 0.0, source=source, priority=5,
                               route={"complexity": "fast", "task_strategy": strategy})
    assert result["error_code"] == "basalt_mini_request_unsupported" and result["request_not_sent"]
    assert not runtime.calls and not scheduler.calls
