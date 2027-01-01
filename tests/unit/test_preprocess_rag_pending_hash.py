from contextlib import closing
from types import SimpleNamespace
import time
from unittest.mock import Mock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("change", [
    "current", "generation", "paused", "pause_before_write", "retry_before_write",
    "hash_finished", "watcher", "replaced",
])
def test_rag_waits_for_hash_without_changing_stale_registration(tmp_path, change):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    rag = SimpleNamespace(index_paths_step=Mock(side_effect=AssertionError("unexpected RAG indexing")))
    prep = ProjectPreprocessor(
        config, services=Mock(), rag=rag, scheduler=Mock(), runtime=Mock(),
        repo_tools=RepositoryTools(config),
    )
    prep._yield = lambda: False
    try:
        prep._init_db()
        with closing(prep._connect()) as con, con:
            now = time.time()
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,paused,"
                "generation,inventory_completed_generation,inventory_request_generation) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (str(root), "workspace", "queued", "rag", now, now, 0, 1, 1, 2),
            )
            con.executemany(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                [(str(root), "pending.py", "b" * 64, 1, 1, 1, 1, 0),
                 (str(root), "ready.py", "a" * 64, 1, 1, 0, 0, 0)],
            )
        snapshot = dict(prep._project_row(str(root)))
        with closing(prep._connect()) as con, con:
            if change == "generation":
                con.execute("UPDATE projects SET generation=generation+1 WHERE root=?", (str(root),))
            elif change == "paused":
                con.execute("UPDATE projects SET paused=1 WHERE root=?", (str(root),))
        before_write = {
            "pause_before_write": "UPDATE projects SET paused=1",
            "retry_before_write": "UPDATE projects SET retry_after=1e12",
            "hash_finished": "UPDATE file_refs SET needs_hash=0",
            "watcher": "UPDATE projects SET inventory_request_generation=3",
            "replaced": "UPDATE projects SET registered_at=registered_at+10",
        }
        original = prep._write_retry

        def race(operation, **kwargs):
            with closing(prep._connect()) as con, con:
                con.execute(before_write[change])
            return original(operation, **kwargs)

        if change in before_write:
            prep._write_retry = race
        redirect = change in {"current", "watcher"}
        assert prep._step_rag(snapshot) is redirect
        current = dict(prep._project_row(str(root)))
        assert current["phase"] == ("hash" if redirect else "rag")
        assert current["inventory_request_generation"] == (3 if change == "watcher" else 2)
        assert current["inventory_completed_generation"] == 1
        if change == "generation":
            assert current["generation"] == snapshot["generation"] + 1
        if change in {"paused", "pause_before_write"}:
            assert current["paused"] == 1
        rag.index_paths_step.assert_not_called()
    finally:
        prep.close()
