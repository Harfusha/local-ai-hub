import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub import rag_search_helpers
from local_ai_hub.rag import RAGStore


@pytest.mark.parametrize("stop_at", ["never", "chunker", "route", "route_deadline"])
def test_rebuild_request_checks_stop_before_persisting(tmp_path, monkeypatch, stop_at):
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})
    cancelled = threading.Event()
    clock = SimpleNamespace(now=1.0)
    monkeypatch.setattr(rag_search_helpers, "time", SimpleNamespace(perf_counter=lambda: clock.now))
    searched = False
    route_calls = 0
    stopped = []
    writes = []
    route = {"model": "synthetic", "backend": "synthetic", "device": "cpu"}

    def get_route(*args, **kwargs):
        nonlocal route_calls
        route_calls += 1
        if stop_at in ("route", "route_deadline") and route_calls == 2:
            stopped.append(stop_at)
            if stop_at == "route":
                cancelled.set()
            else:
                clock.now = 2.0
        return route

    real_chunker = store._workspace_chunker_index_is_current

    def chunker(*args, **kwargs):
        result = real_chunker(*args, **kwargs)
        if stop_at == "chunker" and searched:
            stopped.append("chunker")
            cancelled.set()
        return result

    def search_uncached(*args, **kwargs):
        nonlocal searched
        searched = True
        return {"success": True, "results": [], "degraded": True,
                "fallback": "embedding_space_mismatch", "reindex_required": True,
                "embedding_space_id": "space-current"}

    real_request = store._request_workspace_reindex

    def request(*args, **kwargs):
        writes.append((args, kwargs))
        return real_request(*args, **kwargs)

    monkeypatch.setattr(store, "_embedding_retrieval_route", get_route)
    monkeypatch.setattr(store, "_qualified_document_routes_for_query", lambda *a, **kw: ((), "same", True))
    monkeypatch.setattr(store, "_workspace_chunker_index_is_current", chunker)
    monkeypatch.setattr(store, "_search_uncached", search_uncached)
    monkeypatch.setattr(store, "_request_workspace_reindex", request)
    result = store.search("needle", workspace="synthetic", cancel_event=cancelled,
                          deadline=2.0 if stop_at == "route_deadline" else None)
    assert searched
    with closing(store._connect()) as con:
        target = store._stored_workspace_reindex_target(con, "synthetic")
    if stop_at == "never":
        assert not stopped
        assert len(writes) == 1
        assert target == "space-current"
        assert result["reindex_requested"] is True
    else:
        assert stopped
        assert not writes
        assert result["success"] is False
        assert result["error_code"] == ("deadline_exceeded" if stop_at == "route_deadline" else "cancelled")
        assert target is None
        assert result.get("reindex_requested") is not True
