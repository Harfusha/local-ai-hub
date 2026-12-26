import sqlite3
import threading
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess_cards import PreprocessCardsMixin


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
