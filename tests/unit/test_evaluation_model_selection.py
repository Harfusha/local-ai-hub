from types import SimpleNamespace

from local_ai_hub.model_retirement import default_evaluation_model
from local_ai_hub.service_eval import eval_suite


def test_default_evaluation_uses_primary_and_skips_retired(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    models = {"primary": "primary-model", "fast_code": "fast-model"}
    assert default_evaluation_model(models) == "primary-model"
    models["primary"] = "qwen2.5-coder:3b"
    assert default_evaluation_model(models) == "fast-model"
    models["fast_code"] = "qwen2.5-coder:3b"
    assert default_evaluation_model(models) == ""


def test_eval_suite_uses_primary_without_dispatching_retired(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    calls = []

    def request(endpoint, payload):
        calls.append(payload["model"])
        return {"response": "answer"}

    services = SimpleNamespace(config={"models": {"primary": "primary-model", "fast_code": "fast-model"}},
                               runtime=SimpleNamespace(request=request), scheduler=None)
    result = eval_suite(services, {"cases": [{"id": "a", "input": "test", "expected": "answer"}]})
    assert result["success"]
    assert calls == ["primary-model"]
    result = eval_suite(services, {"model": "qwen2.5-coder:3b"})
    assert result["operation_not_started"]
    assert calls == ["primary-model"]


def test_evaluation_uses_general_when_other_foreground_routes_are_unavailable(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    models = {"primary": "", "fast_code": "qwen2.5-coder:3b", "general": "general-model"}
    assert default_evaluation_model(models) == "general-model"
    calls = []

    def request(endpoint, payload):
        calls.append(payload["model"])
        return {"response": "answer"}

    services = SimpleNamespace(config={"models": models}, runtime=SimpleNamespace(request=request), scheduler=None)
    result = eval_suite(services, {"cases": [{"id": "a", "input": "test", "expected": "answer"}]})
    assert result["success"] and calls == ["general-model"]
