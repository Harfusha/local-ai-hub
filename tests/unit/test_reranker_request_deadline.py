from __future__ import annotations

import threading
import time

import pytest

import local_ai_hub.external_gpu_reservation as gpu_reservation_module
import local_ai_hub.reranker as reranker_module
from local_ai_hub.reranker import Reranker
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker


def test_reranker_discards_late_result_and_holds_gpu_lease_until_work_finishes(tmp_path, monkeypatch):
    reranker = OfflineEvaluationReranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker_backend": "torch", "reranker_device": "cuda"},
    })
    reranker.active_backend = "torch"
    reranker.active_device = "cuda"
    monkeypatch.setattr(reranker_module, "uses_torch_cuda", lambda backend, device: str(device).lower() == "cuda")
    monkeypatch.setattr(gpu_reservation_module, "conservative_gpu_capacity_budget_bytes", lambda: 2 * 1024**3)
    monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: True)
    started, finish, work_finished = threading.Event(), threading.Event(), threading.Event()

    class Model:
        def predict(self, pairs, **_kwargs):
            started.set()
            assert finish.wait(3)
            work_finished.set()
            return [1.0] * len(pairs)

    reranker._qualification_required = lambda: False
    reranker._model = Model()
    deadline_expired = threading.Event()
    deadline = time.perf_counter() + 60.0

    class ControlledTime:
        def perf_counter(self):
            return deadline if deadline_expired.is_set() else time.perf_counter()

        def __getattr__(self, name):
            return getattr(time, name)

    clock = ControlledTime()
    monkeypatch.setattr(reranker_module, "time", clock)
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    result = []
    request_finished = threading.Event()

    def run_rerank():
        try:
            result.append(reranker.rerank("query", ["document"], deadline=deadline))
        finally:
            request_finished.set()

    request_thread = threading.Thread(target=run_rerank)
    try:
        request_thread.start()
        assert started.wait(3)
        assert not finish.is_set()
        record = store.read()
        assert record is not None and record["state"] == "active"
        deadline_expired.set()
        assert request_finished.wait(3)
        assert clock.perf_counter() >= deadline
        assert result[0]["error_code"] == "deadline_exceeded"
        assert not finish.is_set()
        record = store.read()
        assert record is not None and record["state"] == "active"
    finally:
        deadline_expired.set()
        finish.set()
        if request_thread.ident is not None:
            request_thread.join(3)

    assert not request_thread.is_alive()
    assert work_finished.wait(3)
    wait_until = time.perf_counter() + 3
    while store.read() is not None and time.perf_counter() < wait_until:
        time.sleep(0.01)
    assert store.read() is None


def test_reranker_waits_past_short_gate_poll_until_actual_deadline(tmp_path, monkeypatch):
    reranker = Reranker({"server": {"state_dir": str(tmp_path)}, "features": {"reranker": True}})
    reranker._ensure_model = lambda **_kwargs: True
    reranker._qualification_is_live = lambda _qualification: True
    reranker._admit_pairs = lambda _pairs: {}
    predicted = threading.Event()

    class Model:
        def predict(self, pairs, **_kwargs):
            predicted.set()
            return [0.75] * len(pairs)

    reranker._model = Model()
    results = []
    deadline = time.perf_counter() + 2
    with reranker._cpu_gate.slot(3, timeout=1):
        worker = threading.Thread(target=lambda: results.append(reranker._predict(
            [("query", "document")], priority=3, deadline=deadline,
        )))
        worker.start()
        time.sleep(0.12)

    worker.join(1)
    assert not worker.is_alive()
    assert predicted.is_set()
    assert results == [[0.75]]


@pytest.mark.parametrize("stop_kind", ["deadline", "cancel"])
def test_reranker_discards_result_if_request_stops_during_future_completion(monkeypatch, stop_kind):
    cancel_event = threading.Event()

    class LateFuture:
        callback = None
        finished = False

        def add_done_callback(self, callback):
            self.callback = callback

        def cancel(self):
            return False

        def done(self):
            return self.finished

        def result(self, timeout=None):
            time.sleep(0.05)
            self.finished = True
            if stop_kind == "cancel":
                cancel_event.set()
            self.callback(self)
            return {"success": True, "results": [{"index": 0, "score": 1.0}]}

    class Executor:
        def submit(self, *_args, **_kwargs):
            return LateFuture()

    monkeypatch.setattr(reranker_module, "_RERANKER_DEADLINE_EXECUTOR", Executor())
    deadline = time.perf_counter() + 0.01 if stop_kind == "deadline" else None
    result = reranker_module._bounded_rerank(
        object(), "query", ["document"], {}, deadline, cancel_event if stop_kind == "cancel" else None,
    )

    if stop_kind == "deadline":
        assert result["error_code"] == "deadline_exceeded"
    else:
        assert result["cancelled"] is True
