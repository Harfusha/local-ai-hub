from __future__ import annotations

import pytest

from test_generation_execution_policy import MODEL, PROMPT, SYSTEM, _service
from local_ai_hub.execution_admission import admit_transport


@pytest.mark.parametrize("implicit_model", [False, True])
def test_installed_proxy_enters_local_transport_scope(tmp_path, implicit_model):
    service, runtime, _, request = proxy_service(tmp_path)
    service.config["_execution_manifest"] = {}
    service.config["models"]["general"] = MODEL
    if implicit_model:
        request.pop("model")
    original = runtime.request

    def checked(endpoint, payload, **kwargs):
        assert payload["model"] == MODEL
        assert admit_transport(service, endpoint, payload, provider="ollama") is None
        return original(endpoint, payload, **kwargs)

    runtime.request = checked
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert result.get("response") == "ERROR", result
    assert "execution_budget" not in result
    assert len(runtime.calls) == 1


def test_proxy_budget_exhaustion_stops_before_provider(tmp_path):
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope

    service, runtime, _, request = proxy_service(tmp_path)
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {"max_input_tokens": 1}})
    with execution_budget_scope(budget):
        result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert result["error_code"] == "execution_budget_exceeded"
    assert not runtime.calls


def test_proxy_model_load_does_not_spend_generation_budget_or_use_cache(tmp_path, monkeypatch):
    from local_ai_hub.execution_admission import _pure_model_load
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope

    service, runtime, _, _ = proxy_service(tmp_path)
    budget = ExecutionBudget.from_request(service.config, {})

    def unexpected_reservation(*args, **kwargs):
        raise AssertionError("a model load must not reserve generation tokens")

    monkeypatch.setattr(ExecutionBudget, "reserve", unexpected_reservation)
    monkeypatch.setattr("local_ai_hub.service_commands.inference_attempt_callback", unexpected_reservation)
    request = {"model": MODEL, "prompt": "", "options": {"num_predict": 0}}
    with execution_budget_scope(budget):
        service.proxy_request("/api/generate", request, source="proxy:agent")
        service.proxy_request("/api/generate", request, source="proxy:agent")
    assert len(runtime.calls) == 2
    assert all(_pure_model_load("/api/generate", call["payload"]) for call in runtime.calls)


def test_proxy_allows_only_non_generating_unload_of_retired_model(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    releases = []
    scheduler.unload_idle_model = lambda model, **kwargs: releases.append(model) or {"done": True}
    request = {"model": "qwen2.5-coder:3b", "prompt": "", "keep_alive": 0}
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert result.get("error_code") != "model_retired_on_host"
    assert releases == ["qwen2.5-coder:3b"] and not runtime.calls
    result = service.proxy_request("/api/generate", {**request, "prompt": "generate"}, source="proxy:agent")
    assert result["error_code"] == "model_retired_on_host"
    assert len(releases) == 1 and not runtime.calls


def test_proxy_rechecks_retirement_after_advisory_routing(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    service, runtime, scheduler, request = proxy_service(tmp_path)
    service.router = SimpleNamespace(classify=lambda *args: {})
    service._resolve_local_task_project = lambda root: (None, None, None, None)

    def select_retired(args, route, *rest, **kwargs):
        route["model"] = "qwen2.5-coder:3b"
        return route

    service._request_laya_model_route = select_retired
    result = service.proxy_request("/api/generate", request, source="proxy:agent",
                                   repository_root=str(tmp_path), model_route_requested=True)
    assert result["error_code"] == "model_retired_on_host"
    assert not runtime.calls and not scheduler.calls


@pytest.mark.parametrize("available", [False, True])
def test_proxy_managed_cpu_admission_uses_prepared_payload(tmp_path, monkeypatch, available):
    service, runtime, scheduler, request = proxy_service(tmp_path)
    runtime.cpu_route_device_for_model = lambda _model: "none"
    prepared = []

    def prepare(_runtime, model, payload, **kwargs):
        assert model == MODEL and payload["options"]["num_gpu"] == 0
        assert kwargs["deadline"] is not None
        if not available:
            return None
        payload["options"]["native_backend_settings_hash"] = "settings"
        resource = {"route_kind": "managed_native_cpu", "payload": payload}
        prepared.append(resource)
        return resource

    monkeypatch.setattr("local_ai_hub.backend_execution_identity.managed_cpu_execution_resource", prepare)
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    if available:
        assert scheduler.calls[0]["execution_resource"] is prepared[0]
        assert runtime.calls[0]["payload"]["options"]["native_backend_settings_hash"] == "settings"
    else:
        assert result["error_code"] == "cpu_resource_metadata_unavailable"
        assert result["operation_not_started"] and result["retryable"]
        assert not scheduler.calls and not runtime.calls


@pytest.mark.parametrize("phase", ["identity", "sample"])
def test_proxy_cancel_during_cpu_preparation_does_not_submit(tmp_path, monkeypatch, phase):
    import threading

    service, runtime, scheduler, request = proxy_service(tmp_path)
    cancel = threading.Event()
    runtime.cpu_route_device_for_model = lambda _model: "none"
    def prepare(_runtime, _model, payload, **_kwargs):
        if phase == "identity":
            cancel.set()
            return None
        return {"payload": payload}

    monkeypatch.setattr("local_ai_hub.backend_execution_identity.managed_cpu_execution_resource", prepare)
    scheduler.prime_cpu_resource_status = lambda **_kwargs: cancel.set()
    result = service.proxy_request("/api/generate", request, source="proxy:agent", cancel_event=cancel)
    assert result["error_code"] == "cancelled" and result["operation_not_started"]
    assert not scheduler.calls and not runtime.calls


def proxy_service(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    service.semantic_cache.enabled = True
    runtime.request = lambda endpoint, payload, *, timeout: runtime.request_interruptible(
        endpoint, payload, should_stop=lambda: False, timeout=timeout, deadline=None,
    )
    request = {"model": MODEL, "prompt": PROMPT, "system": SYSTEM, "think": False,
               "options": {"num_predict": 64, "temperature": 0.0, "num_gpu": 0, "num_thread": 1}}
    payload, _ = service.model_policy.apply_payload(MODEL, request, role="proxy", input_tokens=30,
                                                   output_tokens=64, preserve_explicit_think=True)
    return service, runtime, scheduler, request


def test_opencode_proxy_reuses_observed_context_when_free_vram_is_zero(tmp_path):
    from local_ai_hub.model_policy import ModelExecutionPolicy

    service, runtime, scheduler, _ = proxy_service(tmp_path)
    name = "fixture-gpu"
    service.config["models"]["opencode"] = name
    service.config["model_execution"]["opencode"] = {
        "context_tokens": 32768, "large_context_tokens": 32768, "max_context_tokens": 32768,
    }
    service.model_policy = ModelExecutionPolicy(service.config)
    service._available_vram_mb = lambda: 0
    runtime.loaded_model_details = lambda **_: [{"name": name, "placement_observed": True,
        "size_bytes": 100, "vram_bytes": 80, "cpu_bytes": 20, "context_length": 32768}]
    result = service.proxy_request("/api/chat", {"model": name,
        "messages": [{"role": "user", "content": "Synthetic request"}],
        "options": {"num_ctx": 32768, "num_predict": 128}}, source="proxy:opencode")
    assert result.get("response") == "ERROR", result
    assert runtime.calls[0]["payload"]["options"]["num_ctx"] == 32768
    assert scheduler.calls[0]["request_context_tokens"] == 32768


@pytest.mark.parametrize("requested", [32768, 0, True, "32768"])
def test_proxy_rejects_unhonored_explicit_context_before_dispatch(tmp_path, requested):
    service, runtime, scheduler, request = proxy_service(tmp_path)
    service._available_vram_mb = lambda: 1024
    request["options"]["num_ctx"] = requested
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert result["error_code"] == "context_budget_exceeded" and result["request_not_sent"]
    assert result["context_adjustment"]["reason"] in {"invalid_context", "configured_context_limit", "active_context_policy"}
    assert not runtime.calls and not scheduler.calls


def test_proxy_rechecks_expected_digest_before_semantic_cache_hit(tmp_path):
    service, runtime, scheduler, request = proxy_service(tmp_path)
    request = {**request, "expected_model_digest": "a" * 64}
    current = {"digest": "a" * 64}
    checks = []

    def recheck(endpoint, payload):
        checks.append((endpoint, payload["model"], current["digest"]))
        if current["digest"] != payload["expected_model_digest"]:
            return None, {
                "success": False, "error_code": "model_identity_changed", "status_code": 409,
                "request_not_sent": True, "operation_not_started": True,
                "terminal": True, "retryable": False,
            }
        return payload, None

    runtime._recheck_expected_model_digest = recheck
    first = service.proxy_request("/api/generate", request, source="proxy:agent")
    current["digest"] = "b" * 64
    second = service.proxy_request("/api/generate", request, source="proxy:agent")

    assert first.get("response") == "ERROR"
    assert second["error_code"] == "model_identity_changed"
    assert second["request_not_sent"] is True
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert len(checks) == 2


@pytest.mark.parametrize("constraint", ["digest", "format"])
def test_proxy_exact_contract_never_uses_approximate_cache(tmp_path, constraint):
    service, runtime, _scheduler, request = proxy_service(tmp_path)
    runtime._recheck_expected_model_digest = lambda _endpoint, payload: (payload, None)
    def unexpected_lookup(*_args, **_kwargs):
        pytest.fail("structured or identity-bound request used semantic cache")
    service.semantic_cache.get = unexpected_lookup
    if constraint == "digest":
        request["expected_model_digest"] = "a" * 64
    else:
        request["format"] = {"type": "object", "properties": {"answer": {"type": "integer"}}}
    first = service.proxy_request("/api/generate", request, source="proxy:agent")
    second = service.proxy_request("/api/generate", {**request, "prompt": "Classify this different bounded log."},
                                   source="proxy:agent")
    assert first.get("response") == second.get("response") == "ERROR"
    assert len(runtime.calls) == 2


def test_proxy_uses_configured_route_without_quality_receipt_or_shared_state(tmp_path):
    service, runtime, scheduler, request = proxy_service(tmp_path)
    first = service.proxy_request("/api/generate", request, source="proxy:agent")
    second = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert first.get("response") == second.get("response") == "ERROR", (first, second)
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert first["_local_ai_cache"]["hit"] is False
    assert second["_local_ai_cache"]["hit"] is True
    still_works = service.proxy_request("/api/generate", {**request, "prompt": "Different local request"},
                                        source="proxy:agent")
    assert still_works["response"] == "ERROR"
    assert len(runtime.calls) == 2


def test_proxy_tool_loop_uses_configured_route_without_qualification(tmp_path):
    service, runtime, _, request = proxy_service(tmp_path)
    result = service.proxy_request("/api/chat", {**request, "tools": [{"type": "function", "function": {"name": "read"}}]},
                                   source="proxy:agent")
    assert result.get("response") == "ERROR"
    assert len(runtime.calls) == 1


def test_proxy_preserves_unknown_outcome_and_its_recovery_handle(tmp_path):
    service, runtime, _, request = proxy_service(tmp_path)
    runtime.behavior = lambda **_kwargs: {"success": True, "in_progress": True, "outcome_unknown": True,
                                         "retryable": True, "job_id": "running-1", "error": "response pending"}
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert not result["success"] and not result["terminal"] and not result["retryable"]
    assert result["job_id"] == "running-1" and result["outcome_unknown"]
    assert len(runtime.calls) == 1


@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/generate"])
def test_native_proxy_explicit_budget_reaches_scheduler(tmp_path, endpoint):
    from local_ai_hub.request_budget import current_execution_budget
    service, runtime, scheduler, request = proxy_service(tmp_path)
    service.config["_execution_manifest"] = {}
    service.config["hardware"] = {"profile": "high"}
    service.config["server"]["request_timeout_seconds"] = 300
    for tier in service.config["model_execution"].values():
        tier.update(context_tokens=8192, max_context_tokens=8192)
    request["options"].update(num_predict=3072, num_ctx=8192)
    request["execution_budget"] = {"max_output_tokens": 3072, "timeout_seconds": 180,
                                    "max_model_calls": 1, "max_retries": 0}
    seen = []
    original_submit = scheduler.submit
    def submit(*args, **kwargs):
        seen.append(current_execution_budget().snapshot()["limits"])
        return original_submit(*args, **kwargs)
    scheduler.submit = submit
    result = service.proxy_request(endpoint, request, source="proxy:agent")
    assert seen and seen[0]["max_output_tokens"] == 3072
    assert seen[0]["timeout_seconds"] == 180
    assert seen[0]["max_model_calls"] == 1
    assert result["execution_budget"]["usage"]["physical_calls"] == 1, result
    assert "execution_budget" not in runtime.calls[0]["payload"]


def test_native_proxy_rejects_operator_ceiling_before_scheduler(tmp_path):
    service, runtime, scheduler, request = proxy_service(tmp_path)
    service.config["_execution_manifest"] = {}
    request["execution_budget"] = {"timeout_seconds": 301}
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert result["error_code"] == "invalid_execution_budget"
    assert not scheduler.calls and not runtime.calls


def test_native_proxy_default_uses_context_and_operator_ceiling(tmp_path):
    service, runtime, scheduler, request = proxy_service(tmp_path)
    service.config["_execution_manifest"] = {}
    service.config["hardware"] = {"profile": "high"}
    service.config["server"]["request_timeout_seconds"] = 300
    service.config["execution_budget"] = {"limits": {"max_output_tokens": 3000}}
    request["options"].pop("num_predict")
    from local_ai_hub.request_budget import current_execution_budget
    seen = []
    original_submit = scheduler.submit
    def submit(*args, **kwargs):
        seen.append(current_execution_budget().snapshot()["limits"])
        return original_submit(*args, **kwargs)
    scheduler.submit = submit
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert result.get("response") == "ERROR", result
    assert seen[0]["max_output_tokens"] == 3000
    assert seen[0]["timeout_seconds"] == 300
    assert runtime.calls[0]["payload"]["options"]["num_predict"] == 3000


@pytest.mark.parametrize("resident,expected_context", [(True,32768),(False,8192)])
@pytest.mark.parametrize("think,effort,expected_effort", [(True,"xhigh","xhigh"),(False,"xhigh","none"),(True,"none","none")])
def test_native_basalt_proxy_preserves_loaded_context_and_explicit_effort(tmp_path, resident, expected_context, think, effort, expected_effort):
    from types import SimpleNamespace
    from local_ai_hub.basalt_transport import build_chat_payload
    from local_ai_hub.model_policy import ModelExecutionPolicy
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    name = "basalt:qwen4-35b-a3b"
    service.config["models"]["general"] = name
    service.config["basalt"] = {"enabled": True, "models": {name: {
        "pack": "fixture.basalt", "alias": "Qwen4-35B-A3B", "executable": "basalt.exe",
        "python": "python.exe", "context_tokens": 32768}}}
    service.config["model_execution"]["generic"] = {"context_tokens":32768,"max_context_tokens":32768,"reasoning_effort":"high"}
    service.model_policy = ModelExecutionPolicy(service.config)
    service._available_vram_mb = lambda: 2500
    runtime.basalt = SimpleNamespace(supports=lambda target: target == name, inventory=lambda: {
        "complete": resident, "models":[{"name":name,"model":name,"backend":"basalt-cuda",
                                          "status":"loaded","context_length":32768,"placement_observed":False,
                                          "identity_verified":True,"digest":"a"*64}]})
    request = {"model":name,"messages":[{"role":"user","content":"Compare the local options."}],
               "options":{"num_ctx":32768,"num_predict":512},"think":think,"reasoning_effort":effort}
    result = service.proxy_request("/api/chat",request,source="proxy:agent")
    if not resident:
        assert result["error_code"] == "context_budget_exceeded" and result["request_not_sent"]
        assert not runtime.calls and not scheduler.calls
        return
    assert result.get("response") == "ERROR", result
    execution = result["_local_ai_execution"]
    assert execution["num_ctx"] == expected_context and execution["max_ctx"] == 32768
    assert execution["think"] == (expected_effort != "none") and execution["reasoning_effort"] == expected_effort
    assert len(runtime.calls) == len(scheduler.calls) == 1
    sent = runtime.calls[0]["payload"]
    assert sent["options"]["num_ctx"] == expected_context
    native = build_chat_payload("/api/chat",sent,"Qwen4-35B-A3B",context=32768,effort=sent["reasoning_effort"])
    assert native["reasoning_effort"] == expected_effort


@pytest.mark.parametrize("context", [131072, 262144])
@pytest.mark.parametrize("source,tier", [("proxy:agent", "generic"), ("proxy:opencode", "opencode")])
def test_proxy_scheduler_admits_effective_long_resident_context(tmp_path, context, source, tier):
    from types import SimpleNamespace
    from local_ai_hub.model_policy import ModelExecutionPolicy
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    name = "basalt:qwen4-35b-a3b"
    service.config["models"]["general"] = name
    service.config["basalt"] = {"enabled": True, "models": {name: {
        "pack": "fixture.basalt", "alias": "Qwen4", "executable": "basalt.exe",
        "python": "python.exe", "context_tokens": context}}}
    service.config["model_execution"][tier] = {"context_tokens":32768,
        "large_context_tokens":65536,"max_context_tokens":context}
    service.model_policy = ModelExecutionPolicy(service.config)
    service._available_vram_mb = lambda: 2500
    runtime.basalt = SimpleNamespace(supports=lambda target: target == name, inventory=lambda: {
        "complete": True, "models":[{"name":name,"model":name,"backend":"basalt-cuda",
                                      "status":"loaded","context_length":context,
                                      "identity_verified":True,"digest":"a"*64}]})
    request = {"model":name,"messages":[{"role":"user","content":"Synthetic context test."}],
               "options":{"num_ctx":context,"num_predict":128}}
    result = service.proxy_request("/api/chat", request, source=source)
    assert result.get("response") == "ERROR", result
    assert result["_local_ai_execution"]["num_ctx"] == context
    assert runtime.calls[0]["payload"]["options"]["num_ctx"] == context
    assert scheduler.calls[0]["request_context_tokens"] == context
    assert scheduler.calls[0]["cpu_context_tokens"] == context
    assert scheduler.calls[0]["task_strategy"] == tier


def test_resident_general_chat_warm_to_evicted_never_uses_ordinary_scheduler(tmp_path, monkeypatch):
    from unittest.mock import Mock
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    alias = "basalt:fixture"
    service.config["models"]["general"] = alias
    service.config["features"] = {"tasks": True, "local_models": True}
    service.config["_hardware"] = {"basalt": {"compatible": True, "candidate": {"pack": "fixture"}}}
    service.config["basalt"] = {"enabled": True, "models": {alias: {"pack": "fixture.basalt"}}}
    runtime._recheck_expected_model_digest = lambda endpoint, payload: (payload, None)
    # GET projection was warm; actual scheduler residency is now unavailable.
    monkeypatch.setattr("local_ai_hub.service_commands.observed_basalt_context", lambda *_: 32768)
    ordinary = Mock(side_effect=AssertionError("resident-only request must never enter ordinary cold-capable queue"))
    scheduler.submit = ordinary
    resident = Mock(return_value={"success": False, "error_code": "resident_basalt_unavailable",
                                  "operation_not_started": True, "request_not_sent": True,
                                  "terminal": True, "retryable": False})
    scheduler.submit_resident_basalt = resident
    payload = {"model": alias, "messages": [{"role": "user", "content": PROMPT}],
               "think": False, "stream": False, "format": {"type": "object"},
               "options": {"num_predict": 64, "temperature": 0.1},
               "expected_model_digest": "a" * 64,
               "resident_only": {"role": "general", "context_tokens": 32768},
               "execution_budget": {"timeout_seconds": 4, "max_model_calls": 1,
                                    "max_retries": 0, "max_model_switches": 0, "max_auxiliary_calls": 0}}
    result = service.proxy_request("/api/chat", payload, source="proxy:/api/chat")
    assert result["operation_not_started"] and result["request_not_sent"]
    assert result["error_code"] == "resident_basalt_unavailable"
    ordinary.assert_not_called()
    resident.assert_called_once()
    assert not runtime.calls



def test_resident_general_admission_owns_first_native_probe(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from types import SimpleNamespace
    from local_ai_hub.resident_model_projection import resident_general_route
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    alias = "basalt:fixture"
    service.config["models"]["general"] = alias
    service.config["features"] = {"tasks": True, "local_models": True}
    service.config["_hardware"] = {"basalt": {"compatible": True, "candidate": {"pack": "fixture"}}}
    service.config["basalt"] = {"enabled": True, "models": {alias: {"pack": "fixture.basalt", "alias": "fixture-native",
                                                                  "executable": "fixture.exe", "python": "fixture-python.exe"}}}
    runtime._recheck_expected_model_digest = Mock(side_effect=lambda endpoint, payload: (payload, None))
    row = {"name": alias, "model": alias, "backend": "basalt-cuda", "status": "loaded", "context_length": 262144,
           "identity_verified": True, "digest": "a"*64}
    router = SimpleNamespace(supports=lambda target: target == alias, model_digest=lambda target: "a"*64,
        execution_identity=lambda target: {"model": target, "model_digest": "a"*64,
                                          "provider": "basalt-cuda", "identity_verified": True},
        inventory=Mock(return_value={"complete": True, "models": [row]}))
    router.resident_role_inventory = router.inventory
    runtime.basalt = router
    scheduler.submit = Mock(side_effect=AssertionError("ordinary queue forbidden"))
    # The GET is a real projection but not an authorization; only scheduler
    # admission and the final provider check may probe for actual dispatch.
    def admit(model, *, execute, context_tokens, **kwargs):
        assert context_tokens == 262144
        assert router.inventory.call_count == 1, "redundant native probe before warm admission"
        router.inventory()
        return execute()
    scheduler.submit_resident_basalt = Mock(side_effect=admit)
    assert resident_general_route(service)["role_projection"]["eligible"]
    request = {"model": alias, "messages": [{"role": "user", "content": PROMPT}],
        "think": False, "stream": False, "format": {"type": "object"},
        "options": {"num_predict": 64, "temperature": .1}, "expected_model_digest": "a"*64,
        "resident_only": {"role": "general", "context_tokens": 262144}, "execution_budget": {
            "timeout_seconds": 1.5, "max_model_calls": 1, "max_retries": 0,
            "max_model_switches": 0, "max_auxiliary_calls": 0}}
    result = service.proxy_request("/api/chat", request, source="proxy:/api/chat")
    assert result.get("_lah_resident_only") is True
    assert len(runtime.calls) == 1
    assert router.inventory.call_count == 3
    scheduler.submit.assert_not_called()

@pytest.mark.parametrize("context_changed", [False, True])
@pytest.mark.parametrize("tiered", [False, True])
def test_resident_general_chat_rechecks_context_before_provider(tmp_path, monkeypatch, context_changed, tiered):
    from unittest.mock import Mock
    from types import SimpleNamespace
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    alias = "basalt:fixture"
    service.config["models"]["general"] = alias
    service.config["features"] = {"tasks": True, "local_models": True}
    service.config["_hardware"] = {"basalt": {"compatible": True, "candidate": {"pack": "fixture"}}}
    service.config["basalt"] = {"enabled": True, "models": {alias: {"pack": "fixture.basalt"}}}
    runtime._recheck_expected_model_digest = Mock(side_effect=lambda endpoint, payload: (payload, None))
    if tiered:
        service.runtime = SimpleNamespace(
            fast=runtime, _recheck_expected_model_digest=runtime._recheck_expected_model_digest,
            request=Mock(side_effect=AssertionError("tiered raw handoff forbidden")),
        )
    monkeypatch.setattr("local_ai_hub.service_commands.observe_basalt_context", lambda *_:
                        (65536 if context_changed else 32768, "native_resident_verified"))
    scheduler.submit = Mock(side_effect=AssertionError("ordinary queue forbidden"))
    scheduler.submit_resident_basalt = Mock(side_effect=lambda model, *, execute, **kwargs: execute())
    payload = {"model": alias, "messages": [{"role": "user", "content": PROMPT}],
               "think": False, "stream": False, "format": {"type": "object"},
               "options": {"num_predict": 64, "temperature": 0.1},
               "expected_model_digest": "a" * 64,
               "resident_only": {"role": "general", "context_tokens": 32768},
               "execution_budget": {"timeout_seconds": 4, "max_model_calls": 1,
                                    "max_retries": 0, "max_model_switches": 0, "max_auxiliary_calls": 0}}
    result = service.proxy_request("/api/chat", payload, source="proxy:/api/chat")
    scheduler.submit.assert_not_called()
    if tiered:
        service.runtime.request.assert_not_called()
    if context_changed:
        assert result["error_code"] == "resident_basalt_unavailable"
        assert result["resident_dispatch_reason"] == "native_context_changed"
        assert not runtime.calls
    else:
        assert len(runtime.calls) == 1
        assert "resident_only" not in runtime.calls[0]["payload"]
        assert runtime.calls[0]["payload"]["expected_model_digest"] == "a"*64
        assert runtime._recheck_expected_model_digest.call_count == 2
        assert result["_local_ai_cache"]["hit"] is False
        assert result["_lah_resident_only"] is True

@pytest.mark.parametrize('context',[131072,262144])
@pytest.mark.parametrize('available',[None,2500])
def test_proxy_explicit_measured_fixed_context_cold_admission_is_exact(tmp_path,context,available):
    from types import SimpleNamespace
    from local_ai_hub.model_policy import ModelExecutionPolicy
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    name = 'basalt:fixture-long'
    service.config['models']['general'] = name
    service.config['basalt'] = {'enabled':True,'models':{name:{'pack':'fixture.basalt','alias':'fixture',
        'executable':'basalt.exe','python':'python.exe','context_tokens':context,'prefill_chunk_tokens':4096}}}
    service.config['model_execution']['generic'] = {'context_tokens':32768,'large_context_tokens':65536,'max_context_tokens':context}
    service.model_policy = ModelExecutionPolicy(service.config)
    service._available_vram_mb = lambda: available
    runtime.basalt = SimpleNamespace(supports=lambda target: target==name,inventory=lambda:{'complete':True,'models':[]},
                                      explicit_long_context_limit=lambda target:context if target==name else None)
    def request(num_ctx):
        return {'model':name,'messages':[{'role':'user','content':'Synthetic context test.'}],
                'options':{'num_ctx':num_ctx,'num_predict':128}}
    result=service.proxy_request('/api/chat',request(context),source='proxy:agent')
    assert result.get('response') == 'ERROR',result
    assert result['_local_ai_execution']['num_ctx']==context
    assert runtime.calls[0]['payload']['options']['num_ctx']==context
    assert scheduler.calls[0]['request_context_tokens']==context
    # An explicit oversized request is not silently shortened for this measured route.
    oversized=service.proxy_request('/api/chat',request(context+1),source='proxy:agent')
    assert oversized['error_code']=='context_budget_exceeded' and oversized['request_not_sent']
    assert len(scheduler.calls)==len(runtime.calls)==1
    # The operator's independent role ceiling is still authoritative.
    service.config['model_execution']['generic']['max_context_tokens']=65536
    limited=service.proxy_request('/api/chat',request(context),source='proxy:agent')
    assert limited['error_code']=='context_budget_exceeded' and limited['request_not_sent']
    assert len(scheduler.calls)==len(runtime.calls)==1
    # Without the provider's exact measured route, preserve the normal context policy.
    service.config['model_execution']['generic']['max_context_tokens']=context
    runtime.basalt.explicit_long_context_limit=lambda target:None
    unverified=service.proxy_request('/api/chat',request(context),source='proxy:agent')
    assert unverified['error_code'] == 'context_budget_exceeded' and unverified['request_not_sent']
    assert unverified['_local_ai_execution']['num_ctx'] == (16384 if available is None else 8192)
    assert len(scheduler.calls) == len(runtime.calls) == 1


def _long_proxy_fixture(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.model_policy import ModelExecutionPolicy
    service, runtime, scheduler, _ = proxy_service(tmp_path)
    name = 'basalt:qwen4-35b-a3b-stq3'
    service.config['_execution_manifest'] = {}
    service.config['_explicit_execution_budget_limits'] = []
    service.config['execution_budget'] = {'limits': {'max_input_tokens_per_call':65536,
        'max_input_tokens':262144,'max_output_tokens':32768}}
    service.config['models']['general'] = name
    service.config['models']['opencode'] = name
    service.config['basalt'] = {'enabled':True,'models':{name:{'pack':'fixture.basalt','alias':'fixture',
        'executable':'basalt.exe','python':'python.exe','context_tokens':262144,'prefill_chunk_tokens':4096}}}
    for tier in ('generic','opencode'):
        service.config['model_execution'][tier] = {'context_tokens':65536,'large_context_tokens':131072,
            'max_context_tokens':262144,'max_prompt_tokens':258048,'context_reserve_tokens':4096}
    service.model_policy = ModelExecutionPolicy(service.config)
    service._available_vram_mb = lambda: None
    runtime.basalt = SimpleNamespace(supports=lambda target: target==name,inventory=lambda:{'complete':True,'models':[]},
        ready_for_model=lambda target:target==name, explicit_long_context_limit=lambda target:262144 if target==name else None)
    original_request = runtime.request
    def checked(endpoint,payload,**kwargs):
        assert admit_transport(runtime,endpoint,payload,provider='basalt-cuda',device_kind='gpu') is None
        return original_request(endpoint,payload,**kwargs)
    runtime.request=checked
    return service,runtime,scheduler,name


@pytest.mark.parametrize('source,explicit_ctx', [('proxy:agent',262144),('proxy:opencode',None)])
def test_proven_long_proxy_ledger_and_native_fit_preserve_complete_synthetic_input(tmp_path,source,explicit_ctx):
    import hashlib
    from local_ai_hub.execution_admission import model_input_tokens
    service,runtime,scheduler,name = _long_proxy_fixture(tmp_path)
    rows=[]
    for i in range(5400):
        h=hashlib.sha256(f'synthetic archive/{i}'.encode()).hexdigest()
        rows.append(f'Catalog record {i:04d} | zone {i%37:02d} | batch {i%53:02d} | serial {h[:10]} | status {("verified","pending","archived","reviewed")[i%4]} | note routine register inspection.\n')
    content='Synthetic archive. Return selected facts.\n'+''.join(rows)
    opts = {'num_ctx':explicit_ctx,'num_predict':-1} if explicit_ctx is not None else {}
    request={'model':name,'messages':[{'role':'user','content':content}],'options':opts,
        'execution_budget':{'max_model_calls':1,'max_retries':0}}
    estimate=model_input_tokens(request)
    assert 180000 < estimate < 210000
    # Synthetic replay only: native count from the prior measured fixture is represented as an observed provider usage field.
    runtime.behavior=lambda **kwargs: {'response':'ERROR','done':True,'done_reason':'stop',
        'prompt_eval_count':208415,'eval_count':50,'_lah_provider':'basalt-cuda'}
    result=service.proxy_request('/api/chat',request,source=source)
    assert result.get('response')=='ERROR',result
    sent=runtime.calls[0]['payload']
    assert sent['messages'][-1]['content']==content
    assert sent['options']['num_ctx']==sent['options']['num_predict']==262144
    assert scheduler.calls[0]['request_context_tokens']==262144
    assert result['execution_budget']['limits']['max_input_tokens_per_call']==262144
    assert result['execution_budget']['limits']['max_output_tokens']==262144
    assert result['execution_budget']['usage']['input_tokens']==208415
    assert result['execution_budget']['usage']['output_tokens']==50


def test_measured_long_proxy_keeps_explicit_lower_context_output_and_operator_budget(tmp_path):
    service,runtime,scheduler,name=_long_proxy_fixture(tmp_path)
    result=service.proxy_request('/api/chat',{'model':name,'messages':[{'role':'user','content':'Small synthetic input.'}],
        'options':{'num_ctx':8192,'num_predict':128},'execution_budget':{'max_output_tokens':128}},source='proxy:agent')
    assert result.get('response')=='ERROR',result
    assert runtime.calls[0]['payload']['options']['num_ctx']==8192
    assert runtime.calls[0]['payload']['options']['num_predict']==128
    assert result['execution_budget']['limits']['max_output_tokens']==128
    service.config['_explicit_execution_budget_limits']=['max_input_tokens_per_call']
    result=service.proxy_request('/api/chat',{'model':name,'messages':[{'role':'user','content':' ' + 'token ' * 90000}],
        'options':{'num_ctx':262144},'execution_budget':{'max_model_calls':1}},source='proxy:agent')
    assert result['error_code']=='execution_budget_exceeded',result
    assert len(runtime.calls)==1


def test_mini_explicit_plain_long_proxy_does_not_get_native_output_fit(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PROFILE
    from local_ai_hub.model_policy import ModelExecutionPolicy
    service,runtime,scheduler,_=proxy_service(tmp_path)
    name=MINICPM_MODEL; context=131072
    service.config['models']['fast_code']=name
    service.config['_explicit_model_execution_limits']={'generic': []}
    service.config['_explicit_execution_budget_limits']=[]
    service.config['execution_budget']={'limits':{'max_input_tokens_per_call':65536,'max_input_tokens':262144,'max_output_tokens':32768}}
    service.config['basalt']={'enabled':True,'python':'python.exe','models':{name:{'native_profile':MINICPM_PROFILE,
        'pack':'mini.basalt','alias':'mini','executable':'mini.exe','cuda_dll_dir':'cuda','identity_proof':'proof.json','context_tokens':context}}}
    service.config['model_execution']['generic']={'context_tokens':16384,'large_context_tokens':16384,'max_context_tokens':16384,'max_prompt_tokens':12000}
    service.model_policy=ModelExecutionPolicy(service.config)
    route=SimpleNamespace(logical_model=name,native=SimpleNamespace(native_profile=MINICPM_PROFILE,context=context,kv='fp16',vision=False))
    runtime.basalt=SimpleNamespace(supports=lambda target:target==name,inventory=lambda:{'complete':True,'models':[]},
        route_for_model=lambda target:route if target==name else None,native_admission_valid=lambda target:target==name)
    content='Synthetic marker and complete fixture. '+('ordinary record text with decimal 1234; '*9000)
    request={'model':name,'messages':[{'role':'user','content':content}],'options':{'num_ctx':context,'num_predict':128},
             'execution_budget':{'max_model_calls':1,'max_retries':0}}
    result=service.proxy_request('/api/chat',request,source='proxy:agent')
    assert result.get('response')=='ERROR',result
    sent=runtime.calls[0]['payload']
    assert sent['messages'][-1]['content']==content and sent['options']['num_ctx']==context and sent['options']['num_predict']==128
    assert scheduler.calls[0]['request_context_tokens']==context
    assert result['execution_budget']['limits']['max_input_tokens_per_call']==context
    assert result['execution_budget']['limits']['max_output_tokens']==128
    oversized=service.proxy_request('/api/chat',{**request,'options':{'num_ctx':262144,'num_predict':128}},source='proxy:agent')
    assert oversized['error_code']=='context_budget_exceeded' and oversized['request_not_sent']
    assert len(runtime.calls)==len(scheduler.calls)==1
    too_many=service.proxy_request('/api/chat',{**request,'messages':[{'role':'user','content':content*2}]},source='proxy:agent')
    assert too_many['error_code'] in {'context_budget_exceeded','execution_budget_exceeded'}
    assert len(runtime.calls)==len(scheduler.calls)==1
    service.config['_explicit_model_execution_limits']={'generic':['max_context_tokens','max_prompt_tokens']}
    limited=service.proxy_request('/api/chat',request,source='proxy:agent')
    assert limited['error_code']=='context_budget_exceeded' and limited['request_not_sent']
    assert len(runtime.calls)==len(scheduler.calls)==1

def test_proxy_implicit_model_preserves_explicit_general_role(tmp_path):
    service, runtime, _, request = proxy_service(tmp_path)
    service.config["_execution_manifest"] = {}
    service.config["models"].update(primary="other", general=MODEL)
    request.pop("model")
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert result.get("response") == "ERROR", result
    assert runtime.calls[0]["payload"]["model"] == MODEL


def test_proxy_rejects_non_string_model_before_dispatch(tmp_path):
    service, runtime, scheduler, request = proxy_service(tmp_path)
    request["model"] = {"name": MODEL}
    result = service.proxy_request("/api/generate", request, source="proxy:agent")
    assert result["error_code"] == "invalid_model" and result["request_not_sent"]
    assert not runtime.calls and not scheduler.calls
