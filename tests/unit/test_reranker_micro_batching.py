from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from types import TracebackType
from typing import Any

from local_ai_hub.reranker import Reranker


class _FairTestLock:
    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._owner: int | None = None
        self._waiters: list[int] = []
        self.waiter_queued = threading.Event()

    def __enter__(self) -> _FairTestLock:
        identity = threading.get_ident()
        with self._condition:
            if self._owner is not None:
                self._waiters.append(identity)
                self.waiter_queued.set()
            while self._owner is not None or (self._waiters and self._waiters[0] != identity):
                self._condition.wait()
            if self._waiters and self._waiters[0] == identity:
                self._waiters.pop(0)
            self._owner = identity
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        with self._condition:
            self._owner = None
            self._condition.notify_all()


class _OpenCpuGate:
    def slot(self, priority: int, timeout: float = 120.0) -> Any:
        return nullcontext()


def _qualify_dispatch_fixture(reranker: Reranker) -> dict[str, Any]:
    """Install explicit synthetic route evidence for model-dispatch tests only."""
    qualification = {
        "generation_id": "synthetic-test-generation",
        "model": reranker.model_name,
        "model_digest": "a" * 64,
        "receipt_id": "synthetic-test-receipt",
        "host_fingerprint": "synthetic-test-host",
        "runtime_fingerprint": reranker._runtime_fingerprint("torch", "cpu"),
        "backend": "torch",
        "device": "cpu",
        "max_candidates": 8,
        "max_length": reranker.max_length,
    }
    reranker._configured_qualification = lambda: qualification
    reranker._snapshot_digest_value = qualification["model_digest"]
    reranker._runtime_fingerprint_value = qualification["runtime_fingerprint"]
    reranker.active_backend = qualification["backend"]
    reranker.active_device = qualification["device"]
    return qualification


class _InterleavingModel:
    def __init__(self, lock: _FairTestLock) -> None:
        self.lock = lock
        self.first_a = threading.Event()
        self.calls: list[list[str]] = []

    def predict(self, pairs: list[tuple[str, str]], **kwargs: Any) -> list[float]:
        docs = [doc for _query, doc in pairs]
        self.calls.append(docs)
        if docs and docs[0] == "A0":
            self.first_a.set()
            assert self.lock.waiter_queued.wait(timeout=3)
        return [0.5] * len(pairs)


def test_concurrent_reranks_interleave_between_two_pair_micro_batches(tmp_path: Path, synthetic_torch_distribution) -> None:
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker": "fake-reranker", "reranker_device": "cpu"},
        "features": {"reranker": True},
        "cpu_retrieval": {"reranker_batch_size": 16},
        "cache": {"reranker": False},
    })
    lock = _FairTestLock()
    model = _InterleavingModel(lock)
    reranker._predict_lock = lock
    reranker._cpu_gate = _OpenCpuGate()
    reranker._model = model
    qualification = _qualify_dispatch_fixture(reranker)
    reranker._ensure_model = lambda **kwargs: True
    reranker._candidate_specs = lambda: []
    reranker._execution_identity = lambda: "test-model"
    reranker._cache_identity = lambda **kwargs: None

    with ThreadPoolExecutor(max_workers=2) as pool:
        request_a = pool.submit(reranker.rerank, "query-a", [f"A{i}" for i in range(4)], qualification=qualification)
        assert model.first_a.wait(timeout=3)
        request_b = pool.submit(reranker.rerank, "query-b", ["B0"], qualification=qualification)
        assert lock.waiter_queued.wait(timeout=3)
        result_b = request_b.result(timeout=5)
        result_a = request_a.result(timeout=5)

    assert result_a["success"] is True
    assert result_b["success"] is True
    assert all(len(batch) <= 2 for batch in model.calls)
    assert model.calls[0] == ["A0", "A1"]
    assert model.calls[1] == ["B0"]


def test_foreground_rerank_enters_between_background_batches_with_real_gate(tmp_path, monkeypatch, synthetic_torch_distribution):
    """Use production gate and predict lock; only model inference is replaced."""
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker": "fake-reranker", "reranker_device": "cpu"},
        "features": {"reranker": True}, "cache": {"reranker": False},
    })
    first_batch = threading.Event()
    foreground_waiting = threading.Event()
    calls: list[list[str]] = []
    condition = reranker._cpu_gate._cond
    original_wait = condition.wait

    def observed_wait(timeout=None):
        if reranker._cpu_gate._foreground_waiters:
            foreground_waiting.set()
        return original_wait(timeout)

    monkeypatch.setattr(condition, "wait", observed_wait)

    class Model:
        def predict(self, pairs, **_kwargs):
            docs = [document for _query, document in pairs]
            calls.append(docs)
            if docs == ["A0", "A1"]:
                first_batch.set()
                assert foreground_waiting.wait(timeout=3)
            return [0.5] * len(pairs)

    reranker._model = Model()
    qualification = _qualify_dispatch_fixture(reranker)
    monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: True)
    monkeypatch.setattr(reranker, "_candidate_specs", lambda: [])
    monkeypatch.setattr(reranker, "_execution_identity", lambda: "same-backend")
    monkeypatch.setattr(reranker, "_cache_identity", lambda **_kwargs: None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        background = pool.submit(reranker.rerank, "background", ["A0", "A1", "A2", "A3"],
                                 priority=0, qualification=qualification)
        assert first_batch.wait(timeout=3)
        foreground = pool.submit(reranker.rerank, "foreground", ["B0"], priority=3,
                                 qualification=qualification)
        assert foreground.result(timeout=5)["success"]
        background_result = background.result(timeout=5)
    if background_result["success"]:
        assert calls == [["A0", "A1"], ["B0"], ["A2", "A3"]]
    else:
        assert background_result["retryable"] is True, background_result
        assert calls == [["A0", "A1"], ["B0"]]
