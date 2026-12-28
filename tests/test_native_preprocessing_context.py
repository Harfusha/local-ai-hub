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
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, MANAGED_MODEL_ASSETS
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (Path("C:/models"), {model: MANAGED_MODEL_ASSETS[model][2:]}))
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


@pytest.mark.parametrize("cascade,draft,refiner,expected_optional", [
    (False, "unregistered:draft", "unregistered:refiner", ()),
    (True, "gemma4:e2b-it-qat-q4_0", "", ("gemma4:e2b-it-qat-q4_0",)),
    (True, "gemma4:e2b-it-qat-q4_0", "qwen3.8:27b-iq3-s",
     ("gemma4:e2b-it-qat-q4_0", "qwen3.8:27b-iq3-s")),
])
def test_qualified_cuda_target_keeps_own_preset_with_registered_optional_stages(
        tmp_path, monkeypatch, cascade, draft, refiner, expected_optional):
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, MANAGED_MODEL_ASSETS

    model = "qwen3.5:4b-q4_K_M"
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "_hardware": {"gpus": [{"vendor": "nvidia", "name": "fixture RTX"}]},
        "model_execution": {"background": {"context_tokens": 65536}},
        "background_gpu": {"parallel": 8},
        "preprocessing": {"model": model, "cascade_enabled": cascade, "draft_model": draft,
                          "refiner_model": refiner},
    }
    entries = background_gpu.preprocessing_asset_specs(config, model)
    assert tuple(entries) == (model, *expected_optional)
    assert all(entries[name] == MANAGED_MODEL_ASSETS[name][2:] for name in entries)
    model_dir = tmp_path / "synthetic-model-names"
    model_dir.mkdir()
    for filename, _size, _digest in entries.values():
        # Exercise only preset serialization. Tiny fake bytes explicitly do
        # not establish any physical model-identity or device qualification.
        (model_dir / filename).write_bytes(b"not a model")
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts", lambda *_: (model_dir, entries))
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    route = background_gpu._isolated_cuda_config(config, model)
    llama = route["llama_cpp"]
    assert llama["parallel"] == 1 and llama["fallback_to_ollama"] is False
    assert tuple(llama["managed_model_logicals"]) == (model, *expected_optional)
    assert llama["models"][model]["context_length"] == 65536
    assert llama["models"][model]["gpu_layers"] == 99
    assert llama["models"][model]["cache_type_k"] == llama["models"][model]["cache_type_v"] == "q4_0"
    for name in expected_optional:
        entry = llama["models"][name]
        assert entry["context_length"] == 8192
        assert not {"gpu_layers", "cache_type_k", "cache_type_v"} & entry.keys()
    runtime = LlamaCppManagedRuntime({**config, **route})
    verified = []
    expected_digests = {filename: digest for filename, _size, digest in entries.values()}

    def fake_verify(path, digest):
        verified.append(path.name)
        return expected_digests.get(path.name) == digest

    monkeypatch.setattr(runtime, "_verify_model_asset_once", fake_verify)
    runtime._write_preset(device="CUDA0")
    preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    assert set(verified) == set(expected_digests)
    wildcard = preset.split("[*]", 1)[1].split("[", 1)[0]
    assert "parallel = 1" in wildcard and "models-max = 1" in wildcard
    target = preset.split("[" + llama["models"][model]["served_model"] + "]", 1)[1].split("[", 1)[0]
    assert "ctx-size = 65536" in target
    assert "n-gpu-layers = 99" in target
    assert "cache-type-k = q4_0" in target and "cache-type-v = q4_0" in target
    assert "load-on-startup = false" in target
    for name in expected_optional:
        section = preset.split("[" + llama["models"][name]["served_model"] + "]", 1)[1].split("[", 1)[0]
        assert "ctx-size = 8192" in section and "load-on-startup = false" in section
        assert "n-gpu-layers =" not in section and "cache-type-k =" not in section


@pytest.mark.parametrize("optional", ["qwen3.5:2b-q4_K_M", "qwen3.5:4b-iq3_m", "qwen3.5:4b-iq2_m", "unknown:draft"])
def test_unknown_optional_cuda_stage_keeps_registered_graph_unavailable(tmp_path, monkeypatch, optional):
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

    model = "qwen3.5:4b-q4_K_M"
    config = {"server": {"state_dir": str(tmp_path)},
              "_hardware": {"gpus": [{"vendor": "nvidia", "name": "fixture RTX"}]},
              "preprocessing": {"model": model, "cascade_enabled": True, "draft_model": optional}}
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    assert background_gpu.preprocessing_asset_specs(config, model) is None
    assert background_gpu._isolated_cuda_config(config, model) is None


@pytest.mark.parametrize("mismatch", ["filename", "size", "digest"])
def test_same_named_different_asset_does_not_inherit_qualified_target_preset(tmp_path, monkeypatch, mismatch):
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, MANAGED_MODEL_ASSETS

    model = "qwen3.5:4b-q4_K_M"
    config = {"server": {"state_dir": str(tmp_path)},
              "_hardware": {"gpus": [{"vendor": "nvidia", "name": "fixture RTX"}]},
              "model_execution": {"background": {"context_tokens": 65536}}}
    filename, size, digest = MANAGED_MODEL_ASSETS[model][2:]
    if mismatch == "filename":
        filename = "other.gguf"
    elif mismatch == "size":
        size += 1
    else:
        digest = "0" * 64
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (tmp_path, {model: (filename, size, digest)}))
    route = background_gpu._isolated_cuda_config(config, model)
    entry = route["llama_cpp"]["models"][model]
    assert entry["context_length"] == 8192
    assert not {"gpu_layers", "cache_type_k", "cache_type_v"} & entry.keys()
    assert route["llama_cpp"]["parallel"] == 1


def test_qualified_cuda_identity_used_only_for_primary_not_optional_stage(tmp_path, monkeypatch):
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

    model = "gemma4:e2b-it-qat-q4_0"
    optional = "qwen3.5:4b-q4_K_M"
    config = {"server": {"state_dir": str(tmp_path)},
              "_hardware": {"gpus": [{"vendor": "nvidia", "name": "fixture RTX"}]},
              "model_execution": {"background": {"context_tokens": 65536}},
              "preprocessing": {"model": model, "cascade_enabled": True, "draft_model": optional}}
    entries = background_gpu.preprocessing_asset_specs(config, model)
    assert tuple(entries) == (model, optional)
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts", lambda *_: (tmp_path, entries))
    route = background_gpu._isolated_cuda_config(config, model)
    for entry in route["llama_cpp"]["models"].values():
        assert entry["context_length"] == 8192
        assert not {"gpu_layers", "cache_type_k", "cache_type_v"} & entry.keys()
    assert route["llama_cpp"]["parallel"] == 1


def test_registered_optional_artifact_missing_does_not_activate_partial_graph(tmp_path, monkeypatch):
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, MANAGED_MODEL_ASSETS

    model = "qwen3.5:4b-q4_K_M"
    optional = "gemma4:e2b-it-qat-q4_0"
    # Use only tiny local fixture metadata for the exact existing resolver;
    # the optional file is absent, never downloaded or fabricated.
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, ("fixture", "revision", "target.gguf", 1, "a" * 64))
    root = tmp_path / "models" / "llama.cpp"
    root.mkdir(parents=True)
    (root / "target.gguf").write_bytes(b"x")
    config = {"server": {"state_dir": str(tmp_path)},
              "_hardware": {"gpus": [{"vendor": "nvidia", "name": "fixture RTX"}]},
              "preprocessing": {"model": model, "cascade_enabled": True, "draft_model": optional}}
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    monkeypatch.setattr(background_gpu, "preprocessing_model_roots", lambda _: [root])
    assert tuple(background_gpu.preprocessing_asset_specs(config, model)) == (model, optional)
    missing = []
    assert background_gpu._isolated_cuda_config(config, model, lambda: missing.append(True)) is None
    assert missing == [True]
    config["preprocessing"]["cascade_enabled"] = False
    assert background_gpu._isolated_cuda_config(config, model) is not None
