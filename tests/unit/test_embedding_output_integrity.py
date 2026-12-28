import math
from types import SimpleNamespace

from local_ai_hub import embeddings as embeddings_module
from local_ai_hub.embeddings import EmbeddingModel


class _TwoDimensionalBackend:
    prompts = {}

    def encode(self, texts, **_kwargs):
        return [[1.0, 2.0] for _ in texts]


class _MixedDimensionBackend:
    prompts = {}

    def encode(self, texts, **_kwargs):
        return [
            [1.0, 2.0] if text.endswith(":2") else [1.0, 2.0, 3.0]
            for text in texts
        ]


def _configured_model(state_dir):
    model = EmbeddingModel(
        {
            "server": {"state_dir": str(state_dir)},
            "models": {
                "embedding": "test-model",
                "embedding_backend": "sentence-transformers",
                "embedding_device": "cpu",
                "embedding_dimension": 3,
            },
            "cache": {"embeddings": True},
        }
    )
    model._model = _TwoDimensionalBackend()
    model.active_backend = "sentence-transformers"
    model.active_device = "cpu"
    model._loaded_model_name = "test-model"
    model._record_model_provenance(
        "sentence-transformers:cpu:test-model",
        model=model._model,
    )
    model._admit_embedding_batch = lambda *_args, **_kwargs: {}
    return model


def test_mixed_dimension_batch_fails_without_cache_writes(tmp_path, monkeypatch):
    model = _configured_model(tmp_path)
    model._model = _MixedDimensionBackend()
    cache_writes = []
    monkeypatch.setattr(model.cache, "set", lambda *_args, **_kwargs: cache_writes.append("set"))
    monkeypatch.setattr(
        model.cache,
        "set_many",
        lambda *_args, **_kwargs: cache_writes.append("set_many"),
    )

    result = model.encode(["length:2", "length:3"])

    assert result["success"] is False
    assert "embeddings" not in result
    assert cache_writes == []


def test_cache_write_spies_observe_valid_dimension(tmp_path, monkeypatch):
    model = _configured_model(tmp_path)
    model._model = _MixedDimensionBackend()
    cache_writes = []
    monkeypatch.setattr(
        model.cache,
        "set",
        lambda *_args, **_kwargs: cache_writes.append("set"),
    )
    monkeypatch.setattr(
        model.cache,
        "set_many",
        lambda *_args, **_kwargs: cache_writes.append("set_many"),
    )

    result = model.encode(["length:3"])

    assert result["success"] is True
    assert result["embeddings"] == [[1.0, 2.0, 3.0]]
    assert {"set", "set_many"} <= set(cache_writes)


def test_configured_dimension_mismatch_fails_closed_across_instances(
    tmp_path, monkeypatch
):
    first_model = _configured_model(tmp_path)
    second_model = _configured_model(tmp_path)
    cache_writes = []
    for model in (first_model, second_model):
        monkeypatch.setattr(
            model.cache, "set",
            lambda *_args, **_kwargs: cache_writes.append("set"),
        )
        monkeypatch.setattr(
            model.cache, "set_many",
            lambda *_args, **_kwargs: cache_writes.append("set_many"),
        )

    results = [
        first_model.encode(["same input"]),
        second_model.encode(["same input"]),
    ]

    for result in results:
        assert result["success"] is False
        assert result["error_code"] == "embedding_dimension_mismatch"
        assert result["expected_dimension"] == 3
        assert result["actual_dimension"] == 2
        assert "embeddings" not in result
    assert cache_writes == []


def test_fresh_embedding_finiteness_checked_once_for_every_float(tmp_path, monkeypatch):
    model = _configured_model(tmp_path)
    model.cache_enabled = False
    model._model = _MixedDimensionBackend()
    checked = []

    def finite(value):
        checked.append(value)
        return math.isfinite(value)

    # Scope the spy to this adapter, not unrelated budget/cache code.
    monkeypatch.setattr(embeddings_module, "math", SimpleNamespace(isfinite=finite))
    result = model.encode(["length:3 A", "length:3 B"])

    assert result["success"] is True
    assert result["computed"] == 2 and result["cache_hits"] == 0
    assert result["embeddings"] == [[1.0, 2.0, 3.0], [1.0, 2.0, 3.0]]
    assert checked == [1.0, 2.0, 3.0, 1.0, 2.0, 3.0]


def test_fresh_invalid_vectors_still_fail_without_cache_publication(tmp_path, monkeypatch):
    for index, vector in enumerate(([0.0, -0.0, 0.0], [1.0, math.nan, 2.0], [1.0, math.inf, 2.0])):
        model = _configured_model(tmp_path / str(index))
        model._model = SimpleNamespace(prompts={}, encode=lambda texts, **_kw: [list(vector) for _ in texts])
        cache_writes = []
        monkeypatch.setattr(model.cache, "set_many", lambda *_args, **_kwargs: cache_writes.append("set_many"))

        result = model.encode(["invalid vector"])

        assert result["success"] is False
        assert "embeddings" not in result
        assert result["error"] == "embedding backend returned an invalid vector"
        assert cache_writes == []
