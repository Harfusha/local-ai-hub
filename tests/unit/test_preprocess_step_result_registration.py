import json
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError
from local_ai_hub.preprocess_write_actor import WriteOutcomeUnknown
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("outcome", ["retryable", "failure", "success", "unknown"])
@pytest.mark.parametrize("replace_registration", ["none", "before", "during", "writer"])
def test_step_result_belongs_to_executed_registration(tmp_path, monkeypatch, outcome, replace_registration):
    root = tmp_path / "project"
    root.mkdir()
    root_text = str(root)
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    prep = ProjectPreprocessor(config, services=SimpleNamespace(), rag=None,
                               scheduler=SimpleNamespace(), runtime=None, repo_tools=RepositoryTools(config))
    prep._background_work_allowed = lambda: True
    fields = ("workspace", "registered_at", "generation", "phase", "status", "paused", "last_error",
              "retry_after", "next_check_at", "stats_json", "updated_at")

    def checkpoint():
        row = prep._project_row(root_text)
        return {key: row[key] for key in fields}

    try:
        prep._init_db()
        now = time.time()
        with closing(prep._connect()) as con, con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at,"
                "inventory_completed_generation,inventory_request_generation,last_error,stats_json) "
                "VALUES(?,?,'queued','hash',1,?,?,1,1,'previous failure',?)",
                (root_text, "original", now, now, json.dumps({"consecutive_errors": 1})),
            )
        selected = dict(prep._project_row(root_text))
        replacement_state = []
        entered = []

        def replace():
            with closing(prep._connect()) as con, con:
                if replace_registration == "writer":
                    # All mutable checkpoint fields still match the old row.
                    con.execute("UPDATE projects SET registered_at=? WHERE root=?", (now + 1, root_text))
                else:
                    con.execute(
                        "UPDATE projects SET workspace='replacement',registered_at=?,generation=2,"
                        "status='queued',last_error='replacement failure',retry_after=0,next_check_at=12,"
                        "stats_json=?,updated_at=? WHERE root=?",
                        (now + 1, json.dumps({"consecutive_errors": 2, "owner": "replacement"}),
                         now + 1, root_text),
                    )
            replacement_state.append(checkpoint())

        if replace_registration == "before":
            replace()
        if replace_registration == "writer":
            original_write = prep._write_retry

            def delayed_write(operation, **kwargs):
                if not replacement_state:
                    replace()
                return original_write(operation, **kwargs)

            monkeypatch.setattr(prep, "_write_retry", delayed_write)

        def finish_old_step(_row):
            entered.append(True)
            if replace_registration == "during":
                replace()
            if outcome == "retryable":
                raise _RetryablePreprocessingError("old retry", retry_after_seconds=5, error_code="old_retry")
            if outcome == "unknown":
                raise WriteOutcomeUnknown("unknown write")
            if outcome == "failure":
                raise RuntimeError("old failure")
            return True

        monkeypatch.setattr(prep, "_step", finish_old_step)
        result = prep._run_project_step(selected)
        assert entered == ([] if replace_registration == "before" else [True])
        current = checkpoint()
        assert (root_text in prep._unconfirmed_writes) is (outcome == "unknown" and bool(entered))
        if replace_registration != "none":
            assert current == replacement_state[0]
        elif outcome == "unknown":
            assert current["paused"] == 1 and current["status"] == "error"
        elif outcome == "success":
            assert result is True and current["last_error"] is None
            assert "consecutive_errors" not in json.loads(current["stats_json"])
        elif outcome == "retryable":
            assert result is None and current["status"] == "waiting" and current["last_error"] == "old retry"
            assert current["retry_after"] > now
        else:
            assert result is None and "old failure" in current["last_error"]
    finally:
        prep.close()
