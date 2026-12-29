"""OS directory moves must invalidate already queried lexical results."""
import threading
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_directory_rename_replaces_nested_paths_in_warm_search(tmp_path):
    pytest.importorskip("watchdog.observers")
    project = tmp_path / "project"
    original = project / "orders"
    (original / "nested").mkdir(parents=True)
    queries = {"rules.py": "copperfalcon", "nested/taxes.py": "violetbadger"}
    for path, token in queries.items():
        (original / path).write_text(f"def {token}():\n    return True\n", encoding="utf-8")
    (project / "stable.py").write_text("def silverrobin():\n    return True\n", encoding="utf-8")
    root = str(project.resolve())
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": True, "watcher_refresh_seconds": 1,
                          "disable_llm_card_synthesis": True, "hot_queries_enabled": False,
                          "idle_diagnostics_enabled": False},
        "code_intelligence": {"preprocess_serena": False},
    }
    tools = RepositoryTools(config)
    rag = RAGStore(config)
    rag._embedding_retrieval_route = lambda *args, **kwargs: None
    services = SimpleNamespace(repo_profile=lambda _: {"validation_commands": []}, repo_map=tools.repo_map)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, services, rag, scheduler, None, tools)
    worker = threading.Thread(target=prep._fs_watcher_loop, daemon=True)

    def wait_for(predicate, message):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        pytest.fail(message)

    def finish_index():
        for _ in range(100):
            row = dict(prep._project_row(root))
            if (row["status"] == "complete"
                    and row["inventory_completed_generation"] >= row["inventory_request_generation"]):
                return row
            prep._step(row)
        pytest.fail(f"preprocessing did not converge in {row['phase']}")

    def check_paths(workspace, folder):
        expected = {f"{folder}/{path}": token for path, token in queries.items()}
        expected["stable.py"] = "silverrobin"
        candidates = [f"{base}/{path}" for base in ("orders", "billing") for path in queries]
        with closing(prep._connect()) as con:
            refs = {item[0] for item in con.execute("SELECT path FROM file_refs WHERE root=?", (root,))}
        assert refs == set(expected)
        assert rag.indexed_lexical_paths(
            workspace=workspace, paths=[*candidates, "stable.py"]
        ) == set(expected)
        for path, token in expected.items():
            found = rag.search(token, workspace=workspace, lexical_only=True, use_reranker=False)
            assert found["success"], found
            assert {item["path"] for item in found["results"]} == {path}

    try:
        prep.enabled = True
        prep._yield = lambda: False
        prep._background_work_allowed = lambda: True
        assert prep.register(root)["success"]
        finish_index()
        worker.start()
        wait_for(lambda: prep._watcher_covers(root), "OS watch did not attach")
        before = finish_index()
        check_paths(before["workspace"], "orders")
        original.rename(project / "billing")
        wait_for(lambda: prep._project_row(root)["inventory_request_generation"]
                 > before["inventory_request_generation"], "OS watcher missed directory move")
        after = finish_index()
        assert after["workspace"] == before["workspace"]
        check_paths(after["workspace"], "billing")
    finally:
        prep._stop.set()
        if worker.ident is not None:
            worker.join(timeout=5)
        prep.close()
    assert not worker.is_alive()
