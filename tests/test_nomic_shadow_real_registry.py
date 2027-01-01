import contextlib
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from local_ai_hub import nomic_candidate_execution
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("replace", [False, True])
def test_shadow_distinguishes_inventory_request_from_registration(tmp_path, replace):
    root_path = tmp_path / "project"
    root_path.mkdir()
    root = str(root_path)
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False},
    }
    pre = ProjectPreprocessor(
        config, None, None,
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None, RepositoryTools(config),
    )
    fixture = api.ShadowServiceTests()
    service = fixture._service(
        {"status": "verified", "count": 0, "receipts": []}, roots=(root,),
    )
    service.preprocessor = pre
    now = time.time()
    try:
        with contextlib.closing(pre._connect()) as con, con:
            con.execute(
                """INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                   registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source,
                   inventory_request_generation,inventory_completed_generation,stats_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (root, api.WORKSPACE, "running", "modules", 1, 0,
                 now, now, 0, 0, 0, "test", 1, 1, "{}"),
            )

        def route(owner, callback, *, wait_timeout, require_current_owner):
            assert require_current_owner
            assert pre.request_project_inventory(root)
            if replace:
                with contextlib.closing(pre._connect()) as con, con:
                    con.execute("UPDATE projects SET registered_at=? WHERE root=?", (now + 1, root))
            return callback(threading.Event())

        service._run_embedding_route = route
        with patch.object(
            nomic_candidate_execution, "run_nomic_shadow_index_candidate",
            return_value={"success": False, "terminal": True, "retryable": False,
                          "error_code": "fixture_candidate_called"},
        ) as run:
            result = fixture._call(service)
        current = dict(pre._project_row(root))
        assert current["inventory_request_generation"] == 2
        if replace:
            run.assert_not_called()
            assert result["error_code"] == "nomic_shadow_workspace_roster_changed"
            assert result["operation_not_started"] is True
            assert result["request_not_sent"] is True
            assert result["activation_allowed"] is False
        else:
            run.assert_called_once()
            assert current["registered_at"] == now
            assert result["error_code"] == "fixture_candidate_called"
    finally:
        pre.close()
