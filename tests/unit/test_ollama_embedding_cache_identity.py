from types import SimpleNamespace

import pytest

from local_ai_hub.embeddings import EmbeddingModel


@pytest.mark.parametrize("backend", ["ollama", "auto"])
def test_cached_vectors_follow_observed_ollama_digest(tmp_path, backend, monkeypatch):
    config = {
        "_execution_manifest": {},
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "embedding", "embedding_backend": backend, "embedding_device": "cpu"},
        "cache": {"embeddings": True},
    }
    state = {"digest": "a" * 64, "calls": 0}

    def request(endpoint, payload, **_kwargs):
        assert endpoint == "/api/embed"
        state["calls"] += 1
        vector = [1.0, 0.0] if state["digest"] == "a" * 64 else [0.0, 1.0]
        return {"embeddings": [vector for _ in payload["input"]]}

    model = EmbeddingModel(config)
    model._auxiliary_ollama_runtime = SimpleNamespace(
        model_digest=lambda _model, **_kwargs: state["digest"],
        version=lambda: "fixture-version",
        request=request,
    )
    first = model.encode(["hello"], query=True)
    with monkeypatch.context() as patch:
        def unexpected_admission(*_args, **_kwargs):
            pytest.fail("a cache hit must not admit physical inference")

        patch.setattr(model, "_admit_embedding_batch", unexpected_admission)
        cached = model.encode(["hello"], query=True)
    assert first["success"] and cached["success"]
    assert cached["embeddings"] == first["embeddings"]
    assert state["calls"] == 1

    state["digest"] = "b" * 64
    updated = model.encode(["hello"], query=True)
    assert updated["success"], updated
    assert updated["model_digest"] == state["digest"]
    assert updated["embedding_space_id"] != first["embedding_space_id"]
    assert updated["embeddings"] != first["embeddings"]
    assert state["calls"] == 2
