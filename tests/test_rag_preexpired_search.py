"""Stopped legacy lexical searches must not touch storage or serve cached hits."""
import threading

import pytest

from tests.test_audit_round3_rag import FixtureEmbeddings, FixtureStore


@pytest.fixture
def lexical_store(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.py").write_text("def copperfalcon():\n    return 'copperfalcon'\n", encoding="utf-8")
    store = FixtureStore({"server": {"state_dir": str(tmp_path / "state")}, "rag": {}},
                         FixtureEmbeddings())
    assert store.index(str(root), workspace="audit")["success"]
    assert getattr(store, "_managed_structural_identity", None) is None
    return store


@pytest.mark.parametrize("warm", [False, True])
@pytest.mark.parametrize("stop", ["deadline", "cancelled"])
def test_preexpired_legacy_search_never_reads_or_computes(lexical_store, monkeypatch, warm, stop):
    store = lexical_store

    def search(**kwargs):
        return store.search("copperfalcon", workspace="audit", lexical_only=True, **kwargs)

    if warm:
        initial = search()
        assert initial["success"] and initial["results"], initial
    cancelled = threading.Event()
    if stop == "cancelled":
        cancelled.set()

    def unexpected(*args, **kwargs):
        pytest.fail("Pre-stopped search accessed storage or embeddings")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_connect", unexpected)
        patch.setattr(store, "_search_uncached", unexpected)
        patch.setattr(FixtureEmbeddings, "embed", unexpected)
        result = search(deadline=0) if stop == "deadline" else search(cancel_event=cancelled)
    assert result["success"] is False
    assert result["results"] == []
    assert result["error_code"] == ("deadline_exceeded" if stop == "deadline" else "cancelled")
    assert result["retrieval_execution"]["computations"] == 0

    fresh = search()
    assert fresh["success"] and fresh["results"], fresh
    if warm:
        assert fresh["search_cache"]["hit"] is True


@pytest.mark.parametrize("delivery", ["hit", "coalesced", "unknown"])
def test_cache_hit_after_deadline_never_returns_matches(lexical_store, monkeypatch, delivery):
    from types import SimpleNamespace
    from local_ai_hub import rag_search_helpers

    store = lexical_store
    options = {"workspace": "audit", "lexical_only": True}
    initial = store.search("copperfalcon", **options)
    assert initial["success"] and initial["results"]
    lookup = store.search_flight.get_or_compute
    clock = SimpleNamespace(now=1.0)

    def expire_on_cache_read(*args, **kwargs):
        raw, hit, coalesced = lookup(*args, **kwargs)
        assert hit
        clock.now = 2.0
        if delivery == "unknown":
            return {"success": False, "outcome_unknown": True, "terminal": False}, False, True
        if delivery == "coalesced":
            return raw, False, True
        return raw, hit, coalesced

    with monkeypatch.context() as patch:
        patch.setattr(rag_search_helpers, "time", SimpleNamespace(perf_counter=lambda: clock.now))
        patch.setattr(store.search_flight, "get_or_compute", expire_on_cache_read)
        result = store.search("copperfalcon", deadline=2.0, **options)
    assert result["success"] is False
    if delivery == "unknown":
        assert result["outcome_unknown"] is True and result["terminal"] is False
        assert not result.get("timed_out")
    else:
        assert result["timed_out"] is True and result["error_code"] == "deadline_exceeded"
    assert not result.get("results")
    assert result["retrieval_execution"]["computations"] == 0
    fresh = store.search("copperfalcon", **options)
    assert fresh["search_cache"]["hit"] is True and fresh["results"] == initial["results"]


@pytest.mark.parametrize("when", ["revision", "publication", "postprocessing"])
@pytest.mark.parametrize("stop", ["deadline", "cancelled"])
def test_cache_read_obeys_stop_during_validation(lexical_store, monkeypatch, when, stop):
    from types import SimpleNamespace
    from local_ai_hub import rag_search_helpers

    store = lexical_store
    options = {"workspace": "audit", "lexical_only": True}
    initial = store.search("copperfalcon", **options)
    assert initial["success"] and initial["results"]
    event = threading.Event()
    clock = SimpleNamespace(now=1.0)
    method = {"revision": "_revision_from_connection",
              "publication": "_workspace_chunker_index_is_current",
              "postprocessing": "_postprocess_search_payload"}[when]
    original = getattr(store, method)
    calls = []

    def interrupted(*args, **kwargs):
        value = original(*args, **kwargs)
        calls.append(when)
        if stop == "deadline":
            clock.now = 2.0
        else:
            event.set()
        return value

    with monkeypatch.context() as patch:
        patch.setattr(rag_search_helpers, "time", SimpleNamespace(perf_counter=lambda: clock.now))
        patch.setattr(store, method, interrupted)
        if when == "revision":
            patch.setattr(store.search_flight, "get_or_compute",
                          lambda *a, **kw: pytest.fail("stopped request entered cache lookup"))
        result = store.search("copperfalcon", deadline=2.0, cancel_event=event, **options)
    assert calls == [when]
    assert result["success"] is False and result["results"] == []
    assert result["error_code"] == ("cancelled" if stop == "cancelled" else "deadline_exceeded")
    assert result["retrieval_execution"]["computations"] == 0
    assert "source_freshness" not in result
    fresh = store.search("copperfalcon", **options)
    assert fresh["search_cache"]["hit"] is True and fresh["results"] == initial["results"]
