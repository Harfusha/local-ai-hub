"""Exact request-local duplicate read keys, not a second vector cache."""
from __future__ import annotations

import pytest

from local_ai_hub import embeddings as module
from test_embedding_instance_identity import model_for


def _model(tmp_path, revision="a" * 40):
    model = model_for(tmp_path, 1.0, revision)

    def fake_encode(texts, **_kwargs):
        model._model.calls += 1
        # Distinguish literal documents, not just their lengths.
        return [[float(sum(map(ord, text))), 1.] for text in texts]

    model._model.encode = fake_encode
    return model


def _observe(monkeypatch, model):
    generated = []
    positional = []
    validated = []
    original_key = model._embedding_key_for_space
    original_read = model.cache.get_many
    original_validate = model._valid_cached_vector

    def key(space, query, text, **kwargs):
        if text:
            generated.append((space, query, text, kwargs.get("qualification")))
        return original_key(space, query, text, **kwargs)

    def read(keys):
        positional.append(list(keys))
        return original_read(keys)

    def validate(cached, identity, dimension):
        validated.append((identity, dimension))
        return original_validate(cached, identity, dimension)

    monkeypatch.setattr(model, "_embedding_key_for_space", key)
    monkeypatch.setattr(model.cache, "get_many", read)
    monkeypatch.setattr(model, "_valid_cached_vector", validate)
    return generated, positional, validated


def _keys(model, texts, query=False):
    return [model._embedding_cache_key(model._active_cache_identity, query, str(text).replace("\r\n", "\n"))
            for text in texts]


@pytest.mark.parametrize("query", [False, True])
@pytest.mark.parametrize("revision", ["a" * 40, None])
def test_warm_duplicate_normalized_text_keeps_positional_keys_and_vector_copies(tmp_path, monkeypatch, query, revision):
    model = _model(tmp_path, revision)
    unique = ["same\ntext", "čtyři 🚀\x00", "different"]
    cold = model.encode(unique, query=query)
    assert cold["success"] and cold["computed"] == 3
    expected_vectors = dict(zip(unique, cold["embeddings"]))
    # The first representative deliberately has CRLF, not canonical LF.
    texts = ["same\r\ntext", unique[1], unique[2], unique[0], unique[1], "same\r\ntext"] * 8
    expected = _keys(model, texts, query)
    before = model._model.calls
    generated, positional, validated = _observe(monkeypatch, model)
    result = model._encode_uncached(texts, query=query, cache_only=True)
    assert result["success"] and result["cache_hits"] == len(texts) and result["computed"] == 0
    assert positional == [expected] and len(validated) == len(texts)
    assert [entry[2] for entry in generated] == unique
    assert result["embedding_space_id"] == cold["embedding_space_id"]
    assert result["embeddings"] == [expected_vectors[text.replace("\r\n", "\n")] for text in texts]
    assert len({id(vector) for vector in result["embeddings"]}) == len(texts)
    result["embeddings"][0][0] = -999.
    assert result["embeddings"][3][0] == expected_vectors[unique[0]][0]
    assert model._model.calls == before


def test_forced_python_hash_collision_does_not_authorize_wrong_vector(tmp_path, monkeypatch):
    model = _model(tmp_path)
    cold = model.encode(["alpha", "beta"])
    assert cold["success"] and cold["embeddings"][0] != cold["embeddings"][1]
    texts = ["alpha", "beta", "alpha", "beta", "alpha"]
    expected = _keys(model, texts)
    before = model._model.calls
    generated, positional, validated = _observe(monkeypatch, model)
    # Override only this module's lookup accelerator. SHA key derivation and
    # actual cache values remain untouched.
    monkeypatch.setattr(module, "hash", lambda _text: 0, raising=False)
    result = model._encode_uncached(texts, cache_only=True)
    assert result["success"] and result["cache_hits"] == len(texts)
    assert positional == [expected] and len(validated) == len(texts)
    assert [entry[2] for entry in generated] == ["alpha", "beta", "beta"]
    assert result["embeddings"] == [cold["embeddings"][i] for i in [0, 1, 0, 1, 0]]
    assert model._model.calls == before


def test_all_unique_preserves_every_content_key(tmp_path, monkeypatch):
    model = _model(tmp_path)
    texts = [f"unique {index}: č\r\n" for index in range(64)]
    cold = model.encode(texts)
    assert cold["success"]
    expected = _keys(model, texts)
    generated, positional, validated = _observe(monkeypatch, model)
    result = model._encode_uncached(texts, cache_only=True)
    assert result["success"] and result["cache_hits"] == 64
    assert positional == [expected] and len(set(expected)) == len(generated) == len(validated) == 64
    assert result["embeddings"] == cold["embeddings"]


def test_qualified_nonordinary_scope_retains_original_per_item_keys(tmp_path, monkeypatch):
    model = _model(tmp_path)
    assert model.encode(["seed"])["success"]
    identity = model._active_cache_identity
    model._execution_local.qualification_id = "fixture-reviewed-qualification"
    key = model._embedding_cache_key(identity, False, "reviewed")
    model.cache.set(key, {"identity": identity, "dimension": 2, "vector": [4., 1.]})
    texts = ["reviewed"] * 6
    generated, positional, validated = _observe(monkeypatch, model)
    result = model._encode_uncached(texts, cache_only=True)
    assert result["success"] and result["cache_hits"] == 6 and result["embeddings"] == [[4., 1.]] * 6
    assert positional == [[key] * 6] and len(generated) == len(validated) == 6


def test_unknown_dimension_does_not_memoize_unverified_read_space(tmp_path, monkeypatch):
    model = _model(tmp_path)
    assert model.encode(["seed"])["success"]
    identity = model._active_cache_identity
    monkeypatch.setattr(model, "_dimension_for_identity", lambda *_args, **_kwargs: None)
    key = model._embedding_cache_key(identity, False, "unknown")
    model.cache.set(key, {"identity": identity, "dimension": 2, "vector": [4., 1.]})
    generated, positional, validated = _observe(monkeypatch, model)
    result = model._encode_uncached(["unknown"] * 6, cache_only=True)
    assert result["success"] and result["cache_hits"] == 6 and result["embeddings"] == [[4., 1.]] * 6
    assert positional == [[key] * 6] and len(generated) == len(validated) == 6


def test_non_string_conversion_keeps_original_per_item_path(tmp_path, monkeypatch):
    class TextLike:
        def __str__(self):
            return "text-like"

    model = _model(tmp_path)
    cold = model.encode(["text-like"])
    assert cold["success"]
    values = [TextLike(), TextLike(), TextLike()]
    expected = _keys(model, values)
    generated, positional, validated = _observe(monkeypatch, model)
    result = model._encode_uncached(values, cache_only=True)
    assert result["success"] and result["cache_hits"] == 3
    assert positional == [expected] and len(generated) == len(validated) == 3
    assert result["embeddings"] == cold["embeddings"] * 3


def test_duplicate_read_space_drift_during_lookup_still_fails_closed(tmp_path, monkeypatch):
    model = _model(tmp_path)
    model.backend = model.active_backend = "openvino"
    model.device = model.active_device = "NPU.0"
    identity = "openvino:NPU.0:unit-model"
    model._active_cache_identity = identity
    model.config["openvino"] = {"cache_dir": str(tmp_path / "ov"), "npu_embedding_sequence_buckets": False}
    model._record_model_provenance(identity, model=model._model)
    model._remember_dimension(identity, 2, persist=False)
    key = model._embedding_cache_key(identity, False, "same")
    model.cache.set(key, {"identity": identity, "dimension": 2, "vector": [1., 1.]})
    generation = model._embedding_load_generation(identity)
    original_read = model.cache.get_many

    def drift(keys):
        assert keys == [key] * 8
        values = original_read(keys)
        model.config["openvino"]["npu_embedding_sequence_buckets"] = True
        return values

    monkeypatch.setattr(model.cache, "get_many", drift)
    result = model._encode_uncached(["same"] * 8, cache_only=True)
    assert result["success"] is False and result["error_code"] == "embedding_model_changed"
    assert result["retryable"] is True and "embeddings" not in result
    assert model._embedding_load_generation(identity) == generation and model._model.calls == 0


def test_mixed_duplicate_misses_keep_write_path_and_physical_count(tmp_path, monkeypatch):
    model = _model(tmp_path)
    cold = model.encode(["cached"])
    assert cold["success"]
    identity = model._active_cache_identity
    texts = ["cached", "new", "new", "cached"]
    expected = _keys(model, texts)
    before = model._model.calls
    generated, positional, validated = _observe(monkeypatch, model)
    writes = []
    original_write = model.cache.set_many

    def write(values):
        writes.extend(key for key, value in values.items() if isinstance(value, dict) and "vector" in value)
        return original_write(values)

    monkeypatch.setattr(model.cache, "set_many", write)
    result = model.encode(texts)
    assert result["success"] and result["cache_hits"] == 2 and result["computed"] == 1
    assert result["batch_deduplicated"] == 1 and model._model.calls == before + 1
    assert result["embeddings"] == [cold["embeddings"][0], [float(sum(map(ord, "new"))), 1.],
                                     [float(sum(map(ord, "new"))), 1.], cold["embeddings"][0]]
    assert positional == [expected] and len(validated) == 4
    assert writes == [model._embedding_cache_key(identity, False, "new")]
    # The two read keys are memoized; the independently verified write key is
    # deliberately recomputed through the existing write path.
    assert [entry[2] for entry in generated[:3]] == ["cached", "new", "new"]
