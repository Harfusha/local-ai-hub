"""Text-only native aliases are not structured preprocessing specialists."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from local_ai_hub import background_gpu as module
from local_ai_hub.basalt_profiles import MINICPM_MODEL
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from local_ai_hub.preprocess_controls import PreprocessControlsMixin
from tests.preprocessing_fixture_support import register_test_asset

PRIMARY = "qwen3.5:4b-q4_K_M"
OTHER = "fixture:structured-refiner"


def _config(tmp_path, monkeypatch, draft, refiner):
    root = tmp_path / "models" / "llama.cpp"
    root.mkdir(parents=True)
    for logical, filename in ((PRIMARY, "target.gguf"), (OTHER, "other.gguf")):
        data = filename.encode()
        (root / filename).write_bytes(data)
        register_test_asset(monkeypatch, logical, filename, data)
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
def test_optional_mini_filter_preserves_exclusive_qwen_pair(tmp_path, monkeypatch,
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
        if expected != {PRIMARY}:
            # A second structured stage is still a cascade after filtering Mini.
            # The dedicated DFlash pair cannot take that stage or silently drop it.
            assert route is None and not worker.enabled
            assert worker._bg_config["ollama"]["enabled"] is False
            assert worker._cpu_route_unavailable
            return
        assert route is not None and set(route["llama_cpp"]["managed_model_logicals"]) == expected
        assert worker.enabled and worker.supports_preprocessing_model(PRIMARY)
        assert worker.supports_preprocessing_model(MINICPM_MODEL) is False
        assert worker.supports_preprocessing_model(OTHER) is (OTHER in expected)
        assert worker._bg_config["ollama"]["enabled"] is False
        assert worker._bg_config["llama_cpp"]["fallback_to_ollama"] is False
        assert len(created) == 2  # GPU + CPU wrappers, never inference or start.
        exact = worker._bg_config["llama_cpp"]["models"][PRIMARY]
        assert exact["spec_type"] == "draft-dflash2"
        assert exact["context_length"] == 65536
        assert exact["cache_type_k"] == exact["cache_type_v"] == "q4_0"
        assert exact["gpu_layers"] == 99 and worker.parallel == 1
    finally:
        worker._executor.shutdown(wait=True)


@pytest.mark.parametrize("draft,refiner", [(OTHER, MINICPM_MODEL), (MINICPM_MODEL, OTHER)])
def test_composable_cuda_route_retains_non_mini_specialist(tmp_path, monkeypatch, draft, refiner):
    config = _config(tmp_path, monkeypatch, draft, refiner)
    primary = "fixture:composable"
    register_test_asset(monkeypatch, primary, "target.gguf", b"target.gguf")
    config["preprocessing"]["model"] = primary
    route = module._isolated_cuda_config(config, primary)
    assert route["llama_cpp"]["managed_model_logicals"] == [primary, OTHER]
    assert route["llama_cpp"]["fallback_to_ollama"] is False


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


def test_explicit_mini_primary_has_typed_unstarted_worker_blocker(tmp_path, monkeypatch):
    from local_ai_hub.operational_mode import set_operational_mode
    config = _config(tmp_path, monkeypatch, OTHER, None)
    config["preprocessing"]["model"] = MINICPM_MODEL
    config["background_gpu"]["cpu_fallback_enabled"] = True
    config["ollama"]["enabled"] = True
    set_operational_mode(tmp_path, "active")
    monkeypatch.setattr(module, "OllamaRuntime", lambda settings, managed_name: SimpleNamespace(settings=settings))
    monkeypatch.setattr(module, "ModelExecutionPolicy", lambda settings: SimpleNamespace(settings=settings))
    scheduler = SimpleNamespace(foreground_busy=lambda: False, foreground_idle_seconds=lambda: 1000.0,
                                status=lambda: {"gpu_admission_state": "available"})
    worker = module.IdleGPUWorker(config, scheduler)
    host_probes = []
    monkeypatch.setattr(module, "_host_memory_admission", lambda: host_probes.append(True) or "fixture_host_probe")
    try:
        ready = worker.ready()
        reason = worker.preprocessing_route_error()
        result = worker.generate_many([{"model": MINICPM_MODEL, "source": "preprocess:file-card"}], preprocessing=True)[0]
        assert worker.model == MINICPM_MODEL and config["preprocessing"]["model"] == MINICPM_MODEL
        assert not ready, (ready, reason, result, host_probes)
        assert reason == "basalt_mini_request_unsupported" and not host_probes
        assert result["error_code"] == reason and result["operation_not_started"] and result["request_not_sent"]
        assert result["terminal"] is True and result["retryable"] is False
        assert not worker.supports_preprocessing_model(MINICPM_MODEL)
        assert not worker.supports_preprocessing_model(OTHER)  # no implicit alternate primary
        assert not worker.enabled and not worker.cpu_fallback_enabled
        assert worker._bg_config["ollama"]["enabled"] is False and worker._cpu_config["ollama"]["enabled"] is False
        status = worker.status()
        assert status["model"] == MINICPM_MODEL and status["ready"] is False
        assert status["preprocessing_accelerator"]["qualified"] is False
        assert status["preprocessing_accelerator"]["reason"] == reason
        assert status["cpu_fallback"]["route_error"] == reason
    finally:
        worker._executor.shutdown(wait=True)


def test_unsupported_primary_cannot_choose_a_different_warm_model(tmp_path, monkeypatch):
    from local_ai_hub.basalt_routes import configured_basalt_routes
    config = _config(tmp_path, monkeypatch, None, None)
    alias = "basalt:fixture-warm"
    config["preprocessing"].update(model=MINICPM_MODEL, warm_basalt_model=alias, compact_semantic=True)
    config["basalt"] = {"enabled": True, "models": {alias: {
        "pack": "fixture.basalt", "alias": "fixture", "executable": "fixture.exe", "python": "fixture.py"}}}
    assert alias in configured_basalt_routes(config)
    controls = PreprocessControlsMixin()
    controls.config = config
    controls.cfg = config["preprocessing"]
    controls.scheduler = SimpleNamespace(resident_basalt_context_hint=lambda _model: pytest.fail("unexpected residency probe"))
    assert controls._configured_preprocessing_model() == MINICPM_MODEL
    assert controls._warm_file_card_model() == ""
    assert controls._warm_file_card_ready() is False
    assert controls._file_card_enrichment_enabled() is False
