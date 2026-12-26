import json
import time
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_status import _project_recovery_action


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
