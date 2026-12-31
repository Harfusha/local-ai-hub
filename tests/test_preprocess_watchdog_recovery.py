"""Verify filesystem recovery against temporary inventory and lexical stores."""

import hashlib
import os
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_watcher_rename_move_out_and_delete_preserve_unaffected_file(tmp_path, monkeypatch):
    pytest.importorskip("watchdog.observers")
    # Exercise a plain filesystem project without launching host Git probes.
    monkeypatch.setenv("PATH", str(tmp_path))
    root = tmp_path / "repo"
    root.mkdir()
    project = str(root.resolve())
    source = root / "old.py"
    renamed = root / "new.py"
    deleted = root / "deleted.py"
    retained = root / "retained.py"
    for path in (source, deleted, retained):
        path.write_text(f"def {path.stem}():\n    return 42\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "preprocessing": {
            "enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": True,
            "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False,
            "hot_queries_enabled": False,
        },
        "code_intelligence": {"preprocess_serena": False},
    }
    tools = RepositoryTools(config)
    rag = RAGStore(config)
    rag._embedding_retrieval_route = lambda *args, **kwargs: None
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=tools.repo_map)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, services, rag, scheduler, None, tools)
    worker = threading.Thread(target=prep._fs_watcher_loop, daemon=True)

    def wait_for(predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.05)
        pytest.fail(f"watcher timed out: {prep.recent_change_events(project, candidates)}")

    candidates = [p.name for p in (source, renamed, deleted, retained)]

    def verify(expected):
        for _ in range(100):
            row = prep._project_row(project)
            if row["status"] == "complete":
                break
            prep._step(dict(row))
        else:
            pytest.fail(f"index did not converge in phase {row['phase']}")
        with closing(prep._connect()) as con:
            refs = con.execute("SELECT path FROM file_refs WHERE root=?", (project,))
            assert {ref[0] for ref in refs} == expected
        assert rag.indexed_lexical_paths(workspace=row["workspace"], paths=candidates) == expected

    try:
        prep.enabled = True
        prep._yield = lambda: False
        prep._background_work_allowed = lambda: True
        assert prep.register(project)["success"]
        verify({"old.py", "deleted.py", "retained.py"})
        worker.start()
        wait_for(lambda: prep._watcher_covers(project))
        # Drain the observer attachment scan before testing incremental changes.
        verify({"old.py", "deleted.py", "retained.py"})
        # A sync client can replace content while retaining size and mtime.
        incremental = prep._step_incremental_inventory
        batches = []

        def observe_inventory(row, dirty_paths, **kwargs):
            applied = incremental(row, dirty_paths, **kwargs)
            if applied:
                batches.append(set(dirty_paths))
            return applied

        monkeypatch.setattr(prep, "_step_incremental_inventory", observe_inventory)
        before = source.stat()
        original = source.read_bytes()
        updated = original.replace(b"return 42", b"return 73")
        assert updated != original
        source.write_bytes(updated)
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert source.stat().st_size == before.st_size
        assert source.stat().st_mtime_ns == before.st_mtime_ns
        wait_for(lambda: source.name in prep.recent_change_events(project, candidates)
                 and prep._project_row(project)["status"] != "complete")
        verify({"old.py", "deleted.py", "retained.py"})
        assert any(source.name in batch for batch in batches)
        expected_hash = hashlib.sha256(updated).hexdigest()
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT content_hash, rag_hash FROM file_refs WHERE root=? AND path=?",
                (project, source.name),
            ).fetchone()
            assert tuple(row) == (expected_hash, expected_hash)
        with closing(rag._connect()) as con:
            chunks = con.execute(
                "SELECT text FROM chunks WHERE workspace=? AND path=?",
                (prep._project_row(project)["workspace"], source.name),
            ).fetchall()
            assert len(chunks) == 1
            assert chunks[0][0].splitlines() == updated.decode().splitlines()

        source.rename(renamed)
        wait_for(lambda: "new.py" in prep.recent_change_events(project, candidates)
                 and prep._project_row(project)["status"] != "complete")
        verify({"new.py", "deleted.py", "retained.py"})
        renamed.rename(tmp_path / "outside.py")
        wait_for(lambda: prep._project_row(project)["status"] != "complete")
        verify({"deleted.py", "retained.py"})
        deleted.unlink()
        wait_for(lambda: "deleted.py" in prep.recent_change_events(project, candidates)
                 and prep._project_row(project)["status"] != "complete")
        verify({"retained.py"})

        # A growing file still exists. Keep both stores until a later
        # notification allows the source to be reconciled safely.
        tools.max_file_bytes = 128
        ready = threading.Event()
        notify = prep.notify_path_changed

        def observed(path, **kwargs):
            accepted = notify(path, **kwargs)
            if accepted and Path(path) == retained:
                ready.set()
            return accepted

        monkeypatch.setattr(prep, "notify_path_changed", observed)
        original = retained.read_bytes()
        before = retained.stat()
        retained.write_bytes(b"x" * 129)
        assert ready.wait(10)
        assert not prep._step(dict(prep._project_row(project)))
        parked = prep._project_row(project)
        assert parked["last_error"] == "inventory_incomplete:oversized_file"
        assert not parked["retry_after"]
        with closing(prep._connect()) as con:
            ref = con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path=?",
                              (project, retained.name)).fetchone()
            assert ref[0] == hashlib.sha256(original).hexdigest()
        assert rag.indexed_lexical_paths(workspace=parked["workspace"], paths=candidates) == {retained.name}

        ready.clear()
        corrected = original.replace(b"return 42", b"return 97")
        assert corrected != original
        retained.write_bytes(corrected)
        os.utime(retained, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert ready.wait(10)
        verify({retained.name})
        with closing(rag._connect()) as con:
            chunks = con.execute("SELECT text FROM chunks WHERE workspace=? AND path=?",
                                 (parked["workspace"], retained.name)).fetchall()
            assert len(chunks) == 1
            assert chunks[0][0].splitlines() == corrected.decode().splitlines()
    finally:
        prep._stop.set()
        if worker.ident is not None:
            worker.join(timeout=5)
        prep.close()
        assert not worker.is_alive()
