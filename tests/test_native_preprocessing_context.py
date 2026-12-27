from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import background_gpu


@pytest.mark.parametrize("configured,expected", [(4096, 4096), (8192, 8192), (65536, 8192)])
def test_native_preprocessing_context_respects_card_policy(configured, expected):
    config = {"model_execution": {"background": {"context_tokens": configured}}}
    assert background_gpu._native_preprocessing_context(config) == expected


def test_cuda_preset_matches_qualified_qwen4_contract(monkeypatch):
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
    llama = route["llama_cpp"]
    assert llama["backend"] == "cuda"
    assert llama["fallback_to_ollama"] is False
    assert llama["parallel"] == 1
    assert llama["models"][model]["context_length"] == 65536
    assert llama["models"][model]["gpu_layers"] == 99
    assert llama["models"][model]["cache_type_k"] == "q4_0"
    assert llama["models"][model]["cache_type_v"] == "q4_0"


def test_igpu_preset_rejects_gpu_only_qwen4(monkeypatch):
    model = "qwen3.5:4b-q4_K_M"
    config = {
        "_hardware": {"gpus": [{"vendor": "intel", "integrated": True, "name": "Intel GPU"}]},
        "model_execution": {"background": {"context_tokens": 65536}},
    }
    monkeypatch.setattr(background_gpu, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (Path("C:/models"), {model: ("model.gguf", 1, "a" * 64)}))
    assert background_gpu._isolated_igpu_config(config, model) is None


@pytest.mark.parametrize("configured,expected", [(8192, 8192), (16384, 16384), (65536, 16384)])
def test_measured_igpu_preserves_card_context(monkeypatch, configured, expected):
    from local_ai_hub import hardware

    model = "gemma4:e2b-it-qat-q4_0"
    config = {
        "_hardware": {"gpus": [{"vendor": "intel", "integrated": True, "name": "Intel GPU"}]},
        "model_execution": {"background": {"context_tokens": configured}},
    }
    monkeypatch.setattr(background_gpu, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(hardware, "measured_meteor_lake_igpu", lambda _: True)
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (Path("C:/models"), {model: ("model.gguf", 1, "a" * 64)}))
    route = background_gpu._isolated_igpu_config(config, model)
    entry = route["llama_cpp"]["models"][model]
    assert entry["context_length"] == expected
    assert entry["cache_type_k"] == entry["cache_type_v"] == "f16"
    assert entry["flash_attention"] == "off"


def test_meteor_lake_profile_reaches_native_igpu_preset(monkeypatch, tmp_path):
    import hashlib
    from local_ai_hub.hardware import measured_meteor_lake_igpu, profile_overrides
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

    hardware = {
        "platform": "win32", "arch": "AMD64", "profile": "integrated",
        "cpu": {"name": "Intel64 Family 6 Model 170 Stepping 4"},
        "ram": {"total_gb": 32},
        "gpus": [{"vendor": "intel", "integrated": True, "name": "Intel Arc Graphics"}],
    }
    assert measured_meteor_lake_igpu(hardware)
    config = profile_overrides("integrated", hardware)
    config["_hardware"] = hardware
    model = config["preprocessing"]["model"]
    assert model == "gemma4:e2b-it-qat-q4_0"
    model_file = tmp_path / "synthetic.gguf"
    model_file.write_bytes(b"synthetic model fixture")
    digest = hashlib.sha256(model_file.read_bytes()).hexdigest()
    monkeypatch.setattr(background_gpu, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (tmp_path, {model: (model_file.name, 1, digest)}))
    route = background_gpu._isolated_igpu_config(config, model)
    assert route["llama_cpp"]["models"][model]["context_length"] == 16384
    config.update(route)
    config["server"] = {"state_dir": str(tmp_path / "state")}
    runtime = LlamaCppManagedRuntime(config)
    runtime._write_preset(device="SYCL0")
    preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    assert "ctx-size = 16384" in preset
    assert "cache-type-k = f16" in preset and "flash-attn = off" in preset
