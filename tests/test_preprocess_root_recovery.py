import json
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_status import _project_recovery_action


@pytest.mark.parametrize("code", [
    "project_root_missing", "preprocess_root_volume_unavailable", "preprocess_root_inaccessible",
])
def test_root_errors_explain_recovery_even_with_a_retry_scheduled(code):
    assert _project_recovery_action("waiting", False, code, 0, 0, time.time() + 60) == "restore_project_access"


def test_root_access_failure_is_visible_in_project_status(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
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
                "UPDATE projects SET status='waiting',last_error=?,retry_after=?,stats_json=? WHERE root=?",
                ("private diagnostic", time.time() + 60,
                 json.dumps({"last_error_code": "preprocess_root_inaccessible", "last_error_class": "PermissionError"}),
                 str(root)),
            )
            con.commit()
        prep._invalidate_status_cache()
        project = prep.status(root=str(root))["projects"][0]
        assert project["error_code"] == "preprocess_root_inaccessible"
        assert project["error_class"] == "PermissionError"
        assert project["recovery_action"] == "restore_project_access"
        assert "private diagnostic" not in json.dumps(project)
    finally:
        prep.close()
