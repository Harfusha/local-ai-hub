import sys
from types import SimpleNamespace

import pytest

from local_ai_hub import trained_models


MODEL = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"


def test_unpinned_model_uses_only_existing_local_snapshot(tmp_path, monkeypatch):
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(tmp_path)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    assert trained_models.resolve_runtime_trained_model(MODEL, "", "", allow_download=True) == tmp_path
    assert len(calls) == 1
    assert calls[0]["local_files_only"] is True
    assert calls[0]["revision"] is None


def test_supplied_hash_is_verified_even_without_revision(tmp_path, monkeypatch):
    import hashlib

    content = b"synthetic model"
    (tmp_path / "model.safetensors").write_bytes(content)
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=lambda **_: str(tmp_path)))
    digest = hashlib.sha256(content).hexdigest()
    assert trained_models.resolve_runtime_trained_model(MODEL, "", digest) == tmp_path
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        trained_models.resolve_runtime_trained_model(MODEL, "", "0" * 64)


def test_pinned_download_keeps_integrity_contract(tmp_path, monkeypatch):
    calls = []
    for name in ("config.json", "modules.json", "tokenizer.json", "tokenizer_config.json", "1_Pooling/config.json"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")

    def download(repo, revision, digest, *, allow_download):
        calls.append((repo, revision, digest, allow_download))
        return tmp_path

    monkeypatch.setattr(trained_models, "download_trained_model", download)
    assert trained_models.resolve_runtime_trained_model(MODEL, "a" * 40, "b" * 64, allow_download=True) == tmp_path
    assert calls == [(MODEL, "a" * 40, "b" * 64, False)]

def test_embedding_load_resolves_cached_trained_model(tmp_path, monkeypatch):
    from local_ai_hub import embeddings

    class Resolved(BaseException):
        pass

    calls = []

    def resolve(*args, **kwargs):
        calls.append((args, kwargs))
        raise Resolved

    model = object.__new__(embeddings.EmbeddingModel)
    model.model_name = MODEL
    model.config = {"models": {}}
    model.trust_remote_code = False
    model._st_candidates = None
    model._st_candidate_index = -1
    import threading
    model._execution_local = threading.local()
    monkeypatch.setattr(model, "_candidate_specs", lambda **_: [("sentence-transformers", "cpu")])
    monkeypatch.setattr(embeddings, "_limit_embedding_cpu_threads", lambda *_: None)
    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", resolve)
    with pytest.raises(Resolved):
        model._load_candidate(0)
    assert calls == [((MODEL, "", ""), {"allow_download": False})]


def test_reranker_finds_cached_trained_model(tmp_path, monkeypatch):
    from local_ai_hub.reranker import Reranker

    model = object.__new__(Reranker)
    model.model_name = "Harfusha/local-ai-hub-bge-reranker-v2-m3-code"
    model.config = {"models": {}}
    calls = []

    def resolve(*args, **kwargs):
        calls.append((args, kwargs))
        return tmp_path

    monkeypatch.setattr(trained_models, "resolve_runtime_trained_model", resolve)
    assert model._local_snapshot_for_model() == tmp_path
    assert calls == [((model.model_name, "", ""), {"allow_download": False})]
