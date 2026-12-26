import pytest

from local_ai_hub.app_runtime import _startup_foreground_model


@pytest.mark.parametrize("startup", ["fast_code", "registry.ollama.ai/library/qwen2.5-coder:3b"])
def test_startup_never_selects_retired_model_on_adampc(monkeypatch, startup):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    config = {"models": {"fast_code": "qwen2.5-coder:3b"}}
    assert _startup_foreground_model(config, {"startup_model": startup}) is None


def test_startup_preserves_other_host_and_configured_models(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "OtherPC")
    config = {"models": {"fast_code": "qwen2.5-coder:3b"}}
    assert _startup_foreground_model(config, {}) == "qwen2.5-coder:3b"
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    config["models"]["fast_code"] = "configured-model"
    assert _startup_foreground_model(config, {}) == "configured-model"
