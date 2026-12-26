import pytest

from local_ai_hub.model_retirement import default_evaluation_model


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
