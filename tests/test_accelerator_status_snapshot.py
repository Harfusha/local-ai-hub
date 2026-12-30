from local_ai_hub import accelerators, hardware


def test_status_reuses_configured_hardware_snapshot(monkeypatch):
    def unexpected_probe(_profile):
        raise AssertionError("status should reuse the configured hardware snapshot")

    monkeypatch.setattr(hardware, "detect_hardware", unexpected_probe)
    monkeypatch.setattr(accelerators, "openvino_runtime", lambda: {})
    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: [])
    monkeypatch.setattr(accelerators, "_configured_candidates", lambda *args, **kwargs: [])
    monkeypatch.setattr(accelerators, "_torch_gpu_route_for_hardware", lambda gpus: "cuda" if gpus else None)
    result = accelerators.accelerator_status({"_hardware": {"gpus": [{"name": "GPU"}]}})
    assert result["embedding"]["torch_gpu_available"] is True


def _notebook_config(model, backend, device):
    return {
        "hardware": {"profile": "integrated"},
        "_hardware": {
            "profile": "integrated", "ram": {"total_gb": 32},
            "gpus": [{"vendor": "intel", "name": "Intel Arc Graphics",
                      "integrated": True, "vram_mb": 0}],
            "npus": [{"vendor": "intel", "name": "Intel AI Boost", "device": "NPU"}],
        },
        "_static_capability_config_revision": "a" * 64,
        "features": {"rag": True, "local_models": True, "vision": False},
        "ollama": {"enabled": False},
        "models": {"embedding": model, "embedding_backend": backend, "embedding_device": device},
    }


def _virtual_accelerator_inventory(monkeypatch):
    def unexpected_probe(_profile):
        raise AssertionError("configured notebook inventory must not be re-probed")

    monkeypatch.setattr(hardware, "detect_hardware", unexpected_probe)
    monkeypatch.setattr(accelerators, "openvino_runtime", lambda: {
        "installed": True, "available": True, "devices": ["CPU", "GPU.0", "NPU"],
        "device_types": {"GPU.0": "integrated"},
    })
    monkeypatch.setattr(accelerators, "_onnx_providers", lambda: set())
    monkeypatch.setattr(accelerators, "_torch_gpu_route_for_hardware", lambda _gpus: None)


def test_native_nomic_is_not_an_ordinary_notebook_embedding_route(monkeypatch):
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.model_capability_matrix import current_embedding_retrieval_route
    from local_ai_hub.nomic_candidate_execution import native_nomic_requested
    from local_ai_hub.rag_index import RAGIndexMixin

    _virtual_accelerator_inventory(monkeypatch)
    model = "nomic-ai/nomic-embed-text-v2-moe"
    for backend in ("llama_cpp", "gguf", " LLAMA_CPP "):
        for device in ("cpu", "NPU", "GPU.0", "cuda:0"):
            config = _notebook_config(model, backend, device)
            assert native_nomic_requested(backend, model)
            feature = FeatureSet(config)
            assert feature.embedding_retrieval_enabled is False
            assert feature.embedding_disabled_reason == "nomic_native_runtime_candidate_only"
            assert feature.model_task_available("embedding") is False
            assert current_embedding_retrieval_route(config, operation="query") is None
            assert current_embedding_retrieval_route(config, operation="document") is None
            index = RAGIndexMixin()
            index.config = config
            assert index._embedding_route_disabled()
            assert index._embedding_retrieval_route("query") is None
            status = accelerators.accelerator_status(config)["embedding"]
            assert status["backend"] == backend.strip().lower()
            assert status["requested_device"] == device
            assert status["candidates"] == []


def test_notebook_ordinary_embedding_routes_keep_existing_candidates(monkeypatch):
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.model_capability_matrix import current_embedding_retrieval_route
    from local_ai_hub.rag_index import RAGIndexMixin

    _virtual_accelerator_inventory(monkeypatch)
    for model, backend, device, candidates in (
        ("nomic-ai/nomic-embed-text-v2-moe", "sentence-transformers", "cpu",
         [("sentence-transformers", "cpu")]),
        ("intfloat/e5-small-v2", "auto", "auto",
         [("openvino", "NPU"), ("openvino", "GPU.0"), ("sentence-transformers", "cpu")]),
        ("intfloat/e5-small-v2", "openvino", "GPU.0", [("openvino", "GPU.0")]),
    ):
        config = _notebook_config(model, backend, device)
        feature = FeatureSet(config)
        assert feature.embedding_retrieval_enabled is True
        assert feature.embedding_disabled_reason is None
        index = RAGIndexMixin()
        index.config = config
        assert not index._embedding_route_disabled()
        for operation in ("query", "document"):
            route = current_embedding_retrieval_route(config, operation=operation)
            assert route and route["model"] == model and route["backend"] == backend
            assert index._embedding_retrieval_route(operation) == route
        assert accelerators.accelerator_status(config)["embedding"]["candidates"] == candidates


def test_static_notebook_surface_cannot_advertise_candidate_only_native_nomic():
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.static_capability_surface import (
        apply_static_capability_surface, build_static_capability_surface,
    )

    model = "nomic-ai/nomic-embed-text-v2-moe"
    native = _notebook_config(model, "llama_cpp", "cpu")
    ordinary = _notebook_config(model, "sentence-transformers", "cpu")
    status, correct = build_static_capability_surface(native)
    assert status == 200 and correct["feature_flags"]["embedding_retrieval_enabled"] is False
    restored = apply_static_capability_surface(native, FeatureSet(native), correct)
    assert restored is not None
    assert restored.embedding_retrieval_enabled is False
    # The old server projected this ordinary availability from an identical
    # config revision even for candidate-only native Nomic.
    old_status, stale = build_static_capability_surface(ordinary)
    assert old_status == 200 and stale["feature_flags"]["embedding_retrieval_enabled"] is True
    assert apply_static_capability_surface(native, FeatureSet(native), stale) is None
    assert apply_static_capability_surface(ordinary, FeatureSet(ordinary), stale) is not None
