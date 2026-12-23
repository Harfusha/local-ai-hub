from types import SimpleNamespace

import pytest

from local_ai_hub import model_distribution
from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("method", ["generate", "chat"])
def test_preprocessing_model_uses_configured_runtime_without_provisioning(monkeypatch, method):
    def forbidden(*args, **kwargs):
        raise AssertionError("inference must not provision or register models")

    monkeypatch.setattr(model_distribution, "ensure_distribution_model", forbidden)
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"models": {"allow_hf_downloads": True}}
    runtime.model_policy = SimpleNamespace(apply_project_settings=lambda model, payload, **kw: (model, payload))
    calls = []

    def request(path, payload):
        calls.append((path, payload))
        return {"success": True}

    runtime.request = request
    model = "qwen2.5-coder-prep-v4:3b"
    if method == "generate":
        result = runtime.generate(model, "fixture")
    else:
        result = runtime.chat(model, [{"role": "user", "content": "fixture"}])
    assert result["success"]
    assert calls[0][0] == ("/api/generate" if method == "generate" else "/api/chat")
    assert calls[0][1]["model"] == model
