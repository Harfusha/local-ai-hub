"""Static discovery must not advertise an impossible non-native Basalt route."""
from __future__ import annotations

import pytest

from local_ai_hub.basalt_profiles import MINICPM_MODEL
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
from local_ai_hub.http_server import _http_hardware_capability_error
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected


def _cfg(model: str, *, ollama: bool = True, llama: bool = False, profile: str = "high") -> dict:
    return {
        "hardware": {"profile": profile},
        "features": {"tasks": True, "local_models": True, "vision": True, "repo": True},
        "ollama": {"enabled": ollama},
        "models": {"primary": model, "vision": model},
        "llama_cpp": {
            "mode": "auto" if llama else "off",
            "models": {model: {"url": "http://127.0.0.1:12438"}} if llama else {},
        },
    }


def _task_actions(cfg: dict) -> set[str]:
    return set(generate_mcp_tool_schemas(cfg)["local_ai_task"]["parameters"]["properties"]["action"]["enum"])


@pytest.mark.parametrize("model", ["basalt:missing", "BASALT:missing", MINICPM_MODEL])
@pytest.mark.parametrize("llama", [False, True])
def test_reserved_model_without_native_route_is_not_discoverable(model, llama):
    cfg = _cfg(model, llama=llama)
    fs = FeatureSet(cfg)
    assert not fs.basalt and not fs.llama_cpp
    assert not fs.tasks and not fs.has_any_model() and not fs.vision
    assert not fs.complex_text_enabled
    actions = set(fs.supported_task_actions())
    assert actions == _task_actions(cfg)
    assert not actions.intersection({"assist", "reason", "review", "delegate", "complete_code", "vision"})
    assert {"status", "wait", "result", "cancel"} <= actions
    assert {"search", "review_diff"} <= set(fs.supported_repo_actions())
    for path in ("/api/reason", "/api/assist", "/api/task/vision"):
        assert _http_hardware_capability_error(path, {}, cfg) is not None
    assert _http_hardware_capability_error("/api/review/diff", {"mode": "ast"}, cfg) is None

    # The actual runtime never attempts either Ordinary or llama transport for
    # these names. Verify the same pre-dispatch rule without a model or network.
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"_execution_manifest": {}, "ollama": {"enabled": True}}
    runtime.timeout = 20
    runtime.llama_cpp = None
    runtime.basalt = None
    runtime.model_policy = ModelExecutionPolicy({})
    with pytest.raises(ModelPreparationAdmissionRejected):
        runtime.prepare_model(model)
    result = runtime._request_stream_impl("/api/generate", {"model": model, "prompt": "fixture"}, None)
    assert result["error_code"] == "basalt_route_unavailable"
    assert result["request_not_sent"] and result["operation_not_started"]
    assert result["terminal"] and result["retryable"] is False


@pytest.mark.parametrize("ollama,llama", [(True, False), (False, True), (True, True)])
def test_ordinary_model_routes_remain_exposed(ollama, llama):
    cfg = _cfg("ordinary:fixture", ollama=ollama, llama=llama)
    fs = FeatureSet(cfg)
    assert fs.tasks and fs.has_any_model() and fs.vision
    assert fs.ollama is ollama and fs.llama_cpp is llama
    assert {"assist", "reason", "vision"} <= _task_actions(cfg)
    assert fs.capability_status()["vision"]["provider_readiness"] == "not_checked"


@pytest.mark.parametrize("compatible,allow_images,expected_text,expected_vision", [
    (True, True, True, True),
    (True, False, True, False),
    (False, True, False, False),
])
def test_explicit_native_route_requires_compatible_registry_not_ordinary_fallback(
        compatible, allow_images, expected_text, expected_vision):
    model = "basalt:fixture"
    # Ollama enabled and intentionally invalid llama mapping for same reserved ID.
    cfg = _cfg(model, llama=True)
    cfg["basalt"] = {
        "enabled": True, "alias": "fixture", "executable": "engine.exe", "python": "python.exe",
        "models": {model: {"pack": "fixture.basalt", "allow_images": allow_images}},
    }
    cfg["_hardware"] = {"profile": "high", "basalt": {
        "compatible": compatible, "candidate": {"pack": "fixture"}, "physically_qualified": False,
    }}
    fs = FeatureSet(cfg)
    assert fs.basalt is compatible
    assert not fs.llama_cpp
    assert fs.tasks is expected_text and fs.has_any_model() is expected_text
    assert fs.vision is expected_vision
    actions = _task_actions(cfg)
    assert ("reason" in actions) is expected_text
    assert ("vision" in actions) is expected_vision
    assert fs.capability_status()["vision"]["provider_readiness"] == "not_checked"


def test_invalid_reserved_role_does_not_hide_real_ordinary_foreground():
    cfg = _cfg("ordinary:fixture", llama=True)
    cfg["models"].update({"general": "basalt:missing", "vision": "basalt:missing"})
    cfg["llama_cpp"]["models"]["basalt:missing"] = {"url": "http://127.0.0.1:12439"}
    fs = FeatureSet(cfg)
    assert fs.tasks and fs.llama_cpp and fs.has_any_model()
    assert fs._configured_text_models == ("ordinary:fixture",)
    assert not fs.vision
    assert {"assist", "reason", "status"} <= _task_actions(cfg)
    assert "vision" not in _task_actions(cfg)
