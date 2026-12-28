from __future__ import annotations

from local_ai_hub.execution_admission import admit_transport, explicit_evaluation_request
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from capability_evidence_support import config


def test_hardware_evaluation_pins_first_configured_llama_provider_and_counts_dispatch(tmp_path):
    settings = config()
    settings["server"] = {**settings.get("server", {}), "state_dir": str(tmp_path)}
    model = "fixture-qwen:4b"
    settings["llama_cpp"] = {
        "mode": "on",
        "backend": "cuda",
        "managed_model_logicals": [model],
        "models": {model: {"url": "http://127.0.0.1:12438", "served_model": "fixture-qwen"}},
    }
    runtime = type("Runtime", (), {})()
    runtime.config = settings
    runtime.model_policy = ModelExecutionPolicy(settings)
    runtime._supports_http_attempt_telemetry = True
    physical_attempts = []

    def request_stream(endpoint, payload, _on_delta, **kwargs):
        assert settings["llama_cpp"]["models"][payload["model"]]["served_model"] == "fixture-qwen"
        rejection = admit_transport(runtime, endpoint, payload, provider="llama.cpp-cuda")
        assert rejection is None
        kwargs["on_request_attempt"](1.0, True, "")
        provider_switch = admit_transport(runtime, endpoint, payload, provider="ollama")
        assert provider_switch["error_code"] == "execution_contract_mismatch"
        return {"done": True, "prompt_eval_count": 4, "eval_count": 8}

    runtime.request_stream = request_stream
    budget = ExecutionBudget.from_request(settings, {"timeout_seconds": 10})
    payload = {"model": model, "prompt": "Reply exactly OK", "options": {"num_predict": 8}}

    with execution_budget_scope(budget):
        result = explicit_evaluation_request(
            runtime, payload,
            on_request_attempt=lambda _started, success, error: physical_attempts.append((success, error)),
        )

    assert result["done"] is True
    assert budget.snapshot()["usage"]["physical_calls"] == 1
    assert physical_attempts == [(True, "")]
