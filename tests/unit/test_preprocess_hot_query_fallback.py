import sqlite3
import threading
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess_cards import PreprocessCardsMixin


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("reason", ["source_metadata_changed", "source_content_changed", "source_verification_unavailable"])
def test_changed_source_returns_to_inventory_without_publishing_capsule(tmp_path, fallback, reason):
    db = tmp_path / "state.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE hot_query_state(root, query, revision_hash)")
    calls = []
    transitions = []

    def search(query, **options):
        calls.append(options)
        if fallback and not options.get("lexical_only"):
            return dict(success=False, degraded=True, fallback="embedding_backend", reindex_required=False)
        return dict(success=True, results=[], index_revision="rev", fully_indexed=False,
                    degraded=True, stale_reason=reason, reindex_required=True)

    prep = SimpleNamespace(
        config={"features": {"rag": True}}, cfg={}, learner=None, deterministic=None, code_index=None,
        rag=SimpleNamespace(revision=lambda **_: "rev", search=search, require_workspace_root=lambda **_: "legacy"),
        services=SimpleNamespace(_hybrid_context=lambda *_a, **_kw: pytest.fail("stale context")),
        _hot_queries=lambda: ["architecture"], _yield=lambda: False, _db_lock=threading.Lock(),
        _connect=lambda: sqlite3.connect(db), _set_project=lambda root, **kw: transitions.append((root, kw)),
    )
    root = str(tmp_path)
    assert not PreprocessCardsMixin._step_hot_query(prep, {"root": root, "workspace": "workspace"})
    assert [call["source_root"] for call in calls] == [root] * (2 if fallback else 1)
    (changed_root, transition), = transitions
    assert changed_root == root
    assert transition["phase"] == ("hot_queries" if reason == "source_verification_unavailable" else "inventory")
    assert transition["status"] == "queued"
    assert transition["last_error"] == reason
    if reason == "source_verification_unavailable":
        import time

        assert 0 < transition["retry_after"] - time.time() <= 60
    else:
        assert transition["retry_after"] == 0


@pytest.mark.parametrize("fallback", [True, False])
@pytest.mark.parametrize("changed", [True, False])
def test_hot_query_reuses_search_evidence_without_second_context_dispatch(tmp_path, fallback, changed):
    db = tmp_path / "state.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""
            CREATE TABLE hot_query_state(root, query, revision_hash, updated_at, PRIMARY KEY(root, query));
            CREATE TABLE task_capsules(root, query, revision_hash, capsule_json, updated_at, PRIMARY KEY(root, query));
        """)
    calls = []

    def search(query, **options):
        calls.append(options)
        revision = "new" if changed else "rev"
        if not fallback:
            return {"success": True, "index_revision": revision, "results": [{"path": "module.py", "evidence_id": "source-1"}]}
        if not options.get("lexical_only"):
            return {"success": False, "degraded": True, "timed_out": True, "fallback": "deadline_exceeded"}
        return {"success": True, "index_revision": revision, "results": [{"path": "module.py", "evidence_id": "source-1"}]}

    prep = SimpleNamespace(config={"features": {"rag": True}}, cfg={}, learner=None, deterministic=None,
        code_index=None, rag=SimpleNamespace(revision=lambda **_: "rev", search=search,
                                            require_workspace_root=lambda **_: None),
        services=SimpleNamespace(_hybrid_context=lambda *_a, **_kw: pytest.fail("duplicate semantic search")),
        _hot_queries=lambda: ["architecture"], _yield=lambda: False, _db_lock=threading.Lock(),
        _stats_lock=threading.Lock(), _stats={"hot_queries": 0}, _connect=lambda: sqlite3.connect(db))
    completed = PreprocessCardsMixin._step_hot_query(prep, {"root": str(tmp_path), "workspace": "workspace"})
    assert completed is not changed
    assert len(calls) == (2 if fallback else 1)
    if fallback:
        assert calls[1]["lexical_only"] is True
    assert prep._stats["hot_queries"] == (0 if changed else 1)
    with closing(sqlite3.connect(db)) as con:
        if changed:
            assert con.execute("SELECT count(*) FROM task_capsules").fetchone()[0] == 0
            assert con.execute("SELECT count(*) FROM hot_query_state").fetchone()[0] == 0
            return
        assert con.execute("SELECT revision_hash FROM hot_query_state").fetchone()[0] == "rev"
        capsule = json.loads(con.execute("SELECT capsule_json FROM task_capsules").fetchone()[0])
        if fallback:
            assert capsule["semantic_fallback"] == "deadline_exceeded"
        assert capsule["paths"] == ["module.py"]
        assert capsule["evidence_ids"] == ["source-1"]
