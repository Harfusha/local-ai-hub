import threading
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_real_watcher_queues_and_reindexes_changed_source(tmp_path):
    pytest.importorskip("watchdog.observers")
    root = tmp_path / "project"
    root.mkdir()
    source = root / "example.py"
    source.write_text("def answer():\n    return 42\n", encoding="utf-8")
    root = str(root.resolve())
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": True, "watcher_refresh_seconds": 1,
                          "disable_llm_card_synthesis": True, "hot_queries_enabled": False,
                          "idle_diagnostics_enabled": False},
    }
    tools = RepositoryTools(config)
    rag = RAGStore(config)
    rag._embedding_retrieval_route = lambda *args, **kwargs: None
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=tools.repo_map)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, services, rag, scheduler, None, tools)
    worker = None

    def finish_index():
        for _ in range(100):
            row = prep._project_row(root)
            if row["status"] == "complete":
                return row
            prep._step(dict(row))
        raise AssertionError("index did not complete")

    def content_hash():
        with closing(prep._connect()) as con:
            return con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path='example.py'",
                               (root,)).fetchone()[0]

    def wait_for(predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        raise AssertionError("watcher did not report the expected event")

    try:
        prep.enabled = True
        prep._yield = lambda: False
        prep._background_work_allowed = lambda: True
        assert prep.register(root)["success"]
        finish_index()
        original = content_hash()
        worker = threading.Thread(target=prep._fs_watcher_loop, daemon=True)
        worker.start()
        wait_for(lambda: prep._watcher_covers(root))
        source.write_text("def answer():\n    return 43\n", encoding="utf-8")
        wait_for(lambda: bool(prep.recent_change_events(root, ["example.py"])))
        wait_for(lambda: prep._project_row(root)["status"] != "complete")
        row = finish_index()
        assert content_hash() != original
        workspace = row["workspace"]
        renamed = source.with_name("renamed.py")
        source.rename(renamed)
        wait_for(lambda: "renamed.py" in prep.recent_change_events(root, ["renamed.py"])
                 and prep._project_row(root)["status"] != "complete")
        finish_index()
        assert rag.indexed_lexical_paths(workspace=workspace, paths=["example.py", "renamed.py"]) == {"renamed.py"}
        renamed.unlink()
        wait_for(lambda: prep.recent_change_events(root, ["renamed.py"]).get("renamed.py", {}).get("event") == "deleted"
                 and prep._project_row(root)["status"] != "complete")
        finish_index()
        assert not rag.indexed_lexical_paths(workspace=workspace, paths=["example.py", "renamed.py"])
        prep._stop.set()
        worker.join(timeout=5)
        assert not worker.is_alive()
    finally:
        prep._stop.set()
        if worker is not None:
            worker.join(timeout=5)
        prep.close()


def test_real_watcher_reconciles_overlapping_directory_moves_during_inventory(tmp_path):
    pytest.importorskip("watchdog.observers")
    root = tmp_path / "project"
    original = root / "src"
    original.mkdir(parents=True)
    (original / "nested.py").write_text("def latest_rule():\n    return True\n", encoding="utf-8")
    root_text = str(root.resolve())
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": True, "watcher_refresh_seconds": 1,
                          "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False},
        "features": {"rag": False, "call_graph": False},
        "code_intelligence": {"preprocess_serena": False},
    }
    tools = RepositoryTools(config)
    prep = ProjectPreprocessor(
        config,
        SimpleNamespace(repo_profile=lambda _root: {"validation_commands": []}, repo_map=tools.repo_map),
        SimpleNamespace(workspace_id=lambda _root: "fixture-workspace"),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None,
        tools,
    )
    watcher = None
    inventory_captured = threading.Event()
    allow_inventory_to_finish = threading.Event()
    inventory_delayed = False
    original_inventory = tools.file_inventory

    def wait_for(predicate, message):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        raise AssertionError(message)

    def current_row():
        return dict(prep._project_row(root_text))

    def wait_complete():
        for _ in range(60):
            row = current_row()
            if (row["status"] == "complete"
                    and row["inventory_completed_generation"] >= row["inventory_request_generation"]):
                return row
            assert prep._step(row), (row["phase"], row["status"])
        raise AssertionError(f"inventory did not converge: {current_row()}")

    def delayed_inventory(*args, **kwargs):
        nonlocal inventory_delayed
        snapshot = original_inventory(*args, **kwargs)
        if not inventory_delayed:
            inventory_delayed = True
            inventory_captured.set()
            if not allow_inventory_to_finish.wait(10):
                raise TimeoutError("synthetic inventory barrier was not released")
        return snapshot

    try:
        prep.enabled = True
        prep._yield = lambda: False
        prep._background_work_allowed = lambda: True
        assert prep.register(root_text)["success"]
        wait_complete()

        watcher = threading.Thread(target=prep._fs_watcher_loop, daemon=True)
        watcher.start()
        wait_for(lambda: prep._watcher_covers(root_text), "filesystem watcher did not attach")
        wait_complete()  # reconcile inventory requested when the OS watch attached

        requested = int(current_row()["inventory_request_generation"])
        assert prep.request_project_inventory(root_text)
        row = current_row()
        tools.file_inventory = delayed_inventory
        step_result = []
        step_error = []

        def run_inventory_step():
            try:
                step_result.append(prep._step(row))
            except BaseException as exc:
                step_error.append(exc)

        inventory_worker = threading.Thread(target=run_inventory_step)
        inventory_worker.start()
        assert inventory_captured.wait(10), "inventory snapshot was not captured"

        moved = root / "moved"
        latest = root / "latest"
        original.rename(moved)
        wait_for(
            lambda: int(current_row()["inventory_request_generation"]) > requested,
            "OS watcher did not queue first directory move",
        )
        after_first_move = int(current_row()["inventory_request_generation"])
        moved.rename(latest)
        wait_for(
            lambda: int(current_row()["inventory_request_generation"]) > after_first_move,
            "OS watcher did not queue second directory move",
        )

        allow_inventory_to_finish.set()
        inventory_worker.join(timeout=10)
        assert not inventory_worker.is_alive(), "inventory step did not finish"
        assert not step_error, step_error
        assert step_result == [True]
        completed = wait_complete()
        assert completed["inventory_completed_generation"] >= requested + 2
        with closing(prep._connect()) as con:
            paths = {str(row[0]) for row in con.execute(
                "SELECT path FROM file_refs WHERE root=?", (str(root.resolve()),)
            )}
        assert "latest/nested.py" in paths
        assert not {"src/nested.py", "moved/nested.py"}.intersection(paths)
    finally:
        allow_inventory_to_finish.set()
        prep._stop.set()
        if watcher is not None:
            watcher.join(timeout=5)
        prep.close()
