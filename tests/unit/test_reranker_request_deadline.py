from __future__ import annotations

import threading
import time

import local_ai_hub.external_gpu_reservation as gpu_reservation_module
import local_ai_hub.reranker as reranker_module
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.rag import RAGStore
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
    started = threading.Event()
    finish = threading.Event()
    work_finished = threading.Event()

    class Model:
        def predict(self, pairs, **_kwargs):
            started.set()
            assert finish.wait(3)
            work_finished.set()
            return [1.0] * len(pairs)

    reranker._qualification_required = lambda: False
    reranker._model = Model()
    deadline = time.perf_counter() + 0.5
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    try:
        result = reranker.rerank("query", ["document"], deadline=deadline)
        assert started.is_set()
        assert time.perf_counter() >= deadline
        assert result["error_code"] == "deadline_exceeded"
        record = store.read()
        assert record is not None and record["state"] == "active"
    finally:
        finish.set()

    assert work_finished.wait(1)
    wait_until = time.perf_counter() + 3
    while store.read() is not None and time.perf_counter() < wait_until:
        time.sleep(0.01)
    assert store.read() is None


def test_reranker_deadline_requests_do_not_share_owner_budget(tmp_path, monkeypatch):
    reranker = OfflineEvaluationReranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker_backend": "torch", "reranker_device": "cpu"},
    })
    reranker.active_backend = "torch"
    reranker.active_device = "cpu"
    monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: True)
    both_started, finish = threading.Event(), threading.Event()
    lock, calls = threading.Lock(), 0

    def blocked_rerank(*_args, **_kwargs):
        nonlocal calls
        with lock:
            calls += 1
            if calls == 2:
                both_started.set()
        assert finish.wait(2)
        return {"success": True, "results": []}

    reranker._rerank_uncached = blocked_rerank
    owner_cancel = threading.Event()
    results: dict[str, dict] = {}
    owner = threading.Thread(target=lambda: results.setdefault("owner", reranker.rerank(
        "same", ["document"], cancel_event=owner_cancel, deadline=time.perf_counter() + 2,
    )))
    waiter = threading.Thread(target=lambda: results.setdefault("waiter", reranker.rerank(
        "same", ["document"], deadline=time.perf_counter() + 2,
    )))
    owner.start()
    waiter.start()
    try:
        assert both_started.wait(1)
        owner_cancel.set()
    finally:
        finish.set()
        owner.join(2)
        waiter.join(2)

    assert not owner.is_alive() and not waiter.is_alive()
    assert calls == 2
    assert results["owner"]["cancelled"] is True
    assert results["waiter"]["success"] is True


def test_rag_reranker_deadlines_are_independent_and_lexical_search_stays_live(tmp_path, monkeypatch):
    reranker = OfflineEvaluationReranker({
        "server": {"state_dir": str(tmp_path / "reranker")},
        "models": {"reranker_backend": "torch", "reranker_device": "cpu"},
    })
    reranker.active_backend = "torch"
    reranker.active_device = "cpu"
    monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: True)
    rag = RAGStore({
        "server": {"state_dir": str(tmp_path / "rag")},
        "rag": {"db_path": str(tmp_path / "rag.db")},
        "features": {"reranker": True},
    }, reranker=reranker)
    monkeypatch.setattr(rag, "_embedding_space_cache_identity_known", lambda: True)
    both_started, finish = threading.Event(), threading.Event()
    lock, calls = threading.Lock(), 0

    def blocked_rerank(*_args, **_kwargs):
        nonlocal calls
        with lock:
            calls += 1
            if calls == 2:
                both_started.set()
        assert finish.wait(3)
        return {"success": True, "results": [{"index": 0, "score": 1.0}]}

    reranker._rerank_uncached = blocked_rerank

    def search(query, workspace, top_k=8, use_reranker=True, priority=3, scope_path=None,
               deadline=None, cancel_event=None, **_kwargs):
        if not use_reranker:
            return {"success": True, "results": [{"path": "lexical.py", "text": "lexical result"}]}
        ranked = reranker.rerank(query, ["document"], deadline=deadline, cancel_event=cancel_event)
        if ranked.get("cancelled"):
            return ranked
        if ranked.get("error_code") == "deadline_exceeded":
            return {"success": True, "results": [], "degraded": True, "fallback": "deadline_exceeded"}
        return {"success": True, "results": [{"path": "ranked.py", "text": "ranked result"}]}

    monkeypatch.setattr(rag, "_search_uncached", search)
    owner_cancel = threading.Event()
    owner_result, waiter_result = [], []
    owner = threading.Thread(target=lambda: owner_result.append(rag.search(
        "same", workspace="ws", use_reranker=True,
        deadline=time.perf_counter() + 0.5, cancel_event=owner_cancel,
    )))
    waiter = threading.Thread(target=lambda: waiter_result.append(rag.search(
        "same", workspace="ws", use_reranker=True,
        deadline=time.perf_counter() + 3,
    )))
    owner.start()
    waiter.start()
    try:
        assert both_started.wait(1)
        lexical_start = time.perf_counter()
        lexical = rag.search(
            "lexical", workspace="ws", use_reranker=False,
            lexical_only=True, deadline=time.perf_counter() + 1,
        )
        assert time.perf_counter() - lexical_start < 0.5
        assert lexical["results"][0]["path"] == "lexical.py"
        owner.join(1)
        assert not owner.is_alive()
        assert owner_result[0]["fallback"] == "deadline_exceeded"
        owner_cancel.set()
        assert waiter.is_alive()
    finally:
        finish.set()
        owner.join(2)
        waiter.join(2)

    assert not waiter.is_alive()
    assert calls == 2
    assert waiter_result[0]["success"] is True


def test_cancelled_rag_request_does_not_cancel_other_client(tmp_path, monkeypatch):
    rag = RAGStore({"server": {"state_dir": str(tmp_path)}, "rag": {"db_path": str(tmp_path / "rag.db")}})
    monkeypatch.setattr(rag, "_embedding_space_cache_identity_known", lambda: True)
    owner_started, waiter_started, finish = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def blocked_search(*_args, cancel_event=None, **_kwargs):
        calls.append(True)
        if cancel_event is not None:
            owner_started.set()
            assert cancel_event.wait(3)
            return {"success": False, "cancelled": True, "terminal": True,
                    "retryable": False, "results": []}
        waiter_started.set()
        assert finish.wait(3)
        return {"success": True, "results": [{"path": "shared.py", "text": "shared result"}]}

    monkeypatch.setattr(rag, "_search_uncached", blocked_search)
    owner_cancel = threading.Event()
    owner_result, waiter_result = [], []
    owner = threading.Thread(target=lambda: owner_result.append(rag.search(
        "shared", workspace="ws", cancel_event=owner_cancel,
    )))
    owner.start()
    try:
        assert owner_started.wait(1)
        waiter = threading.Thread(target=lambda: waiter_result.append(rag.search(
            "shared", workspace="ws",
        )))
        waiter.start()
        assert waiter_started.wait(1)
        owner_cancel.set()
        owner.join(1)
        assert not owner.is_alive()
        assert owner_result[0]["cancelled"] is True
        assert waiter.is_alive()
    finally:
        finish.set()
        owner.join(2)
        if "waiter" in locals():
            waiter.join(2)

    assert not owner.is_alive() and not waiter.is_alive()
    assert waiter_result[0]["success"] is True
    assert waiter_result[0]["results"][0]["path"] == "shared.py"
    assert calls == [True, True]
