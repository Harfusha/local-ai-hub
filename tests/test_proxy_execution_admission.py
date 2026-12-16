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
