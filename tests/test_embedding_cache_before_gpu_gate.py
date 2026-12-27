from contextlib import contextmanager
import pytest
from local_ai_hub.cache import stable_hash
from local_ai_hub.embeddings import EmbeddingModel

class BusyGate:
    foreground_priority = 3
    def __init__(self):
        self.attempts = 0
    @contextmanager
    def slot(self, *args, **kwargs):
        self.attempts += 1
        raise TimeoutError("fixture GPU occupied")
        yield

class FreeGate(BusyGate):
    @contextmanager
    def slot(self, *args, **kwargs):
        self.attempts += 1
        yield

def make_model(tmp_path, monkeypatch, *, backend="sentence-transformers", device="cuda", configured="auto", known=True):
    model = EmbeddingModel({"server": {"state_dir": str(tmp_path)}, "models": {
        "embedding": "fixture/local-embedding", "embedding_backend": configured,
        "embedding_device": "cuda" if configured == "sentence-transformers" else "auto",
        "embedding_dimension": 3,
    }})
    model._model = object()
    model.active_backend, model.active_device = backend, device
    identity = f"{backend}:{device}:{model.model_name}"
    model._active_cache_identity = identity
    model._loaded_model_name = model.model_name
    model._model_provenance_by_identity[identity] = {"revision": "a"*40, "digest": "b"*64}
    if known:
        model._remember_dimension(identity, 3)
    key = model._embedding_cache_key(identity, False, "fixture")
    model.cache.set(key, {"identity": identity, "dimension": 3, "vector": [1., 0., 0.]})
    model._embedding_gpu_gate = BusyGate()
    monkeypatch.setattr(model, "_load_candidate", lambda *a, **k: pytest.fail("unexpected physical model load"))
    monkeypatch.setattr(model, "_ensure_st_model", lambda *a, **k: pytest.fail("unexpected model initialization"))
    monkeypatch.setattr(model, "_claim_embedding_gpu", lambda: pytest.fail("unexpected GPU lease"))
    return model, identity

@pytest.mark.parametrize(("backend", "device"), [("sentence-transformers", "cuda"), ("openvino", "NPU")])
def test_direct_exact_cache_hit_does_not_wait_for_gpu_or_write_dimension(tmp_path, monkeypatch, backend, device):
    model, identity = make_model(tmp_path, monkeypatch, backend=backend, device=device)
    writes = []
    real_set = model.cache.set
    monkeypatch.setattr(model.cache, "set", lambda key, value: (writes.append(key), real_set(key, value))[1])
    response = model._encode_owned(["fixture"])
    assert response["success"] and response["computed"] == 0 and response["cache_hits"] == 1
    assert response["embeddings"] == [[1., 0., 0.]]
    assert response["device"] == device and model._embedding_gpu_gate.attempts == 0
    assert writes == [] and model._memory_hits == 1
    # A true miss keeps the exact GPU/NPU fallback admission behavior.
    missing = model._encode_owned(["missing"])
    assert missing["error_code"] == "gpu_reserved" and model._embedding_gpu_gate.attempts == 1
    assert not writes

def test_changed_generation_and_cold_identity_still_admit(tmp_path, monkeypatch):
    model, identity = make_model(tmp_path, monkeypatch)
    original = model._encode_uncached
    calls = []
    def drift(*a, **k):
        calls.append(k.get("cache_only"))
        value = original(*a, **k)
        model._model_instance_epochs[identity] = "changed"
        return value
    monkeypatch.setattr(model, "_encode_uncached", drift)
    response = model._encode_owned(["fixture"])
    assert response["error_code"] == "gpu_reserved" and model._embedding_gpu_gate.attempts == 1
    assert calls == [True]
    model._active_cache_identity = None
    model._model = None
    response = model._encode_owned(["fixture"])
    assert response["error_code"] == "gpu_reserved" and model._embedding_gpu_gate.attempts == 2
    assert calls == [True]

def test_budgeted_verified_stamp_avoids_duplicate_preflight(tmp_path, monkeypatch):
    model, _ = make_model(tmp_path, monkeypatch, configured="sentence-transformers")
    stamp = model._local_cache_preflight_stamp()
    assert stamp is not None
    model._embedding_gpu_gate = FreeGate()
    monkeypatch.setattr(model, "_candidate_specs", lambda *a, **k: [("sentence-transformers", "cuda")])
    monkeypatch.setattr(model, "_claim_embedding_gpu", lambda: False)
    reads = []
    monkeypatch.setattr(model, "_encode_uncached", lambda *a, **k: reads.append(k.get("cache_only")))
    response = model._encode_owned(["missing"], cache_preflight=stamp)
    assert response["error_code"] == "gpu_reserved" and model._embedding_gpu_gate.attempts == 1
    assert reads == []
    # The same model with a changed qualification must not skip the read.
    model._execution_local.qualification_id = "new-qualification"
    response = model._encode_owned(["missing"], cache_preflight=stamp)
    assert response["error_code"] == "gpu_reserved" and model._embedding_gpu_gate.attempts == 2
    assert reads == [True]

def test_first_dimension_and_new_identity_are_persisted_once(tmp_path, monkeypatch):
    model, identity = make_model(tmp_path, monkeypatch, known=False)
    writes = []
    real_set = model.cache.set
    monkeypatch.setattr(model.cache, "set", lambda key, value: (writes.append(key), real_set(key, value))[1])
    assert model._encode_owned(["fixture"])["success"]
    assert model._encode_owned(["fixture"])["success"]
    key = stable_hash({"embedding_dimension_metadata": model._dimension_identity_key(identity)})
    assert writes == [key] and model.cache.l2.get(key)["dimension"] == 3
    new_identity = "sentence-transformers:cuda:fixture/new"
    model._remember_dimension(new_identity, 3, persist_if_new=True)
    model._remember_dimension(new_identity, 3, persist_if_new=True)
    model._remember_dimension(new_identity, 4, persist_if_new=True)
    key2 = stable_hash({"embedding_dimension_metadata": model._dimension_identity_key(new_identity)})
    assert writes == [key, key2, key2] and model.cache.l2.get(key2)["dimension"] == 4
