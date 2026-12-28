"""Text-only native aliases are not structured preprocessing specialists."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest
from local_ai_hub import background_gpu as module
from local_ai_hub.basalt_profiles import MINICPM_MODEL
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, MANAGED_MODEL_ASSETS
from local_ai_hub.preprocess_controls import PreprocessControlsMixin

PRIMARY = "qwen3.5:4b-q4_K_M"
OTHER = "fixture:structured-refiner"


def _config(tmp_path, monkeypatch, draft, refiner):
    root = tmp_path / "models" / "llama.cpp"
    root.mkdir(parents=True)
    for logical, filename in ((PRIMARY, "target.gguf"), (OTHER, "other.gguf")):
        data = filename.encode()
        (root / filename).write_bytes(data)
        monkeypatch.setitem(MANAGED_MODEL_ASSETS, logical,
                            ("fixture", "revision", filename, len(data), hashlib.sha256(data).hexdigest()))
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    config = {"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11435"},
              "_hardware": {"profile": "high", "gpus": [{"vendor": "nvidia", "name": "fixture"}]},
              "ollama": {"enabled": False}, "background_gpu": {"enabled": True},
              "preprocessing": {"model": PRIMARY, "draft_model": draft, "refiner_model": refiner,
                                "cascade_enabled": True, "hierarchical_semantic_enabled": True}}
    return config


@pytest.mark.parametrize("draft,refiner,expected_draft,expected_refiner", [
    (MINICPM_MODEL, MINICPM_MODEL, None, None),
    (MINICPM_MODEL, OTHER, None, OTHER),
    (OTHER, MINICPM_MODEL, OTHER, None),
])
def test_unsupported_optional_mini_cannot_disable_dedicated_qwen_route(tmp_path, monkeypatch,
                                                                    draft, refiner, expected_draft, expected_refiner):
    config = _config(tmp_path, monkeypatch, draft, refiner)
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    expected = {PRIMARY, *[name for name in (expected_draft, expected_refiner) if name]}
    specs = module.preprocessing_asset_specs(config, PRIMARY)
    route = module._isolated_cuda_config(config, PRIMARY)
    # Construct existing worker wrappers with fake runtimes, not native engines.
    created = []
    def construct(settings, managed_name):
        created.append((managed_name, settings))
        return SimpleNamespace(settings=settings)
    monkeypatch.setattr(module, "OllamaRuntime", construct)
    monkeypatch.setattr(module, "ModelExecutionPolicy", lambda settings: SimpleNamespace(settings=settings))
    worker = module.IdleGPUWorker(config, SimpleNamespace())
    try:
        assert graph.primary_model == PRIMARY
        assert (graph.draft_model, graph.refiner_model) == (expected_draft, expected_refiner), {
            "asset_specs": specs, "cuda_route": route, "worker_enabled": worker.enabled,
            "worker_admits_mini": worker.supports_preprocessing_model(MINICPM_MODEL),
        }
        assert graph.hierarchical is False
        assert graph.fallback_models == tuple(name for name in (expected_refiner, expected_draft) if name)
        assert specs is not None and set(specs) == expected
        assert route is not None and set(route["llama_cpp"]["managed_model_logicals"]) == expected
        assert worker.enabled and worker.supports_preprocessing_model(PRIMARY)
        assert worker.supports_preprocessing_model(MINICPM_MODEL) is False
        assert worker.supports_preprocessing_model(OTHER) is (OTHER in expected)
        assert worker._bg_config["ollama"]["enabled"] is False
        assert worker._bg_config["llama_cpp"]["fallback_to_ollama"] is False
        assert len(created) == 2  # GPU + CPU wrappers, never inference or start.
        exact = worker._bg_config["llama_cpp"]["models"][PRIMARY]
        if expected == {PRIMARY}:
            assert exact["context_length"] == 65536
            assert exact["cache_type_k"] == exact["cache_type_v"] == "q4_0"
            assert exact["gpu_layers"] == 99 and worker.parallel == 1
    finally:
        worker._executor.shutdown(wait=True)


def test_other_unknown_optional_role_still_blocks_native_graph(tmp_path, monkeypatch):
    config = _config(tmp_path, monkeypatch, MINICPM_MODEL, "unregistered-ordinary-model")
    assert module.preprocessing_asset_specs(config, PRIMARY) is None
    assert module._isolated_cuda_config(config, PRIMARY) is None
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    assert graph.refiner_model == "unregistered-ordinary-model"


def test_explicit_primary_mini_is_not_silently_substituted(tmp_path, monkeypatch):
    config = _config(tmp_path, monkeypatch, OTHER, MINICPM_MODEL)
    config["preprocessing"]["model"] = MINICPM_MODEL
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    assert graph.primary_model == MINICPM_MODEL
    assert module.preprocessing_asset_specs(config, MINICPM_MODEL) is None
    assert module._isolated_cuda_config(config, MINICPM_MODEL) is None
