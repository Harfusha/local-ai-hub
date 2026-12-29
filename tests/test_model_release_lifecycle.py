from __future__ import annotations

import gc
import sys
import threading
import types
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from local_ai_hub.embeddings import EmbeddingModel


@pytest.mark.parametrize("model_type", [EmbeddingModel])
def test_model_close_releases_loaded_model_and_is_idempotent(model_type):
    model = object.__new__(model_type)
    model._model = object()
    calls = []
    model.release = lambda timeout_seconds=3.0: calls.append(timeout_seconds) or True

    assert model.close(timeout_seconds=0.25) is True
    assert calls == [0.25]
    model._model = None
    assert model.close() is True


@pytest.fixture(autouse=True)
def fake_owned_cuda_backend(monkeypatch):
    """Keep these lock/race tests deterministic at the new process boundary."""
    from local_ai_hub import owned_model

    class Model:
        owned_process = True

        def __init__(self, kind, name, kwargs, **_options):
            backend = sys.modules["sentence_transformers"]
            self._inner = backend.SentenceTransformer(name, **kwargs)
            self.model_name = name
            self._torch = sys.modules["torch"]

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            if self._inner is not None:
                self._torch.worker_close_calls = getattr(self._torch, "worker_close_calls", 0) + 1
                self._inner = None

    monkeypatch.setattr(owned_model, "OwnedNLPModel", Model)
    monkeypatch.setattr(EmbeddingModel, "_admit_embedding_batch", lambda *_args, **_kwargs: {})


class FakeTorch(types.ModuleType):
    def __init__(self):
        super().__init__("torch")
        self.empty_cache_calls = 0
        self.synchronize_calls = 0
        self.cuda = types.SimpleNamespace(
            empty_cache=self.empty_cache, synchronize=self.synchronize
        )

    def empty_cache(self):
        self.empty_cache_calls += 1

    def synchronize(self):
        self.synchronize_calls += 1

    @staticmethod
    def get_num_threads():
        return 2

    @staticmethod
    def set_num_threads(_count):
        return None


class FakeEncoder:
    def __init__(self, entered=None, resume=None):
        self.max_seq_length = 128
        self.prompts = {}
        self.entered = entered
        self.resume = resume

    def encode(self, texts, **_kwargs):
        if self.entered is not None:
            self.entered.set()
            assert self.resume.wait(timeout=5)
        return [[float(len(text)), 1.0] for text in texts]


def _install_fake_backends(monkeypatch: pytest.MonkeyPatch, *, encoder=None):
    torch = FakeTorch()
    sentence_transformers = types.ModuleType("sentence_transformers")
    sentence_transformers.SentenceTransformer = lambda *_args, **_kwargs: encoder or FakeEncoder()
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "sentence_transformers", sentence_transformers)
    return torch


def _config(state_dir: Path) -> dict:
    return {
        "server": {"state_dir": str(state_dir)},
        "models": {
            "embedding": "fake-embedding",
            "embedding_backend": "sentence-transformers",
            "embedding_device": "cuda:0",
        },
    }


def _load_cuda_embedding(config: dict) -> EmbeddingModel:
    embedding = EmbeddingModel(config)
    embedding._candidate_specs = lambda **_kwargs: [("sentence-transformers", "cuda:0")]
    assert embedding._load_candidate(0)
    return embedding


def test_embedding_release_waits_for_inference_before_releasing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    entered = threading.Event()
    resume = threading.Event()
    encoder = FakeEncoder(entered, resume)
    torch = _install_fake_backends(monkeypatch, encoder=encoder)
    embedding = _load_cuda_embedding(_config(tmp_path / "state"))
    release_started = threading.Event()
    original_release = embedding.release

    def release_while_inference_runs():
        release_started.set()
        return original_release()

    monkeypatch.setattr(embedding, "release", release_while_inference_runs)

    with ThreadPoolExecutor(max_workers=2) as pool:
        inference = pool.submit(embedding._encode_st_batch, ["active"], query=False, priority=1)
        assert entered.wait(timeout=5)
        release = pool.submit(embedding.release)
        assert release_started.wait(timeout=5)
        assert not release.done()
        assert torch.empty_cache_calls == 0

        resume.set()
        assert inference.result(timeout=5)[0] == [[6.0, 1.0]]
        release.result(timeout=5)

    assert embedding._model is None
    assert torch.empty_cache_calls == 0
    assert torch.synchronize_calls == 0
    assert torch.worker_close_calls == 1
    assert embedding.release() is False


def test_non_cuda_backend_release_never_empties_cuda_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    torch = _install_fake_backends(monkeypatch)
    model = EmbeddingModel(_config(tmp_path / "state"))
    model._candidate_specs = lambda **_kwargs: [("openvino", "GPU")]
    assert model._load_candidate(0)

    model.release()

    assert model._model is None
    assert torch.empty_cache_calls == 0


def test_release_timeout_preserves_model_until_inference_can_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    torch = _install_fake_backends(monkeypatch)
    embedding = _load_cuda_embedding(_config(tmp_path / "state"))
    locked = threading.Event()
    unlock = threading.Event()

    def hold_release_lock():
        embedding._encoder_lock.acquire()
        locked.set()
        assert unlock.wait(timeout=5)
        embedding._encoder_lock.release()

    with ThreadPoolExecutor(max_workers=1) as pool:
        holder = pool.submit(hold_release_lock)
        assert locked.wait(timeout=5)
        assert embedding.release(timeout_seconds=0.01) is False
        assert embedding._model is not None
        assert torch.empty_cache_calls == 0
        unlock.set()
        holder.result(timeout=5)

    assert embedding.release()
    assert torch.empty_cache_calls == 0
    assert torch.worker_close_calls == 1


def test_release_drops_last_strong_model_references(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    torch = _install_fake_backends(monkeypatch)
    embedding = _load_cuda_embedding(_config(tmp_path / "state"))
    embedding_model = weakref.ref(embedding._model)

    assert embedding.release() is True
    assert embedding._model is None
    assert embedding.active_backend is None
    assert embedding.active_device is None
    gc.collect()
    assert embedding_model() is None
    assert torch.synchronize_calls == 0
    assert torch.empty_cache_calls == 0
    assert torch.worker_close_calls == 1
