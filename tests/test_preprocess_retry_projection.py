import json
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_status import _project_recovery_action


@pytest.mark.parametrize("invalid_retry", ["broken", float("inf"), -1])
def test_corrupt_retry_state_is_isolated_to_its_project(tmp_path, invalid_retry):
    roots = [tmp_path / "broken", tmp_path / "valid"]
    for root in roots:
        root.mkdir()
    prep = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
         "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}},
        None, SimpleNamespace(workspace_id=lambda root: str(root)),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    try:
        prep.enabled = True
        for root in roots:
            assert prep.register(str(root))["success"]
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET status='complete',phase='complete',paused=0,retry_after=?,stats_json='{}' WHERE root=?",
                        (invalid_retry, str(roots[0])))
            con.execute("UPDATE projects SET status='waiting',phase='code_index',paused=0,retry_after=?,"
                        "last_error='code_index_budget_limited',stats_json='{}' WHERE root=?",
                        (time.time() + 60, str(roots[1])))
            con.commit()
        prep._invalidate_status_cache()
        result = prep.status()
        json.dumps(result, allow_nan=False)
        projects = {p["root"]: p for p in result["projects"]}
        broken, valid = (projects[str(root)] for root in roots)
        assert broken["status"] == "error"
        assert broken["error_code"] == "project_retry_state_unreadable"
        assert broken["recovery_action"] == "inspect_unknown_outcome"
        assert broken["retry_after"] is None and broken["retry_in_seconds"] is None
        assert valid["recovery_action"] == "wait_for_retry"
        assert not prep._claim_project_step(str(roots[0]), "complete")
        assert not prep._claim_project_step(str(roots[1]), "code_index")
        with closing(prep._connect()) as con:
            row = con.execute("SELECT status,paused,retry_after FROM projects WHERE root=?",
                              (str(roots[0]),)).fetchone()
            assert tuple(row) == ("error", 1, invalid_retry)
    finally:
        prep.close()


@pytest.mark.parametrize("global_resume", [False, True])
def test_automatic_resume_preserves_damaged_retry_until_manual_rescan(tmp_path, global_resume):
    root = tmp_path / "project"
    root.mkdir()
    prep = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
         "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}},
        None, SimpleNamespace(workspace_id=lambda root: str(root)),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET status='error',phase='project',paused=1,"
                        "retry_after='broken',stats_json='{}' WHERE root=?", (str(root),))
            con.commit()
        assert prep.resume(str(root), source="battery")["error_code"] == "project_retry_state_unreadable"
        prep.battery_pause_marker.write_text("legacy battery pause", encoding="utf-8")
        prep.resume(source="battery")
        with closing(prep._connect()) as con:
            row = con.execute("SELECT status,paused,retry_after FROM projects WHERE root=?", (str(root),)).fetchone()
            assert tuple(row) == ("error", 1, "broken")
        if global_resume:
            prep.resume(source="manual")
        else:
            prep.resume(str(root), source="manual")
        with closing(prep._connect()) as con:
            row = con.execute("SELECT status,paused,phase,retry_after FROM projects WHERE root=?", (str(root),)).fetchone()
            assert tuple(row) == ("queued", 0, "inventory", 0)
    finally:
        prep.close()


def test_waiting_recovery_requires_a_scheduled_retry():
    assert _project_recovery_action("waiting", False, None, 0, 0, 123) == "wait_for_retry"
    assert _project_recovery_action("waiting", False, None, 0, 0, 0) is None
    assert _project_recovery_action("waiting", True, None, 0, 0, 123) is None
    assert _project_recovery_action("waiting", False, "backend_outcome_unknown", 0, 0, 123) == "inspect_unknown_outcome"


def test_status_exposes_scheduled_index_budget_retry(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.py").write_text("value = 1\n", encoding="utf-8")
    prep = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
         "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}},
        None, SimpleNamespace(workspace_id=lambda _root: "fixture"),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        with closing(prep._connect()) as con:
            con.execute(
                "UPDATE projects SET status='waiting',phase='code_index',paused=0,"
                "last_error='code_index_budget_limited',retry_after=?,stats_json=? WHERE root=?",
                (time.time() + 60, json.dumps({}), str(root)),
            )
            con.commit()
        prep._invalidate_status_cache()
        project = prep.status(root=str(root))["projects"][0]
        assert project["error_code"] == "code_index_budget_limited"
        assert project["recovery_action"] == "wait_for_retry"
        assert 0 < project["retry_in_seconds"] <= 60
    finally:
        prep.close()
