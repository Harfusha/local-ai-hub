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
        prep._stop.set()
        worker.join(timeout=5)
        assert not worker.is_alive()
        finish_index()
        assert content_hash() != original
    finally:
        prep._stop.set()
        if worker is not None:
            worker.join(timeout=5)
        prep.close()
