import contextlib
import time
from types import SimpleNamespace

from local_ai_hub import preprocess_status
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_project_page import bounded_live_preprocessing_status, scope_live_preprocessing
from local_ai_hub.repo_tools import RepositoryTools


def test_deferred_live_queue_does_not_infer_work_from_registered_phases(tmp_path, monkeypatch):
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False},
    }
    pre = ProjectPreprocessor(
        config, None, None,
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None, RepositoryTools(config),
    )
    states = ("queued", "running", "waiting", "paused")
    roots = {state: str(tmp_path / state) for state in states}
    try:
        with contextlib.closing(pre._connect()) as con:
            now = time.time()
            for state, root in roots.items():
                con.execute(
                    """INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                       registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (root, state, state, "modules", 0, 0, now, now, now,
                     int(state == "paused"), 0, "test"),
                )
            con.commit()

        def forbidden(*_args, **_kwargs):
            raise AssertionError("bounded live status must not probe project filesystems")

        monkeypatch.setattr(preprocess_status, "project_directory_available", forbidden)
        monkeypatch.setattr(preprocess_status, "_project_git_identity", forbidden)
        # Activity is independently observed, not inferred from recorded status.
        monkeypatch.setattr(pre, "project_step_activity", lambda _roots: {
            "sampled_at": now,
            "projects": {roots["running"]: {"state": "executing", "phase": "modules"}},
        })

        code, result = bounded_live_preprocessing_status(pre, {}, deadline=time.monotonic() + 3)
        assert code == 200 and result["scope_complete"] is True
        rows = {row["root"]: row for row in result["projects"]}
        assert set(rows) == set(roots.values())
        for state, root in roots.items():
            assert rows[root]["root_available"] is None
            assert rows[root]["recorded_status"] == state
            assert rows[root]["recorded_phase"] == "modules"
        queue = result["queue_summary"]
        assert queue["recorded_status_counts"] == dict.fromkeys(states, 1)
        assert queue["registered_projects"] == 4
        assert queue["paused_projects"] == 1
        for key in ("queued_projects", "running_slots", "waiting_projects",
                    "error_projects", "waiting_indicator_projects"):
            assert queue[key] is None
        assert rows[roots["running"]]["step_activity"]["state"] == "executing"
        assert result["activity_snapshot"]["state"] == "observed"
        assert result["activity_snapshot"]["executing_projects"] == 1
    finally:
        pre.close()


def test_deferred_queue_does_not_count_unknown_activity_or_partial_registrations():
    deferred = {"root": "a", "status": "unavailable", "filesystem_identity_state": "deferred",
                "recorded_status": "private text", "step_activity": {"state": "unknown"}}

    def aggregate(*rows):
        return scope_live_preprocessing(
            {"success": True, "projects": list(rows), "activity_snapshot": {"state": "observed"}},
            {}, deadline=time.monotonic() + 2, authorized_projects=True,
        )

    result = aggregate(deferred)
    assert result["queue_summary"]["recorded_status_counts"] == {"unknown": 1}
    assert result["activity_snapshot"]["executing_projects"] is None
    assert result["activity_snapshot"]["reserved_projects"] is None
    for other in ({"root": "b", "status": "queued"},
                  {"root": "b", "status": "unknown", "status_read_complete": False}):
        queue = aggregate(deferred, other)["queue_summary"]
        assert queue["queued_projects"] is None
        assert "recorded_status_counts" not in queue
    assert aggregate()["queue_summary"]["queued_projects"] == 0
