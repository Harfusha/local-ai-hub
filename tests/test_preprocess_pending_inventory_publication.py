import contextlib
import hashlib
import time
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_new_inventory_request_preserves_hash_publication(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "example.py"
    source.write_bytes(b"new content\n")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    pre = ProjectPreprocessor(config, None, None,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    try:
        now = time.time()
        with contextlib.closing(pre._connect()) as con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                inventory_request_generation,inventory_completed_generation)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "ws", "waiting", "hash", 1, 0, now, now, 0, 0, 0, "test", 3, 3))
            con.execute("""INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,generation,updated_at)
                VALUES(?,?,?,?,?,?,?,?)""", (str(root), source.name, "old", 1, 1, 1, 1, now))
            con.commit()
        assert pre.request_project_inventory(str(root), content_recheck=True)
        row = dict(pre._project_row(str(root)))
        assert row["phase"] == "hash" and row["status"] == "queued"
        assert row["inventory_request_generation"] == 4
        assert row["inventory_completed_generation"] == 3
        assert row["inventory_content_recheck_generation"] == 4

        # The scheduler must dispatch the old snapshot, despite the pending request.
        with monkeypatch.context() as patch:
            patch.setattr(pre, "_background_work_allowed", lambda: True)
            patch.setattr(pre, "_dirty_paths_pending", lambda _root: False)
            patch.setattr(pre, "_defer_missing_project_root", lambda _root: False)
            patch.setattr(pre, "_yield", lambda: False)
            patch.setattr(pre, "_claim_project_step", lambda *_args: True)
            patch.setattr(pre, "_step_hash", lambda _row: True)
            assert pre._step(row)
        assert pre._step_hash(row)
        with contextlib.closing(pre._read_connection()) as con:
            ref = con.execute("SELECT content_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                              (str(root), source.name)).fetchone()
            assert ref[0] == hashlib.sha256(source.read_bytes()).hexdigest() and ref[1] == 0
        assert pre._step_hash(row)
        assert pre._project_row(str(root))["phase"] == "code_index"
        # A stale worker must not skip the remaining publication phases.
        row["phase"] = "files"
        with monkeypatch.context() as patch:
            patch.setattr(pre, "_background_work_allowed", lambda: True)
            assert not pre._step(row)
            assert pre._project_row(str(root))["phase"] == "code_index"
            # Simulate the durable transition after RAG, then dispatch the newer request.
            with contextlib.closing(pre._connect()) as con:
                con.execute("UPDATE projects SET phase='files',status='queued' WHERE root=?", (str(root),))
                con.commit()
            assert pre._step(row)
        assert pre._project_row(str(root))["phase"] == "inventory"
    finally:
        pre.close()
