from __future__ import annotations

from types import SimpleNamespace

from capability_evidence_support import config
from local_ai_hub.execution_admission import admit_transport, explicit_evaluation_request
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope


def test_explicit_evaluation_binds_actual_configured_provider_once():
    cfg = config()
    runtime = SimpleNamespace(config=cfg, model_policy=ModelExecutionPolicy(cfg))
    payload = {
        "model": "small:1.5b",
        "prompt": "Reply exactly OK",
        "options": {"num_predict": 8, "temperature": 0.0},
    }
    observed = {}

    def request_stream(endpoint, applied, _on_delta, **_kwargs):
        observed["actual_provider"] = "llama.cpp-cuda"
        observed["actual_admission"] = admit_transport(
            runtime, endpoint, applied, provider=observed["actual_provider"],
        )
        observed["changed_provider_admission"] = admit_transport(
            runtime, endpoint, applied, provider="ollama",
        )
        return {"done": True, "prompt_eval_count": 4, "eval_count": 2}

    runtime.request_stream = request_stream
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        result = explicit_evaluation_request(runtime, payload)

    assert result["done"] is True
    assert observed["actual_admission"] is None
    assert observed["changed_provider_admission"]["error_code"] == "execution_contract_mismatch"
    assert budget.snapshot()["usage"]["physical_calls"] == 1


def test_explicit_evaluation_reaches_configured_llama_cpp_adapter(tmp_path):
    model = "small:1.5b"
    cfg = {
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"enabled": False},
        "llama_cpp": {
            "mode": "on", "backend": "cuda", "managed_model_logical": model,
            "models": {model: {"url": "http://127.0.0.1:12438", "served_model": "hub-small-test",
                               "context_length": 4096}},
        },
    }
    runtime = OllamaRuntime(cfg)
    observed = {}

    attempt_events = []

    def llama_request(endpoint, payload, *_args, **kwargs):
        observed["provider_admission"] = admit_transport(
            runtime, endpoint, payload, provider="llama.cpp-cuda",
        )
        callback = kwargs.get("on_request_attempt")
        if callable(callback):
            callback(1.0, True, "")
            attempt_events.append("called")
        return {"done": True, "response": "OK", "prompt_eval_count": 4, "eval_count": 2}

    runtime.llama_cpp.request_stream = llama_request
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        result = explicit_evaluation_request(
            runtime, {"model": model, "prompt": "Reply exactly OK",
                      "options": {"num_predict": 8, "temperature": 0.0}},
            on_request_attempt=lambda *_args: None,
        )

    assert result["response"] == "OK"
    assert observed["provider_admission"] is None
    assert attempt_events == ["called"]


def test_explicit_evaluation_provider_rejection_does_not_report_attempt(tmp_path):
    model = "small:1.5b"
    cfg = {
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"enabled": False},
        "llama_cpp": {
            "mode": "on", "backend": "cuda", "managed_model_logical": model,
            "models": {model: {"url": "http://127.0.0.1:12438", "served_model": "hub-small-test",
                               "context_length": 4096}},
        },
    }
    runtime = OllamaRuntime(cfg)
    runtime.llama_cpp.request_stream = lambda endpoint, payload, *_args, **_kwargs: (
        admit_transport(runtime, endpoint, payload, provider="llama.cpp-cuda")
        or admit_transport(runtime, endpoint, payload, provider="ollama")
    )
    attempts = []
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        result = explicit_evaluation_request(
            runtime, {"model": model, "prompt": "Reply exactly OK",
                      "options": {"num_predict": 8, "temperature": 0.0}},
            on_request_attempt=lambda *args: attempts.append(args),
        )

    assert result["error_code"] == "execution_contract_mismatch"
    assert result["operation_not_started"] is True
    assert attempts == []
    # This is the reserved budget slot, not a provider request attempt.
    assert budget.snapshot()["usage"]["physical_calls"] == 1


def test_explicit_evaluation_policy_failure_is_known_pre_dispatch(tmp_path):
    cfg = {"server": {"state_dir": str(tmp_path)}}
    runtime = SimpleNamespace(
        config=cfg,
        model_policy=SimpleNamespace(apply_payload=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("fixture"))),
    )
    budget = ExecutionBudget.from_request(cfg, {})
    with execution_budget_scope(budget):
        result = explicit_evaluation_request(
            runtime, {"model": "fixture", "prompt": "test", "options": {"num_predict": 8}},
        )
    assert result["error_code"] == "evaluation_admission_failed"
    assert result["operation_not_started"] is True and result["request_not_sent"] is True
    assert budget.snapshot()["usage"]["physical_calls"] == 0
