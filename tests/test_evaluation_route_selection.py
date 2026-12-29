from types import SimpleNamespace

import pytest

from local_ai_hub.model_retirement import default_evaluation_model
from local_ai_hub.service_commands import ServiceCommandMixin
from local_ai_hub.ollama_benchmark import OllamaBenchmarkMixin


@pytest.mark.parametrize(("models", "expected"), [
    ({"primary": "foreground", "general": "general", "fast_code": "fast"}, "foreground"),
    ({"general": "basalt:qwen4-35b-a3b-stq3", "fast_code": "minicpm5:15b-a2.5b-q4-k-m"},
     "basalt:qwen4-35b-a3b-stq3"),
    ({"primary": " invalid ", "fast_code": "fast"}, "fast"),
    ({"fast_code": "fast", "heavy_code": "heavy"}, ""),
    ({"fast_code": "same", "heavy_code": "same"}, "same"),
    ({"general": "bad\x00model"}, ""),
])
def test_default_evaluation_uses_configured_foreground_identity(models, expected):
    assert default_evaluation_model(models) == expected


def test_retired_default_is_not_selected_on_adam_host(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    assert default_evaluation_model({"primary": "qwen2.5-coder:3b", "general": "current"}) == "current"
    assert default_evaluation_model({"fast_code": "qwen2.5-coder:3b"}) == ""


def test_explicit_retired_evaluation_model_is_rejected_before_backend_access(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")

    class BackendTripwire:
        def __getattr__(self, name):
            raise AssertionError(f"backend accessed before retired-model rejection: {name}")

    services = SimpleNamespace(config={"models": {}}, runtime=BackendTripwire())
    result = ServiceCommandMixin.eval_suite(services, {
        "model": "qwen2.5-coder:3b",
        "cases": [{"id": "case1", "input": "x", "expected": "y"}],
    })

    assert result["success"] is False
    assert result["status_code"] == 409
    assert result["error_code"] == "model_retired_on_host"
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True
    assert result["terminal"] is True and result["retryable"] is False


def test_ollama_benchmark_retired_model_is_rejected_before_scheduler_access(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")

    class SchedulerTripwire:
        def __getattr__(self, name):
            raise AssertionError(f"scheduler accessed before retired-model rejection: {name}")

    class Runner(OllamaBenchmarkMixin):
        config = {"server": {"request_timeout_seconds": 5}}

    result = Runner().run_benchmark_scenario(
        name="scheduler",
        contract={
            "scenario": "scheduler",
            "required_fields": ["success"],
            "scenario_inputs": {
                "model": "qwen2.5-coder:3b",
                "profile": "fixture",
                "items": [{"id": "case1", "prompt": "x"}],
            },
        },
        scheduler=SchedulerTripwire(),
    )

    assert result["success"] is False
    assert result["status_code"] == 409
    assert result["error_code"] == "model_retired_on_host"
    assert result["error_type"] == "retired_benchmark_model"
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True
    assert result["terminal"] is True and result["retryable"] is False
