import contextlib
import time
from types import SimpleNamespace

from local_ai_hub import preprocess_rag_routes, preprocess_status
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_project_page import bounded_live_preprocessing_status, preprocessing_projects_page
from local_ai_hub.repo_tools import RepositoryTools


def test_live_status_defers_slow_filesystem_identity(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    pre = ProjectPreprocessor(config, None, None,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    calls = []

    def slow_identity(path):
        calls.append(path)
        time.sleep(1.1)
        return path, False

    monkeypatch.setattr(preprocess_status, "_project_git_identity", slow_identity)
    try:
        with contextlib.closing(pre._connect()) as con:
            now = time.time()
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(root), "workspace", "running", "modules", 0, 0, now, now, now, 0, 0, "test"))
            con.commit()
        def forbidden(*_args, **_kwargs):
            raise AssertionError("live status must not open external indexes or verify routes")

        with monkeypatch.context() as light:
            light.setattr(preprocess_status, "_index_file_count_snapshot", forbidden)
            light.setattr(preprocess_rag_routes, "structural_rag_request_statuses", forbidden)
            code, result = bounded_live_preprocessing_status(pre, {}, deadline=time.monotonic() + 1)
        assert code == 200 and calls == []
        row = result["projects"][0]
        assert row["filesystem_identity_state"] == "deferred"
        assert row["recovery_action"] is None
        assert row["active_detail"] == row["waiting_reason"] == "Project folder check deferred"
        assert row["overall_progress_pct"] is None
        assert row["recorded_status"] == "running"
        assert row["recorded_phase"] == "modules"
        assert row["recorded_overall_progress_pct"] > 0
        assert row["recorded_phase_progress_pct"] > 0
        assert row["root_available"] is None and row["is_worktree"] is None
        assert row["content_ready"] is False
        assert row["code_index_files"] is None
        assert row["deterministic_files"] is None
        assert row["rag_route_request"] == {"recorded_status": "unknown"}
        assert row["status"] != "complete"
        # Explicit page requests retain the full identity probe.
        code, _ = preprocessing_projects_page(pre, config={}, offset=0, limit=8, revision=None)
        assert code == 200 and calls == [str(root)]
    finally:
        pre.close()
