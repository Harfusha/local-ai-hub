from contextlib import closing
import threading
import time
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_registered_root_replaced_by_file_remains_visible_and_waiting(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False},
    }
    prep = ProjectPreprocessor(config, None, RAGStore(config),
                               SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        root.rmdir()
        root.write_text("temporarily replaced", encoding="utf-8")
        assert prep._cleanup_missing_projects_before_interval(time.time())
        row = prep._project_row(str(root.resolve()))
        assert row["status"] == "waiting"
        assert row["last_error"] == "project root is not a directory"
        assert row["next_check_at"] > 0
        root.unlink()
        # A detached checkout must survive idle maintenance as well.
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET retry_after=0,next_check_at=0 WHERE root=?", (str(root.resolve()),))
        assert prep._cleanup_missing_projects_before_interval(time.time())
        missing = prep._project_row(str(root.resolve()))
        assert missing["status"] == "waiting" and missing["last_error"] == "project_root_missing"
        root.mkdir()
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET retry_after=0,next_check_at=0 WHERE root=?", (str(root.resolve()),))
        assert prep._cleanup_missing_projects_before_interval(time.time())
        restored = prep._project_row(str(root.resolve()))
        assert (restored["status"], restored["phase"], restored["force_refresh"]) == ("queued", "inventory", 1)
        assert restored["inventory_request_generation"] > restored["inventory_completed_generation"]
        maintenance_lock = prep._db_maintenance_lock
        entering = threading.Event()
        results = []

        class ObservedLock:
            def __enter__(self):
                entering.set()
                maintenance_lock.acquire()

            def __exit__(self, *_args):
                maintenance_lock.release()

        prep._db_maintenance_lock = ObservedLock()
        try:
            with maintenance_lock:
                worker = threading.Thread(target=lambda: results.append(prep.pause(str(root))))
                worker.start()
                assert entering.wait(5)
                assert not results
            worker.join(5)
            assert not worker.is_alive()
            assert results[0]["success"]
        finally:
            prep._db_maintenance_lock = maintenance_lock
        paused = prep._project_row(str(root.resolve()))
        root.rmdir()
        root.write_text("temporarily replaced", encoding="utf-8")
        prep.cleanup_deleted_projects()
        after = prep._project_row(str(root.resolve()))
        assert after["paused"] == paused["paused"] == 1
        assert after["status"] == paused["status"]
        root.unlink()
        assert prep.cleanup_deleted_projects()["pruned_count"] == 0
        assert prep._project_row(str(root.resolve()))["paused"] == 1
    finally:
        prep.close()


def test_project_lifecycle_with_lexical_fallback(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False,
                          "disable_llm_card_synthesis": True, "hot_queries_enabled": False,
                          "idle_diagnostics_enabled": False},
    }
    tools = RepositoryTools(config)
    rag = RAGStore(config)
    # No model route is available in this fixture. Exercise real lexical storage.
    rag._embedding_retrieval_route = lambda *args, **kwargs: None
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=tools.repo_map)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, services, rag, scheduler, None, tools)
    try:
        prep.enabled = True
        prep._yield = lambda: False
        prep._background_work_allowed = lambda: True
        assert prep.register(str(root))["success"]
        prep.pause(str(root))
        prep.resume(str(root))
        phases = []
        for _ in range(100):
            row = prep._project_row(str(root.resolve()))
            phases.append(row["phase"])
            if row["status"] == "complete":
                break
            prep._step(dict(row))
        else:
            raise AssertionError(f"preprocessing did not complete: {phases}")
        assert {"inventory", "hash", "lexical", "rag", "project", "diagnostics"} <= set(phases)
        workspace = row["workspace"]
        assert rag.indexed_lexical_paths(workspace=workspace, paths=["example.py"]) == {"example.py"}
        assert not rag.indexed_paths(workspace=workspace, paths=["example.py"])
        coverage = rag.workspace_stats([workspace], include_vector_coverage=True)[workspace]
        assert coverage["chunks"] > 0 and coverage["vector_chunks"] == 0
        assert coverage["fully_indexed"] is False
        with closing(prep._connect()) as con:
            ref = con.execute("SELECT content_hash,rag_hash FROM file_refs WHERE root=? AND path='example.py'",
                              (str(root.resolve()),)).fetchone()
        assert ref[0] and ref[0] == ref[1]
        (root / "example.py").write_text("def answer():\n    return 43\n", encoding="utf-8")
        assert prep.request_project_inventory(str(root))
        assert prep._project_row(str(root.resolve()))["inventory_request_generation"] > 0
        for _ in range(100):
            row = prep._project_row(str(root.resolve()))
            if row["status"] == "complete":
                break
            prep._step(dict(row))
        else:
            raise AssertionError("requested reindex did not complete")
        with closing(prep._connect()) as con:
            refreshed = con.execute("SELECT content_hash,rag_hash FROM file_refs WHERE root=? AND path='example.py'",
                                    (str(root.resolve()),)).fetchone()
        assert refreshed[0] == refreshed[1] and refreshed[0] != ref[0]
        assert row["inventory_completed_generation"] == row["inventory_request_generation"]

        # A temporarily replaced root stays registered and can be reindexed.
        moved = tmp_path / "temporarily-moved"
        root.rename(moved)
        root.write_text("temporarily unavailable", encoding="utf-8")
        assert prep.cleanup_deleted_projects()["pruned_count"] == 0
        assert prep._project_row(str(root.resolve()))["status"] == "waiting"
        root.unlink()
        moved.rename(root)
        (root / "example.py").write_text("def answer():\n    return 45\n", encoding="utf-8")
        # Simulate the root-access retry becoming due, without a manual refresh.
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET retry_after=0,next_check_at=0 WHERE root=?", (str(root.resolve()),))
        assert prep._cleanup_missing_projects_before_interval(time.time())
        queued = prep._project_row(str(root.resolve()))
        assert queued["status"] == "queued" and queued["phase"] == "inventory"
        for _ in range(100):
            row = prep._project_row(str(root.resolve()))
            if row["status"] == "complete":
                break
            prep._step(dict(row))
        else:
            raise AssertionError("restored project did not complete")
        with closing(prep._connect()) as con:
            restored_ref = con.execute("SELECT content_hash,rag_hash FROM file_refs WHERE root=? AND path='example.py'",
                                       (str(root.resolve()),)).fetchone()
        assert restored_ref[0] == restored_ref[1] and restored_ref[0] != refreshed[0]
        assert rag.indexed_lexical_paths(workspace=workspace, paths=["example.py"]) == {"example.py"}

        # Delete only the file and directory created by this fixture.
        (root / "example.py").unlink()
        root.rmdir()
        cleanup = prep.cleanup_deleted_projects()
        assert cleanup["success"] and str(root.resolve()) in cleanup["pruned_projects"]
        assert prep._project_row(str(root.resolve())) is None
        assert not rag.indexed_lexical_paths(workspace=workspace, paths=["example.py"])

        root.mkdir()
        (root / "example.py").write_text("def answer():\n    return 44\n", encoding="utf-8")
        assert prep.register(str(root))["success"]
        for _ in range(100):
            recreated = prep._project_row(str(root.resolve()))
            if recreated["status"] == "complete":
                break
            prep._step(dict(recreated))
        else:
            raise AssertionError("recreated project did not complete")
        assert rag.indexed_lexical_paths(workspace=recreated["workspace"], paths=["example.py"]) == {"example.py"}
        with closing(prep._connect()) as con:
            new_ref = con.execute("SELECT content_hash,rag_hash FROM file_refs WHERE root=? AND path='example.py'",
                                  (str(root.resolve()),)).fetchone()
        assert new_ref[0] == new_ref[1] and new_ref[0] != refreshed[0]
    finally:
        prep.close()
