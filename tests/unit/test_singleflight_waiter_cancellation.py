from __future__ import annotations

import threading
import time

import pytest

from local_ai_hub.cache import SingleFlightGroup, SingleFlightWaitCancelled
from local_ai_hub.rag import RAGStore
from local_ai_hub.reranker import Reranker


def test_cancelled_waiter_leaves_shared_physical_call_running() -> None:
    group = SingleFlightGroup(default_timeout_seconds=2)
    owner_started = threading.Event()
    release_owner = threading.Event()
    owner_cancel = threading.Event()
    waiter_cancel = threading.Event()
    owner_result: list[tuple[object, bool]] = []
    compute_calls = 0

    def physical_compute():
        nonlocal compute_calls
        compute_calls += 1
        owner_started.set()
        assert release_owner.wait(2)
        return {"scores": [0.75]}

    owner = threading.Thread(
        target=lambda: owner_result.append(
            group.do("same-inference", physical_compute, cancel_event=owner_cancel)
        )
    )
    owner.start()
    assert owner_started.wait(1)

    waiter_cancel.set()
    with pytest.raises(SingleFlightWaitCancelled):
        group.do("same-inference", lambda: pytest.fail("waiter must not take over"), cancel_event=waiter_cancel)

    assert compute_calls == 1
    assert group.stats()["inflight"] == 1
    assert owner.is_alive()

    # Cancelling the owner subscriber also cannot interrupt synchronous backend
    # inference; only the backend's own return can release the shared flight.
    owner_cancel.set()
    assert owner.is_alive()
    release_owner.set()
    owner.join(timeout=1)

    assert not owner.is_alive()
    assert owner_result == [({"scores": [0.75]}, False)]
    assert group.stats()["inflight"] == 0


def test_reranker_returns_cancelled_to_waiter_without_cancelling_owner(tmp_path) -> None:
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker_device": "cpu", "reranker_backend": "torch"},
        "features": {"reranker": True},
    })
    reranker._qualification_required = lambda: False
    reranker._ensure_model = lambda **_kwargs: True
    reranker.active_device = "cpu"
    owner_started = threading.Event()
    release_owner = threading.Event()
    owner_result: list[dict] = []

    def physical_compute(*_args, **_kwargs):
        owner_started.set()
        assert release_owner.wait(2)
        return {"success": True, "results": [{"index": 0, "score": 1.0}]}

    reranker._rerank_uncached = physical_compute
    owner = threading.Thread(target=lambda: owner_result.append(reranker.rerank("q", ["d"])))
    owner.start()
    assert owner_started.wait(1)

    waiter_cancel = threading.Event()
    waiter_cancel.set()
    waiter_result = reranker.rerank("q", ["d"], cancel_event=waiter_cancel)

    assert waiter_result["cancelled"] is True
    assert waiter_result["terminal"] is True
    assert owner.is_alive()
    release_owner.set()
    owner.join(timeout=1)
    reranker.close()

    assert not owner.is_alive()
    assert owner_result[0]["success"] is True


def test_rag_propagates_cancel_during_reranker_even_if_flight_finishes(tmp_path, monkeypatch) -> None:
    class Services:
        space_id = "space:" + "a" * 64

        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "model": "embedder-v1",
                "backend": "sentence-transformers",
                "device": "cpu",
                "model_digest": "a" * 64,
                "embedding_space_id": self.space_id,
                "embeddings": [[1.0, 0.0] for _ in texts],
            }

    def qualified_route(_config, *, operation, language=None, **_kwargs):
        if language != "en":
            return None
        return {
            "purpose": f"embedding_{operation}", "language": language,
            "model": "embedder-v1", "backend": "sentence-transformers",
            "device": "cpu", "model_digest": "a" * 64,
        }

    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        qualified_route,
    )
    cancel_event = threading.Event()
    deadline = time.perf_counter() + 5
    observed_deadlines = []

    class CancelDuringRerank:
        device = "cpu"
        active_device = "cpu"

        def rerank(self, query, documents, **kwargs):
            kwargs["cancel_event"].set()
            observed_deadlines.append(kwargs.get("deadline"))
            return {
                "success": True,
                "results": [{"index": index, "score": 1.0} for index, _ in enumerate(documents)],
            }

    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "features": {"reranker": True},
            "models": {},
            "rag": {"extensions": [".py"], "ignore_dirs": [], "chunk_chars": 1024, "chunk_overlap_chars": 0},
        },
        Services(),
        CancelDuringRerank(),
    )
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("def find_target():\n    return 'target result'\n", encoding="utf-8")
    assert store.index_step(
        str(root), max_files=4, document_languages={"module.py": "en"},
    )["success"] is True

    result = store.search(
        "find target", workspace=store.workspace_id(str(root)), use_reranker=True,
        cancel_event=cancel_event, deadline=deadline, language="en",
    )

    assert result.get("cancelled") is True, result
    assert result["terminal"] is True
    assert result["success"] is False
    assert observed_deadlines == [deadline]


def test_rag_returns_cancelled_when_search_finishes_after_cancel(tmp_path) -> None:
    cancel_event = threading.Event()
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})

    def finish_after_cancel(*_args, **kwargs):
        kwargs["cancel_event"].set()
        return {"success": True, "results": [{"path": "module.py"}]}

    store._search_uncached = finish_after_cancel
    result = store.search("find target", workspace="cancel-test", cancel_event=cancel_event)

    assert result.get("cancelled") is True, result
    assert result["terminal"] is True
    assert result["success"] is False


def test_reranker_request_cancellation_isolated_from_other_deadline_request(tmp_path):
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker_device": "cpu", "reranker_backend": "torch"},
        "features": {"reranker": True},
    })
    reranker._qualification_required = lambda: False
    reranker._ensure_model = lambda **_kwargs: True
    reranker.active_device = "cpu"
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
    results = {}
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
        owner.join(1)
        assert not owner.is_alive()
        assert results["owner"]["cancelled"] is True
        assert waiter.is_alive()
    finally:
        finish.set()
        owner.join(2)
        waiter.join(2)

    assert not owner.is_alive() and not waiter.is_alive()
    assert calls == 2
    assert results["waiter"]["success"] is True
