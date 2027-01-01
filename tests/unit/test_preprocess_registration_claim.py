import contextlib
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_stale_step_cannot_pause_replacement_registration(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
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
                inventory_request_generation,inventory_completed_generation,stats_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "old-workspace", "queued", "hash", 1, 0, now, now, 0, 0, 0, "test", 1, 1, "{}"))
            con.commit()
        selected = dict(pre._project_row(str(root)))
        original_write = pre._write_retry
        replacement = []

        def write_after_replacement(operation, **kwargs):
            def replace_then_claim(con):
                # The scheduler's preliminary read has finished. The writer now
                # sees a new registration at the same root and in the same phase.
                con.execute("""UPDATE projects SET workspace=?,registered_at=?,stats_json=?
                    WHERE root=?""", ("new-workspace", now + 1, "{broken", str(root)))
                replacement.append(dict(con.execute("SELECT * FROM projects WHERE root=?", (str(root),)).fetchone()))
                return operation(con)

            return original_write(replace_then_claim, **kwargs)

        monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(pre, "_dirty_paths_pending", lambda _root: False)
        monkeypatch.setattr(pre, "_defer_missing_project_root", lambda _root: False)
        monkeypatch.setattr(pre, "_yield", lambda: False)
        monkeypatch.setattr(pre, "_step_hash", lambda _row: pytest.fail("stale step dispatched"))
        monkeypatch.setattr(pre, "_write_retry", write_after_replacement)
        assert pre._step(selected) is False
        assert len(replacement) == 1
        assert dict(pre._project_row(str(root))) == replacement[0]
        assert replacement[0]["paused"] == 0
        assert replacement[0]["stats_json"] == "{broken"
    finally:
        pre.close()
