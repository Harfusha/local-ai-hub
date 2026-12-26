from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_purge_removes_only_unregistered_project_capsules(tmp_path):
    roots = [tmp_path / name for name in ("removed", "retained")]
    for root in roots:
        root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False},
    }
    rag = SimpleNamespace(workspace_id=lambda root: root, remove_project=lambda *a, **k: None)
    prep = ProjectPreprocessor(config, None, rag,
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    try:
        prep.enabled = True
        for root in roots:
            assert prep.register(str(root))["success"]
        with closing(prep._connect()) as con, con:
            con.executemany("INSERT INTO task_capsules VALUES(?,?,?,?,?)",
                            [(str(root.resolve()), "query", "revision", "{}", 1.0) for root in roots])
            con.executemany(
                "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at) VALUES(?,?,?,?,?)",
                [(str(root.resolve()), "fixture", "revision", "ready", 1.0) for root in roots],
            )
        assert prep.unregister(str(roots[0]), purge_data=True)["success"]
        with closing(prep._connect()) as con:
            assert [row[0] for row in con.execute("SELECT root FROM task_capsules")] == [str(roots[1].resolve())]
            assert [row[0] for row in con.execute("SELECT root FROM external_index_state")] == [str(roots[1].resolve())]
        assert prep.register(str(roots[0]))["success"]
        with closing(prep._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM task_capsules WHERE root=?", (str(roots[0].resolve()),)).fetchone()[0] == 0
    finally:
        prep.close()


def test_missing_root_returning_during_purge_is_reindexed(tmp_path, monkeypatch):
    root = tmp_path / "returning"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False},
    }
    rag = SimpleNamespace(workspace_id=lambda path: path)
    prep = ProjectPreprocessor(config, None, rag,
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        before = prep._project_row(str(root.resolve()))["inventory_request_generation"]
        root.rmdir()

        def purge_then_return(path, workspace):
            root.mkdir()
            return True

        monkeypatch.setattr(prep, "_purge_project_secondary_indexes", purge_then_return)
        monkeypatch.setattr(prep, "_vacuum_derived_databases", lambda: None)
        result = prep.cleanup_deleted_projects()
        assert result["pruned_count"] == 0
        row = prep._project_row(str(root.resolve()))
        assert row["status"] == "queued" and row["phase"] == "inventory"
        assert row["paused"] == 0 and row["inventory_request_generation"] == before + 1
    finally:
        prep.close()


def test_refresh_cannot_cross_new_cleanup_barrier(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False},
    }
    rag = SimpleNamespace(workspace_id=lambda path: path)
    prep = ProjectPreprocessor(config, None, rag,
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        before = prep._project_row(str(root.resolve()))["inventory_request_generation"]
        write = prep._write_retry

        def cleanup_before_write(operation, **kwargs):
            if operation.__name__ == "_register_tx":
                prep._mark_project_cleanup_pending(str(root.resolve()))
            return write(operation, **kwargs)

        monkeypatch.setattr(prep, "_write_retry", cleanup_before_write)
        result = prep.refresh(str(root))
        assert result["error_code"] == "project_cleanup_pending"
        row = prep._project_row(str(root.resolve()))
        assert row["status"] == "error" and row["paused"] == 1
        assert row["inventory_request_generation"] == before
    finally:
        prep.close()


def test_returning_checkout_rebuilds_real_lexical_index(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    root.mkdir()
    old = root / "old.py"
    old.write_text("def old():\n    return 1\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False,
                          "disable_llm_card_synthesis": True, "hot_queries_enabled": False,
                          "idle_diagnostics_enabled": False},
    }
    tools = RepositoryTools(config)
    rag = RAGStore(config)
    rag._embedding_retrieval_route = lambda *a, **k: None
    prep = ProjectPreprocessor(config, SimpleNamespace(repo_profile=lambda _: {}, repo_map=tools.repo_map),
                              rag, SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, tools)
    prep._yield = lambda: False
    prep._background_work_allowed = lambda: True
    key = str(root.resolve())

    def finish():
        for _ in range(100):
            row = prep._project_row(key)
            if row["status"] == "complete":
                return row
            prep._step(dict(row))
        raise AssertionError("inventory did not complete")

    try:
        prep.enabled = True
        assert prep.register(key)["success"]
        row = finish()
        workspace = row["workspace"]
        assert rag.indexed_lexical_paths(workspace=workspace, paths=["old.py"]) == {"old.py"}
        old.unlink()
        root.rmdir()
        purge = prep._purge_project_secondary_indexes

        def purge_then_restore(path, workspace):
            result = purge(path, workspace)
            root.mkdir()
            (root / "new.py").write_text("def new():\n    return 2\n", encoding="utf-8")
            return result

        monkeypatch.setattr(prep, "_purge_project_secondary_indexes", purge_then_restore)
        monkeypatch.setattr(prep, "_vacuum_derived_databases", lambda: None)
        assert prep.cleanup_deleted_projects()["pruned_count"] == 0
        assert prep._project_row(key)["status"] == "queued"
        finish()
        assert rag.indexed_lexical_paths(workspace=workspace, paths=["old.py", "new.py"]) == {"new.py"}
    finally:
        prep.close()
