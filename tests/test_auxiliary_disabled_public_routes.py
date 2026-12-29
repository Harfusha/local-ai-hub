"""Explicitly disabled auxiliary models must never enter a provider loader."""

import pytest

from local_ai_hub.embeddings import EmbeddingModel


@pytest.mark.parametrize("value", [None, "", " ", "bad\0model"])
def test_disabled_auxiliary_public_routes_do_not_load(tmp_path, monkeypatch, value):
    config = {"server": {"state_dir": str(tmp_path)},
              "models": {"embedding": value},
              "features": {"rag": True, "local_models": True},
              "cache": {"embeddings": False}}

    def unexpected_load(*args, **kwargs):
        pytest.fail("disabled auxiliary route tried to load a model")

    monkeypatch.setattr(EmbeddingModel, "_load_model_for_request", unexpected_load)
    embedding = EmbeddingModel(config)
    assert not embedding.enabled
    encoded = embedding.encode(["synthetic query"], query=True)
    assert encoded["error_code"] == "embedding_route_unavailable"
    assert encoded["request_not_sent"]
