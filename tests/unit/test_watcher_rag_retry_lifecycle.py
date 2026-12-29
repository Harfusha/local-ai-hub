import hashlib
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_watcher_change_after_preempted_rag_publishes_current_source(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "file.py"
    source.write_text("value = 1\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "rag_files_per_step": 1},
    }
    store = RAGStore(config)
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *args, **kwargs: None)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, store, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    prep._background_work_allowed = lambda: True
    monkeypatch.setattr(prep, "_yield", lambda: False)
    key = str(root.resolve())

    def reference():
        with closing(prep._connect()) as con:
            return tuple(con.execute(
                "SELECT content_hash,rag_hash FROM file_refs WHERE root=? AND path=?",
                (key, source.name),
            ).fetchone())

    try:
        prep.register(key)
        prep._watcher_active = True
        prep._watched_roots = frozenset({key})
        assert prep.notify_path_changed(str(source), root_hint=key, watcher_event="created")
        assert prep._step_inventory(dict(prep._project_row(key)))
        assert prep._step_hash(dict(prep._project_row(key)))
        assert not reference()[1]

        with monkeypatch.context() as patch:
            patch.setattr(store, "index_paths_step", lambda *args, **kwargs: {
                "preempted": True, "success": False,
            })
            assert not prep._step_rag(dict(prep._project_row(key)))
        assert not reference()[1]

        source.write_text("value = 2\n", encoding="utf-8")
        assert prep.notify_path_changed(str(source), root_hint=key, watcher_event="modified")
        assert prep._step_inventory(dict(prep._project_row(key)))
        assert prep._step_hash(dict(prep._project_row(key)))
        row = dict(prep._project_row(key))
        expected = hashlib.sha256(source.read_bytes()).hexdigest()
        assert reference()[0] == expected
        assert not reference()[1]
        assert prep._step_rag(row)
        assert reference() == (expected, expected)
        with closing(store._connect()) as con:
            chunk = con.execute(
                "SELECT text FROM chunks WHERE workspace=? AND path=?",
                (row["workspace"], source.name),
            ).fetchone()[0]
        assert "value = 2" in chunk
    finally:
        prep.close()
