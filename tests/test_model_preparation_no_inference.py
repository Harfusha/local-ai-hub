from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected


def runtime(embedding):
    result = object.__new__(OllamaRuntime)
    result.config = {"ollama": {"enabled": True}, "llama_cpp": {"mode": "off", "fallback_to_ollama": True}}
    result.timeout = 3
    result._mixed_fallback_model = ""
    result._mixed_fallback_guard = None
    result.llama_cpp = SimpleNamespace(supports_model=lambda _model: False, ensure_model=lambda *_a, **_kw: False)
    result.model_policy = SimpleNamespace(profile=lambda _model: SimpleNamespace(num_ctx=4096))
    result.ensure_running = lambda **_kwargs: True
    result.loaded_model_details = lambda **_kw: []
    result.loaded_model_inventory = lambda **_kw: {"complete": True, "models": []}
    result._invalidate_loaded_cache = lambda: None
    result._is_embedding_model = lambda _model: embedding
    result.model_digest = lambda _model, **_kw: "a" * 64
    return result


def test_embedding_preparation_does_not_encode_even_empty_text():
    backend = runtime(True)
    calls = []
    backend.request = lambda endpoint, payload, **kwargs: calls.append((endpoint, payload, kwargs)) or {"embeddings": []}
    backend.loaded_model_details = lambda **_kw: [{"name": "embedding", "context_length": 4096,
        "size_bytes": 100, "vram_bytes": 100, "cpu_bytes": 0,
        "placement_observed": True, "placement_source": "ollama_loaded_inventory"}] if calls else []
    assert backend.prepare_model("embedding", unload_others=False) == []
    assert len(calls) == 1 and calls[0][0] == "/api/embed"
    assert calls[0][1]["input"] == []
    assert calls[0][2]["deadline"] > time.monotonic()


def test_embedding_unload_does_not_encode_empty_text():
    backend = runtime(True)
    calls = []
    backend.request = lambda endpoint, payload, **kwargs: calls.append((endpoint, payload)) or {"embeddings": []}
    assert backend.unload_model("embedding") is True
    assert calls == [("/api/embed", {"model": "embedding", "keep_alive": 0, "input": []})]


def test_mixed_provider_fallback_load_explicitly_disables_generation():
    backend = runtime(False)
    calls = []
    backend._request_stream_tracked = lambda endpoint, payload, *_args, **kwargs: calls.append((endpoint, payload)) or {"done": True}
    backend.loaded_model_inventory = lambda **_kw: {"complete": True, "models": [
        {"backend": "ollama", "name": "code", "context_length": 4096, "digest": "a" * 64}
    ] if calls else []}
    assert backend._prepare_ollama_fallback("code", unload_others=False, post_unload_admission=None,
        should_stop=lambda: False, deadline=time.monotonic() + 1) == []
    assert calls[0][0] == "/api/generate"
    assert calls[0][1]["prompt"] == "" and calls[0][1]["options"]["num_predict"] == 0


def test_fallback_reuses_verified_warm_alias_without_loading_or_unloading():
    backend = runtime(False)
    backend.loaded_model_inventory = lambda **_kw: {"complete": True, "models": [
        {"backend": "ollama", "name": "warm:latest", "context_length": 4096, "digest": "a" * 64}
    ]}
    backend._request_stream_tracked = lambda *_a, **_kw: pytest.fail("unexpected load")
    backend.unload_inventory_model = lambda *_a, **_kw: pytest.fail("unexpected unload")
    assert backend._prepare_ollama_fallback("code", unload_others=False, post_unload_admission=None,
        should_stop=lambda: False, deadline=time.monotonic() + 1) == []


def test_normal_preparation_reuses_verified_warm_alias():
    backend = runtime(False)
    backend.loaded_model_details = lambda **_kw: [{
        "backend": "ollama", "name": "warm:latest", "digest": "a" * 64, "context_length": 4096,
        "size_bytes": 100, "vram_bytes": 100, "cpu_bytes": 0, "placement_observed": True,
    }]
    backend.unload_model = lambda *_a, **_kw: pytest.fail("unexpected unload")
    backend.request = lambda *_a, **_kw: pytest.fail("unexpected load")
    assert backend.prepare_model("code", unload_others=True) == []


def test_normal_preparation_verifies_alias_after_load():
    backend = runtime(False)
    calls = []
    backend.request = lambda endpoint, payload, **_kw: calls.append((endpoint, payload)) or {"done": True}
    backend.loaded_model_details = lambda **_kw: [{
        "backend": "ollama", "name": "warm:latest", "digest": "a" * 64, "context_length": 4096,
        "size_bytes": 100, "vram_bytes": 100, "cpu_bytes": 0, "placement_observed": True,
    }] if calls else []
    assert backend.prepare_model("code", unload_others=False) == []
    assert calls[0][0] == "/api/generate" and calls[0][1]["options"]["num_ctx"] == 4096


def test_normal_preparation_rejects_unconfirmed_stale_same_name():
    backend = runtime(False)
    backend.loaded_model_details = lambda **_kw: [{
        "backend": "ollama", "name": "code", "digest": "b" * 64, "context_length": 4096,
    }]
    unloaded = []
    backend.unload_model = lambda name, **_kw: unloaded.append(name) or False
    backend.request = lambda *_a, **_kw: pytest.fail("unexpected load")
    with pytest.raises(ModelPreparationAdmissionRejected) as exc:
        backend.prepare_model("code", unload_others=False)
    assert unloaded == ["code"]


def test_unknown_requested_digest_never_unloads_resident():
    from local_ai_hub.ollama_models import ModelPreparationNotStarted
    backend = runtime(False)
    backend.model_digest = lambda *_a, **_kw: None
    backend.loaded_model_details = lambda **_kw: [{
        "backend": "ollama", "name": "code", "digest": "b" * 64, "context_length": 4096,
    }]
    backend.unload_model = lambda *_a, **_kw: pytest.fail("unexpected unload")
    backend.request = lambda *_a, **_kw: pytest.fail("unexpected load")
    with pytest.raises(ModelPreparationNotStarted):
        backend.prepare_model("code", unload_others=True)


def test_unknown_resident_digest_never_unloads_resident():
    from local_ai_hub.ollama_models import ModelPreparationNotStarted
    backend = runtime(False)
    backend.loaded_model_details = lambda **_kw: [{
        "backend": "ollama", "name": "code", "context_length": 4096,
    }]
    backend.unload_model = lambda *_a, **_kw: pytest.fail("unexpected unload")
    with pytest.raises(ModelPreparationNotStarted):
        backend.prepare_model("code", unload_others=True)


@pytest.mark.parametrize("result", [{"done": True, "outcome_unknown": True}, {"done": False}, {"done": True}])
def test_mixed_fallback_rejects_unconfirmed_load_or_residency(result):
    backend = runtime(False)
    backend._request_stream_tracked = lambda *_args, **_kw: result
    with pytest.raises(ModelPreparationAdmissionRejected):
        backend._prepare_ollama_fallback("code", unload_others=False, post_unload_admission=None,
            should_stop=lambda: False, deadline=time.monotonic() + 1)
