import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub import preprocess_cards, search_modes
from local_ai_hub.preprocess import ProjectPreprocessor


@pytest.mark.parametrize(("reason", "phase", "status"), [
    ("source_verification_unavailable", "hot_queries", "queued"),
    ("source_metadata_changed", "inventory", "queued"),
    ("source_content_changed", "inventory", "queued"),
])
def test_hot_query_source_verification_defers_without_publishing(tmp_path, monkeypatch, reason, phase, status):
    database = tmp_path / "preprocess.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE hot_query_state(root TEXT, query TEXT, revision_hash TEXT)")
        con.commit()

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    root = str(tmp_path / "repo")
    updates = []
    searches = []
    rag = SimpleNamespace(
        revision=lambda **kwargs: "revision",
        require_workspace_root=lambda **kwargs: "legacy",
        search=lambda *args, **kwargs: None,
    )
    owner = SimpleNamespace(
        config={}, cfg={}, rag=rag, learner=None, deterministic=None, code_index=None, services=None,
        _db_lock=threading.RLock(), _connect=connect, _hot_queries=lambda: ["query"],
        _yield=lambda: False, _set_project=lambda root, **values: updates.append((root, values)),
    )
    monkeypatch.setattr(preprocess_cards, "feature_allowed", lambda *args: True)

    def search(_search, _query, kwargs, *args, **options):
        searches.append(kwargs)
        return {"success": True, "stale_reason": reason}

    monkeypatch.setattr(search_modes, "run_rag_search_with_fallback", search)
    assert not preprocess_cards.PreprocessCardsMixin._step_hot_query(owner, {"root": root, "workspace": "ws"})
    assert searches[0]["source_root"] == root
    assert len(updates) == 1 and updates[0][0] == root
    values = updates[0][1]
    retry_after = values.pop("retry_after")
    assert values == {"phase": phase, "status": status, "last_error": reason}
    if reason == "source_verification_unavailable":
        import time
        assert 0 < retry_after - time.time() <= 60
    else:
        assert retry_after == 0
    assert phase in ProjectPreprocessor.PHASES
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM hot_query_state").fetchone()[0] == 0


def test_hot_query_retries_after_verification_recovers_without_resuming_paused_project(tmp_path, monkeypatch):
    from local_ai_hub.rag import RAGStore
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "repo"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "reject_temp_projects": False},
    }
    rag = RAGStore(config)
    monkeypatch.setattr(rag, "revision", lambda **kwargs: "revision")
    monkeypatch.setattr(rag, "require_workspace_root", lambda **kwargs: "legacy")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    key = str(root.resolve())
    monkeypatch.setattr(prep, "_hot_queries", lambda: ["query"])
    monkeypatch.setattr(prep, "_yield", lambda: False)
    monkeypatch.setattr(preprocess_cards, "feature_allowed", lambda *args: True)
    responses = iter([
        {"success": True, "stale_reason": "source_verification_unavailable"},
        {"success": True, "results": [{"path": "file.py", "evidence_id": "evidence"}]},
    ])
    monkeypatch.setattr(search_modes, "run_rag_search_with_fallback", lambda *args, **kwargs: next(responses))
    try:
        prep.register(key)
        prep._set_project(key, phase="hot_queries", status="queued", retry_after=0)
        assert not prep._step_hot_query(dict(prep._project_row(key)))
        assert prep._next_cpu_project(rebalance=False) is None
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET retry_after=0 WHERE root=?", (key,))
            con.commit()
        selected = prep._next_cpu_project(rebalance=False)
        assert selected is not None
        assert prep._step_hot_query(dict(selected))
        with closing(prep._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM hot_query_state WHERE root=?", (key,)).fetchone()[0] == 1
            con.execute("UPDATE projects SET paused=1,status='paused' WHERE root=?", (key,))
            con.commit()
        prep._set_project(key, phase="hot_queries", status="queued", retry_after=0)
        assert prep._project_row(key)["status"] == "paused"
        assert prep._next_cpu_project(rebalance=False) is None
    finally:
        prep.close()
