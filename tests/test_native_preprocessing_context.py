from pathlib import Path

import pytest

from local_ai_hub import background_gpu


@pytest.mark.parametrize("configured,expected", [(4096, 4096), (8192, 8192), (65536, 8192)])
def test_native_preprocessing_context_respects_card_policy(configured, expected):
    config = {"model_execution": {"background": {"context_tokens": configured}}}
    assert background_gpu._native_preprocessing_context(config) == expected


def test_cuda_preset_uses_bounded_preprocessing_context(monkeypatch):
    model = "qwen3.5:4b-q4_K_M"
    config = {
        "_hardware": {"gpus": [{"vendor": "nvidia", "name": "RTX"}]},
        "model_execution": {"background": {"context_tokens": 65536}},
    }
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (Path("C:/models"), {model: ("model.gguf", 1, "a" * 64)}))
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    route = background_gpu._isolated_cuda_config(config, model)
    assert route["llama_cpp"]["models"][model]["context_length"] == 8192
