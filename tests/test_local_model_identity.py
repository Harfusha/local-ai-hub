from __future__ import annotations

import sys
import types

import pytest

from local_ai_hub.model_file_identity import snapshot_digest_info, snapshot_still_matches
from local_ai_hub.request_budget import BudgetExceededError


def test_local_snapshot_digest_tracks_files_and_changes(tmp_path):
    model = tmp_path / "model"
    model.mkdir()
    weights = model / "weights.bin"
    weights.write_bytes(b"first")
    observed = {}
    first = snapshot_digest_info(model, observed=observed)
    assert first and snapshot_still_matches(model, observed)
    weights.write_bytes(b"second")
    assert not snapshot_still_matches(model, observed)
    assert snapshot_digest_info(model)[0] != first[0]


def test_snapshot_identity_respects_cancellation(tmp_path):
    (tmp_path / "weights.bin").write_bytes(b"weights")

    def cancelled():
        raise BudgetExceededError("cancelled")

    with pytest.raises(BudgetExceededError):
        snapshot_digest_info(tmp_path, check=cancelled)


def test_local_embedding_without_hf_revision_gets_actual_identity(tmp_path, monkeypatch):
    from local_ai_hub import embeddings

    model = tmp_path / "model"
    model.mkdir()
    (model / "weights.bin").write_bytes(b"synthetic weights")
    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = lambda *a, **kw: types.SimpleNamespace()
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    monkeypatch.setattr(embeddings, "_limit_embedding_cpu_threads", lambda *a: None)
    encoder = embeddings.EmbeddingModel({"models": {
        "embedding": str(model), "embedding_backend": "sentence-transformers",
        "embedding_device": "cpu",
    }})
    assert encoder._load_candidate(0), encoder._load_error
    identity = f"{encoder.active_backend}:{encoder.active_device}:{encoder._loaded_model_name}"
    assert encoder._model_provenance(identity)["digest"] == snapshot_digest_info(model)[0]
    assert encoder._admit_embedding_batch(["hello"], query=False, input_tokens=1)["success"]


def test_changed_local_files_during_load_do_not_claim_identity(tmp_path, monkeypatch):
    from local_ai_hub import embeddings

    model = tmp_path / "model"
    model.mkdir()
    weights = model / "weights.bin"
    weights.write_bytes(b"original")
    module = types.ModuleType("sentence_transformers")

    def load(*a, **kw):
        weights.write_bytes(b"changed while loading")
        return types.SimpleNamespace()

    module.SentenceTransformer = load
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    monkeypatch.setattr(embeddings, "_limit_embedding_cpu_threads", lambda *a: None)
    encoder = embeddings.EmbeddingModel({"models": {
        "embedding": str(model), "embedding_backend": "sentence-transformers",
        "embedding_device": "cpu",
    }})
    assert encoder._load_candidate(0), encoder._load_error
    identity = f"{encoder.active_backend}:{encoder.active_device}:{encoder._loaded_model_name}"
    assert encoder._model_provenance(identity)["digest"] is None
