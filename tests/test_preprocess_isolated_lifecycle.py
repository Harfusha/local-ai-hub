from contextlib import closing
import os
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_registered_root_replaced_by_file_remains_visible_and_waiting(tmp_path, monkeypatch):
    now = [time.time()]
    monkeypatch.setattr("local_ai_hub.preprocess.time.time", lambda: now[0])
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
        # Advance past the bounded idle-maintenance interval before rechecking.
        now[0] += 301
        # A detached checkout must survive idle maintenance as well.
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET retry_after=0,next_check_at=0 WHERE root=?", (str(root.resolve()),))
        assert prep._cleanup_missing_projects_before_interval(time.time())
        missing = prep._project_row(str(root.resolve()))
        assert missing["status"] == "waiting" and missing["last_error"] == "project_root_missing"
        root.mkdir()
        now[0] += 301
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


@pytest.mark.parametrize("scope", ["project", "global", "global_watcher", "global_after_scoped"])
def test_paused_checkout_move_preserves_index_until_explicit_resume(tmp_path, scope):
    root, moved = tmp_path / "project", tmp_path / "moved"
    root.mkdir()
    (root / "example.py").write_text("value = 1\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False,
                          "disable_llm_card_synthesis": True, "hot_queries_enabled": False,
                          "idle_diagnostics_enabled": False},
    }
    tools = RepositoryTools(config)
    rag = RAGStore(config)
    rag._embedding_retrieval_route = lambda *args, **kwargs: None
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=tools.repo_map)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, services, rag, scheduler, None, tools)
    key = str(root.resolve())
    try:
        prep.enabled = True
        prep._yield = lambda: False
        prep._background_work_allowed = lambda: True
        assert prep.register(key)["success"]

        def finish():
            for _ in range(100):
                row = prep._project_row(key)
                if row["status"] == "complete":
                    return row
                prep._step(dict(row))
            raise AssertionError("project did not finish")

        def content_hash():
            with closing(prep._connect()) as con:
                return con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path='example.py'",
                                   (key,)).fetchone()[0]

        finish()
        original_hash = content_hash()
        assert prep.pause(key if scope in {"project", "global_after_scoped"} else None)["success"]
        paused = prep._project_row(key)
        root.rename(moved)
        with prep._db_maintenance_lock:
            result = prep._cleanup_deleted_projects_locked(prune_missing=False)
        assert result["pruned_count"] == 0
        assert prep._project_row(key)["paused"] == 1
        assert content_hash() == original_hash

        file = moved / "example.py"
        before = file.stat()
        file.write_text("value = 2\n", encoding="utf-8")
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
        moved.rename(root)
        with prep._db_maintenance_lock:
            prep._cleanup_deleted_projects_locked(prune_missing=False)
        restored = prep._project_row(key)
        assert restored["paused"] == 1
        assert restored["inventory_request_generation"] == paused["inventory_request_generation"]
        assert content_hash() == original_hash

        prep._watcher_active = scope in {"global_watcher", "global_after_scoped"}
        try:
            assert prep.resume(key if scope == "project" else None)["success"]
        finally:
            prep._watcher_active = False
        finish()
        assert content_hash() != original_hash
    finally:
        prep.close()


def test_startup_keeps_detached_roots_recoverable_without_replaying_unknown_work(tmp_path):
    roots = [tmp_path / name for name in ("active", "paused", "running", "registered")]
    for root in roots:
        root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False},
    }
    tools = RepositoryTools(config)
    rag = RAGStore(config)
    scheduler = SimpleNamespace(background_allowed=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, tools)
    try:
        prep.enabled = True
        for root in roots:
            assert prep.register(str(root))["success"]
        assert prep.pause(str(roots[1]))["success"]
        for root in roots:
            root.rename(root.with_name(root.name + "-moved"))
    finally:
        prep.close()

    # Simulate a crash after a running checkpoint, bypassing graceful close's
    # deliberate transition of running rows back to queued.
    import sqlite3
    with closing(sqlite3.connect(tmp_path / "state" / "preprocess.sqlite3")) as con, con:
        con.execute("UPDATE projects SET status='running' WHERE root=?", (str(roots[2]),))

    prep = ProjectPreprocessor(config, None, rag, scheduler, None, tools)
    try:
        prep.enabled = True
        active, paused, running, registered = [prep._project_row(str(root)) for root in roots]
        assert (active["status"], active["paused"], active["last_error"]) == ("waiting", 0, "project_root_missing")
        assert paused["paused"] == 1
        assert (running["status"], running["paused"], running["last_error"]) == ("error", 1, "checkpoint_outcome_unknown")
        for root in (roots[0], roots[1], roots[3]):
            root.with_name(root.name + "-moved").rename(root)
        # Explicit registration should not wait for the missing-root cooldown.
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET retry_after=9999999999,next_check_at=9999999999,force_refresh=0 WHERE root=?",
                        (str(roots[3]),))
        assert prep.register(str(roots[1]))["success"]
        assert prep._project_row(str(roots[1]))["paused"] == 1
        assert prep.register(str(roots[3]))["success"]
        registered = prep._project_row(str(roots[3]))
        assert (registered["status"], registered["phase"], registered["last_error"], registered["force_refresh"]) == ("queued", "inventory", None, 1)
        with prep._db_maintenance_lock:
            prep._cleanup_deleted_projects_locked(prune_missing=False)
        active, paused, running, registered = [prep._project_row(str(root)) for root in roots]
        assert (active["status"], active["phase"], active["paused"]) == ("queued", "inventory", 0)
        assert paused["paused"] == 1
        assert running["last_error"] == "checkpoint_outcome_unknown"
    finally:
        prep.close()
