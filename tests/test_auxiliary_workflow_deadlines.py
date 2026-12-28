"""Auxiliary entry points use their own bounded phase allowances."""
import pytest

from local_ai_hub.execution_admission import request_budgeted
from local_ai_hub.request_budget import (
    ExecutionBudget, current_execution_budget, execution_budget_scope,
)


@pytest.mark.parametrize(("module", "name", "seconds"), [
    ("local_ai_hub.embeddings", "encode", 120),
    ("local_ai_hub.service_repository", "embed", 120),
    ("local_ai_hub.reranker", "rerank", 120),
    ("local_ai_hub.app_laya_runtime", "evaluate_laya_context_source", 300),
    ("local_ai_hub.app_laya_runtime", "evaluate_laya_decision", 300),
])
def test_auxiliary_entry_uses_phase_deadline(module, name, seconds):
    def operation(self):
        return {"seconds": current_execution_budget().limits["timeout_seconds"]}

    operation.__module__ = module
    operation.__name__ = name
    wrapped = request_budgeted(operation)

    class Service:
        config = {"_execution_manifest": {}, "hardware": {"profile": "cpu"},
                  "server": {"request_timeout_seconds": 180}}

    assert wrapped(Service())["seconds"] == min(seconds, 180)
    parent = ExecutionBudget.from_request(Service.config, {"execution_budget": {"timeout_seconds": 4}})
    with execution_budget_scope(parent):
        assert wrapped(Service())["seconds"] == 4


def test_auxiliary_explicit_timeout_respected():
    def operation(self, *, execution_budget=None):
        return {"seconds": current_execution_budget().limits["timeout_seconds"]}

    operation.__module__ = "local_ai_hub.embeddings"
    operation.__name__ = "encode"

    class Service:
        config = {"_execution_manifest": {}, "server": {"request_timeout_seconds": 10}}

    result = request_budgeted(operation)(Service(), execution_budget={"timeout_seconds": 3})
    assert result["seconds"] == 3


def test_direct_auxiliary_batches_use_server_ceiling():
    config = {"execution_budget": {"limits": {"max_auxiliary_calls": 12,
                                              "max_auxiliary_input_tokens": 200}}}
    budget = ExecutionBudget.from_request(config, action="auxiliary_inference")
    tickets = budget.reserve_auxiliary_batches("local", [10] * 9, kind="embedding", shared_work_id="test")
    assert len(tickets) == 9
    assert budget.limits["max_auxiliary_calls"] == 12
    limited = ExecutionBudget.from_request(config, {"execution_budget": {"max_auxiliary_calls": 2}},
                                           action="auxiliary_inference")
    from local_ai_hub.request_budget import BudgetExceededError
    with pytest.raises(BudgetExceededError):
        limited.reserve_auxiliary_batches("local", [10] * 3, kind="rerank", shared_work_id="test")


def test_embedding_entry_accepts_more_than_eight_batches(tmp_path, monkeypatch):
    from local_ai_hub.embeddings import EmbeddingModel
    from local_ai_hub.auxiliary_execution import auxiliary_call

    model = EmbeddingModel({
        "_execution_manifest": {},
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "test-model", "embedding_backend": "ollama"},
        "cpu_retrieval": {"embedding_batch_size": 1},
        "cache": {"embeddings": False},
    })
    calls = []

    def encode_owned(texts, *, query, priority, cache_preflight=None):
        assert cache_preflight is None
        for text in texts:
            with auxiliary_call(model="test-model", kind="embedding", input_tokens=1):
                calls.append(text)
        return {"success": True, "embeddings": [[1.0] for _ in texts]}

    monkeypatch.setattr(model, "_encode_owned", encode_owned)
    result = model.encode([str(i) for i in range(9)])
    assert result["success"] is True
    assert len(result["embeddings"]) == len(calls) == 9


@pytest.mark.parametrize("installed", [True, False])
def test_embedding_cold_load_is_bounded_and_not_duplicated(tmp_path, monkeypatch, installed):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from local_ai_hub.embeddings import EmbeddingModel

    model = EmbeddingModel({
        **({"_execution_manifest": {}} if installed else {}),
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "test-model", "embedding_backend": "sentence-transformers"},
        "cache": {"embeddings": False},
    })
    started, release, loaded = Event(), Event(), Event()
    loads = []

    def slow_load():
        loads.append(1)
        started.set()
        assert release.wait(5)
        model._model = object()
        model.active_backend = "sentence-transformers"
        model.active_device = "cpu"
        loaded.set()
        return True

    monkeypatch.setattr(model, "_ensure_model", slow_load)
    monkeypatch.setattr(model, "_encode_owned", lambda texts, **kwargs: {
        "success": True, "embeddings": [[1.0] for _ in texts],
    })
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(model.encode, ["first"], wait_timeout_seconds=0.2)
            assert started.wait(3)
            assert first.result(timeout=3).get("success") is not True
            second = pool.submit(model.encode, ["second"], wait_timeout_seconds=0.2)
            assert second.result(timeout=3).get("success") is not True
            assert len(loads) == 1
        finally:
            release.set()
        assert loaded.wait(3)
    result = model.encode(["third"], wait_timeout_seconds=2)
    assert result["success"] is True
    assert len(loads) == 1


def test_embedding_startup_consumes_subscriber_wait(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import local_ai_hub.embeddings as embeddings

    model = embeddings.EmbeddingModel({
        "_execution_manifest": {},
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "test-model", "embedding_backend": "sentence-transformers"},
        "cache": {"embeddings": False},
    })
    def load_model(timeout, *, priority=None):
        model._model = object()
        return {"success": True}

    monkeypatch.setattr(model, "_load_model_for_request", load_model)
    monkeypatch.setattr(embeddings, "time", SimpleNamespace(monotonic=iter([100, 100.75]).__next__))
    monkeypatch.setattr(embeddings, "run_auxiliary_shared",
                        lambda *args, **kwargs: {"wait": kwargs["wait_timeout"]})
    assert model.encode(["text"], wait_timeout_seconds=1)["wait"] == 0.25


def test_rerank_wait_observes_inherited_cancellation(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
    from local_ai_hub.reranker import Reranker

    model = Reranker({"server": {"state_dir": str(tmp_path)},
                      "models": {"reranker": "test-model"}})
    started, release, finished, cancel = Event(), Event(), Event(), Event()

    def slow_load(**kwargs):
        started.set()
        try:
            assert release.wait(5)
            return False
        finally:
            finished.set()

    monkeypatch.setattr(model, "_ensure_model", slow_load)

    def invoke():
        token = CURRENT_REQUEST_CANCEL_EVENT.set(cancel)
        try:
            return model.rerank("query", ["document"])
        finally:
            CURRENT_REQUEST_CANCEL_EVENT.reset(token)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(invoke)
        try:
            assert started.wait(3)
            cancel.set()
            result = future.result(timeout=3)
            assert result["cancelled"] is True
            assert result["cleanup_unconfirmed"] is True
        finally:
            release.set()
            assert finished.wait(3)


@pytest.mark.parametrize("installed", [True, False])
def test_embedding_cold_load_completes_and_reuses_model(tmp_path, monkeypatch, installed):
    from local_ai_hub.embeddings import EmbeddingModel

    model = EmbeddingModel({
        **({"_execution_manifest": {}} if installed else {}),
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "test-model", "embedding_backend": "sentence-transformers"},
        "cache": {"embeddings": False},
    })
    loads = []

    def load():
        loads.append(1)
        model._model = object()
        model.active_backend = "sentence-transformers"
        model.active_device = "cpu"
        return True

    monkeypatch.setattr(model, "_ensure_model", load)
    monkeypatch.setattr(model, "_encode_owned", lambda texts, **kwargs: {
        "success": True, "embeddings": [[1.0] for _ in texts],
    })
    for text in ("first", "second"):
        assert model.encode([text], wait_timeout_seconds=3)["embeddings"] == [[1.0]]
    assert len(loads) == 1


def test_rerank_first_subscriber_cancel_does_not_cancel_shared_work(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, Lock

    from local_ai_hub.reranker import Reranker

    model = Reranker({"_execution_manifest": {}, "server": {"state_dir": str(tmp_path)},
                      "models": {"reranker": "test-model"}})
    started, joined, release, first_cancel = Event(), Event(), Event(), Event()
    lock = Lock()
    subscriptions = []
    original = model.flight_group.get_or_compute_shared

    def track(key, compute, **kwargs):
        subscribe = kwargs["on_subscribe"]

        def on_subscribe(work):
            subscribe(work)
            with lock:
                subscriptions.append(1)
                if len(subscriptions) == 2:
                    joined.set()

        return original(key, compute, **{**kwargs, "on_subscribe": on_subscribe})

    def owned(*args, **kwargs):
        worker_cancel = kwargs["cancel_event"]
        started.set()
        assert release.wait(5)
        assert not worker_cancel.is_set()
        return {"success": True, "results": [{"index": 0, "score": 1.0}]}

    # Synthetic already-loaded CPU model owner; the actual shared
    # orchestration still binds this identity before scheduling the callback.
    model._model = object()
    model.active_backend, model.active_device = "torch", "cpu"
    model._runtime_fingerprint_value = "e" * 64
    monkeypatch.setattr(model, "_ensure_model", lambda **kwargs: True)
    monkeypatch.setattr(model, "_rerank_uncached", lambda *args, **kwargs: None)
    monkeypatch.setattr(model, "_rerank_without_admission", owned)
    monkeypatch.setattr(model.flight_group, "get_or_compute_shared", track)
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(model.rerank, "q", ["doc"], cancel_event=first_cancel)
            assert started.wait(3)
            second = pool.submit(model.rerank, "q", ["doc"])
            assert joined.wait(3)
            first_cancel.set()
            assert first.result(timeout=3)["cancelled"] is True
            release.set()
            assert second.result(timeout=3)["success"] is True
        finally:
            release.set()


@pytest.mark.parametrize("installed", [True, False])
def test_embedding_service_shares_work_with_independent_cancellation(tmp_path, monkeypatch, installed):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, Lock

    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
    from local_ai_hub.embeddings import EmbeddingModel
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    from local_ai_hub.services import ServiceRepositoryMixin

    config = {**({"_execution_manifest": {}} if installed else {}), "server": {"state_dir": str(tmp_path)},
              "models": {"embedding": "test-model", "embedding_backend": "ollama"},
              "cache": {"embeddings": False}}
    service = object.__new__(ServiceRepositoryMixin)
    service.embeddings = EmbeddingModel(config)
    started, joined, release, first_cancel = Event(), Event(), Event(), Event()
    lock = Lock()
    subscriptions, executions = [], []
    original = service.embeddings.flight_group.get_or_compute_shared

    def track(key, compute, **kwargs):
        subscribe = kwargs["on_subscribe"]
        def on_subscribe(work):
            subscribe(work)
            with lock:
                subscriptions.append(1)
                if len(subscriptions) == 2:
                    joined.set()
        return original(key, compute, **{**kwargs, "on_subscribe": on_subscribe})

    def encode_owned(texts, **kwargs):
        executions.append(1)
        cancellation = CURRENT_REQUEST_CANCEL_EVENT.get()
        started.set()
        assert release.wait(5)
        assert not cancellation.is_set()
        return {"success": True, "embeddings": [[1.0]]}

    monkeypatch.setattr(service.embeddings.flight_group, "get_or_compute_shared", track)
    monkeypatch.setattr(service.embeddings, "_encode_owned", encode_owned)

    def invoke(cancel):
        token = CURRENT_REQUEST_CANCEL_EVENT.set(cancel)
        try:
            if installed:
                budget = ExecutionBudget.from_request(config, action="auxiliary_inference")
                with execution_budget_scope(budget):
                    return service._encode_embedding_bounded(
                        ["same"], model="test-model", query=False, priority=3, wait_timeout=4,
                    )
            return service._encode_embedding_bounded(
                ["same"], model="test-model", query=False, priority=3, wait_timeout=4,
            )
        finally:
            CURRENT_REQUEST_CANCEL_EVENT.reset(token)

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(invoke, first_cancel)
            assert started.wait(3)
            second = pool.submit(invoke, Event())
            assert joined.wait(3)
            first_cancel.set()
            assert first.result(timeout=3).get("success") is not True
            release.set()
            assert second.result(timeout=3)["success"] is True
            assert len(executions) == 1
        finally:
            release.set()


def test_embedding_budget_cancellation_is_not_reported_as_timeout():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from types import SimpleNamespace

    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    from local_ai_hub.services import ServiceRepositoryMixin

    started, release = Event(), Event()
    def encode(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return {"success": True, "embeddings": [[1.0]]}

    service = object.__new__(ServiceRepositoryMixin)
    service.embeddings = SimpleNamespace(encode=encode)
    budget = ExecutionBudget.from_request({})
    def invoke():
        with execution_budget_scope(budget):
            return service._encode_embedding_bounded(
                ["text"], model="test", query=False, priority=3, wait_timeout=4,
            )

    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            future = pool.submit(invoke)
            assert started.wait(3)
            budget.cancel()
            result = future.result(timeout=3)
            assert result["cancelled"] is True
            assert not result.get("timed_out", False)
            assert result["outcome_unknown"] is True
            assert not result.get("operation_not_started", False)
        finally:
            release.set()


def test_background_embedding_yields_busy_gpu_without_waiting():
    from local_ai_hub.embeddings import EmbeddingModel
    from local_ai_hub.priority_gate import CooperativePriorityGate

    model = EmbeddingModel.__new__(EmbeddingModel)
    model.device = "cuda"
    gate = CooperativePriorityGate()
    model._embedding_gpu_gate = gate
    calls = []
    def encode_owned_impl(*args, cache_preflight=None):
        assert cache_preflight is None
        calls.append(args)
        return {"success": True}

    model._encode_owned_impl = encode_owned_impl
    assert gate.try_acquire(priority=3)
    try:
        result = model._encode_gpu_admitted(["text"], False, 0, None)
        assert result["operation_not_started"] is True
        assert result["retryable"] is True
        assert calls == []
    finally:
        gate.release()
    assert model._encode_gpu_admitted(["text"], False, 3, None)["success"] is True
    assert len(calls) == 1
