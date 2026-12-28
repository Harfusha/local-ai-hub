from __future__ import annotations

import threading
import time

import pytest

import local_ai_hub.external_gpu_reservation as gpu_reservation_module
import local_ai_hub.reranker as reranker_module
from local_ai_hub.reranker import Reranker
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker
from local_ai_hub.monotonic_deadline import MonotonicDeadline
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope


def test_request_budget_bounds_cold_reranker_load(tmp_path, monkeypatch):
    reranker = Reranker({"server": {"state_dir": str(tmp_path)}, "models": {"reranker_device": "cpu"}})
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def load(**kwargs):
        started.set()
        try:
            release.wait(5)
            return False
        finally:
            finished.set()

    monkeypatch.setattr(reranker, "_ensure_model", load)
    budget = ExecutionBudget.from_request({})
    budget.deadline = MonotonicDeadline.from_timeout(0.3)
    try:
        with execution_budget_scope(budget):
            result = reranker.rerank("query", ["document"])
        assert started.is_set()
        assert result["error_code"] == "deadline_exceeded"
        assert result["outcome_unknown"] and not result["retryable"]
    finally:
        release.set()
        assert finished.wait(5)


@pytest.mark.parametrize("stop_kind,physical_outcome,owned", [
    ("deadline", "returned", False),
    ("cancel", "returned", False),
    ("deadline", "returned", True),
    ("cancel", "returned", True),
    ("deadline", "unknown", True),
    ("cancel", "unknown", True),
    ("deadline", "first_return_then_unknown", True),
    ("cancel", "first_return_then_unknown", True),
])
def test_reranker_discards_late_result_and_holds_gpu_lease_until_work_finishes(
    tmp_path, monkeypatch, synthetic_torch_distribution, stop_kind, physical_outcome, owned,
):
    # This scenario checks the exclusive reservation record, not a capacity lease.
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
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
    cleanup, retaining = threading.Event(), threading.Event()
    retained, released = [], []
    original_retain = reranker._retain_gpu_until_drained
    original_release = reranker._release_gpu_reservation

    def retain(reservation, event):
        retained.append(reservation)
        original_retain(reservation, event)
        retaining.set()

    def release(reservation):
        released.append(reservation)
        return original_release(reservation)

    monkeypatch.setattr(reranker, "_retain_gpu_until_drained", retain)
    monkeypatch.setattr(reranker, "_release_gpu_reservation", release)

    class Model:
        calls = 0

        def predict(self, pairs, **_kwargs):
            self.calls += 1
            if physical_outcome == "first_return_then_unknown" and self.calls == 1:
                return [1.0] * len(pairs)
            started.set()
            assert finish.wait(3)
            work_finished.set()
            if physical_outcome != "returned":
                raise TimeoutError("synthetic transport cleanup unconfirmed")
            return [1.0] * len(pairs)

    model = Model()
    if owned:
        model.owned_process = True
        model.cleanup_event = cleanup
    reranker._model = model
    deadline_expired = threading.Event()
    cancelled = threading.Event()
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
            result.append(reranker.rerank(
                "query", (["doc1", "doc2", "doc3"] if physical_outcome == "first_return_then_unknown"
                          else ["document"]), deadline=deadline,
                **({"cancel_event": cancelled} if stop_kind == "cancel" else {}),
            ))
        finally:
            request_finished.set()

    request_thread = threading.Thread(target=run_rerank)
    try:
        request_thread.start()
        assert started.wait(3)
        assert not finish.is_set()
        record = store.read()
        assert record is not None and record["state"] == "active"
        identity = (record["token_digest"], record["generation"])
        if stop_kind == "deadline":
            deadline_expired.set()
        else:
            cancelled.set()
        assert request_finished.wait(3)
        if stop_kind == "deadline":
            assert clock.perf_counter() >= deadline
            assert result[0]["error_code"] == "deadline_exceeded"
        else:
            assert result[0]["cancelled"]
        assert result[0]["outcome_unknown"] and result[0]["cleanup_unconfirmed"]
        assert not result[0]["retryable"] and result[0]["results"] == []
        assert not finish.is_set()
        record = store.read()
        assert record is not None and record["state"] == "active"
        assert (record["token_digest"], record["generation"]) == identity
        assert not released and not retained
    finally:
        deadline_expired.set()
        finish.set()
        if request_thread.ident is not None:
            request_thread.join(3)

    assert not request_thread.is_alive()
    assert work_finished.wait(3)
    try:
        assert model.calls == (2 if physical_outcome == "first_return_then_unknown" else 1)
        if physical_outcome != "returned":
            assert retaining.wait(3)
            record = store.read()
            assert record is not None and record["state"] == "active"
            assert (record["token_digest"], record["generation"]) == identity
            assert retained == [identity] and not released
            cleanup.set()
        wait_until = time.perf_counter() + 3
        while store.read() is not None and time.perf_counter() < wait_until:
            time.sleep(0.01)
        assert store.read() is None
        assert released == [identity]
        if physical_outcome == "returned":
            assert not retained and not cleanup.is_set()
    finally:
        cleanup.set()


def test_reranker_waits_past_short_gate_poll_until_actual_deadline(tmp_path, monkeypatch):
    reranker = Reranker({"server": {"state_dir": str(tmp_path)}, "features": {"reranker": True}})
    reranker._ensure_model = lambda **_kwargs: True
    reranker._qualification_is_live = lambda _qualification: True
    reranker._admit_pairs = lambda _pairs, **_kwargs: {}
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


def test_reranker_does_not_retry_after_dispatched_timeout(tmp_path, monkeypatch):
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError

    reranker = Reranker({"server": {"state_dir": str(tmp_path)}, "models": {"reranker_device": "cpu"}})
    calls = []

    class Model:
        def predict(self, *_args, **_kwargs):
            calls.append(1)
            raise TimeoutError("prediction timed out")

    reranker._model = Model()
    reranker.active_backend = "sentence-transformers"
    reranker.active_device = "cpu"
    monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: True)
    monkeypatch.setattr(reranker, "_prediction_payload", lambda _pairs: {})
    monkeypatch.setattr(reranker, "_admit_pairs", lambda _pairs, **_kwargs: None)
    monkeypatch.setattr(reranker, "_reranking_input_tokens", lambda _payload: 1)
    with pytest.raises(AuxiliaryAdmissionError) as error:
        reranker._predict([("q", "d")], priority=0)
    assert error.value.result()["outcome_unknown"] is True
    assert error.value.result()["retryable"] is False
    assert calls == [1]


def test_reranker_keeps_lease_on_unexpected_execution_exception(tmp_path, monkeypatch):
    from contextlib import nullcontext

    reranker = Reranker({"server": {"state_dir": str(tmp_path)}, "models": {"reranker_device": "cpu"}})
    reranker._gpu_reservation_store = object()
    released = []
    monkeypatch.setattr(reranker, "_needs_gpu_admission", lambda: True)
    monkeypatch.setattr(reranker, "_claim_gpu_reservation", lambda: ("owner", "generation"))
    monkeypatch.setattr(reranker, "_release_gpu_reservation", released.append)
    monkeypatch.setattr("local_ai_hub.gpu_sharing.capacity_guard",
                        lambda *_args: nullcontext(threading.Event()))

    def fail(*_args, **_kwargs):
        raise RuntimeError("execution result unavailable")

    monkeypatch.setattr(reranker, "_rerank_without_admission", fail)
    with pytest.raises(RuntimeError, match="execution result unavailable"):
        reranker._rerank_owned("q", ["d"])
    assert released == []


def test_reranker_counts_loaded_tokenizer_before_prediction(tmp_path):
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError

    reranker = Reranker({"server": {"state_dir": str(tmp_path)}, "models": {"reranker_device": "cpu"}})
    calls = []

    class Tokenizer:
        def encode(self, text, *, text_pair, add_special_tokens, truncation):
            calls.append((text, text_pair, add_special_tokens, truncation))
            return list(range(8))

    class Model:
        tokenizer = Tokenizer()

    reranker._model = Model()
    reranker.max_length = 7
    with pytest.raises(AuxiliaryAdmissionError):
        reranker._reranking_input_tokens({"input": [("query", "document")]})
    assert calls == [("query", "document", True, False)]


@pytest.mark.parametrize("with_deadline", [False, True])
def test_background_rerank_slot_contention_keeps_loaded_model(tmp_path, monkeypatch, with_deadline):
    reranker = Reranker({"server": {"state_dir": str(tmp_path)},
                         "models": {"reranker_device": "cpu"}})
    model = object()
    reranker._model = model
    monkeypatch.setattr(reranker, "_ensure_model", lambda **kwargs: True)
    gate = reranker._cpu_gate
    assert gate.try_acquire(priority=3)
    try:
        with pytest.raises(TimeoutError):
            reranker._predict([("query", "document")], priority=0,
                              deadline=time.perf_counter() + 10 if with_deadline else None)
        assert reranker._model is model
        assert reranker._load_error is None
    finally:
        gate.release()
