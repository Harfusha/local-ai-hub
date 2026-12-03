from __future__ import annotations

import threading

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


def test_rag_returns_cancelled_when_search_finishes_after_cancel(tmp_path) -> None:
    cancel_event = threading.Event()
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})

    def finish_after_cancel(*_args, **kwargs):
        kwargs["cancel_event"].set()
        return {"success": True, "results": [{"path": "module.py"}]}

    store._search_uncached = finish_after_cancel
    result = store.search("find target", workspace="cancel-test", cancel_event=cancel_event)

    assert result["cancelled"] is True
    assert result["terminal"] is True
    assert result["success"] is False
