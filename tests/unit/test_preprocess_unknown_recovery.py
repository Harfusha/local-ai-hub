import concurrent.futures
from contextlib import closing
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_status import _project_recovery_action, derive_preprocess_status
from local_ai_hub.preprocess_write_actor import WriteOutcomeUnknown
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize(
    ("paused", "code", "expected"),
    [
        (True, None, "inspect_unknown_outcome"),
        (True, "", "inspect_unknown_outcome"),
        (True, "known_failure", "preprocess_resume"),
        (True, "rag_outcome_unknown", "inspect_unknown_outcome"),
        (False, None, "wait_for_retry"),
    ],
)
def test_error_recovery_requires_evidence_before_replay(paused, code, expected):
    assert _project_recovery_action("error", paused, code, 0, 0) == expected


def test_unreadable_project_checkpoint_resolves_to_inspect_without_replay(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False},
    }
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    root_key = str(root.resolve())
    try:
        assert prep.register(root_key)["success"]
        prep._set_project(
            root_key,
            status="error",
            phase="project",
            paused=1,
            stats_json="{malformed checkpoint",
        )

        snapshot = derive_preprocess_status(prep, root=root_key)
        project = next(item for item in snapshot["projects"] if item["root"] == root_key)

        assert project["error_code"] == "project_stats_unreadable"
        assert project["recovery_action"] == "inspect_unknown_outcome"
        assert project["paused"] is True
    finally:
        prep.close()


def test_unknown_actor_checkpoint_settles_before_resume_reinventory(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False},
    }
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    root_key = str(root.resolve())
    operation_started = threading.Event()
    release_operation = threading.Event()
    failure_state_called = threading.Event()
    failure_recorded = threading.Event()
    failure_thread = None
    try:
        assert prep.register(root_key)["success"]
        prep._set_project(root_key, status="running", phase="project")
        with closing(prep._connect()) as con:
            con.execute("CREATE TABLE synthetic_write_receipts (operation_id TEXT PRIMARY KEY)")
            con.commit()

        class TimeoutAfterStart(concurrent.futures.Future):
            def result(self, timeout=None):
                assert operation_started.wait(timeout=2)
                return super().result(timeout=timeout)

        def late_checkpoint(con):
            operation_started.set()
            assert release_operation.wait(timeout=3)
            con.execute(
                "UPDATE projects SET status='running',phase='project',stats_json=? WHERE root=?",
                ('{"late_checkpoint":true}', root_key),
            )
            con.execute(
                "INSERT INTO synthetic_write_receipts(operation_id) VALUES(?)",
                ("late-project-checkpoint",),
            )

        with monkeypatch.context() as patch:
            patch.setattr(concurrent.futures, "Future", TimeoutAfterStart)
            with pytest.raises(WriteOutcomeUnknown) as caught:
                prep._write_retry(late_checkpoint, actor_timeout=0, actor_priority=0)

        original_set_project = prep._set_project

        def observe_failure_state(path, **values):
            if values.get("paused") is True:
                failure_state_called.set()
            return original_set_project(path, **values)

        monkeypatch.setattr(prep, "_set_project", observe_failure_state)

        def record_failure():
            try:
                prep._record_project_step_failure(root_key, caught.value, 0.1)
            finally:
                failure_recorded.set()

        failure_thread = threading.Thread(target=record_failure)
        failure_thread.start()
        assert failure_state_called.wait(timeout=2)
        assert root_key in prep._unconfirmed_writes
        assert not failure_recorded.is_set()

        release_operation.set()
        assert failure_recorded.wait(timeout=2)
        failure_thread.join(timeout=2)
        assert not failure_thread.is_alive()
        failed = prep._project_row(root_key)
        assert failed["status"] == "error" and failed["paused"] == 1
        with closing(prep._connect()) as con:
            assert con.execute(
                "SELECT operation_id FROM synthetic_write_receipts"
            ).fetchone()[0] == "late-project-checkpoint"

        prior_inventory_generation = failed["inventory_request_generation"]
        resumed = prep.resume(root_key)
        assert resumed["success"]
        current = prep._project_row(root_key)
        assert current["status"] == "queued" and current["paused"] == 0
        assert current["phase"] == "inventory"
        assert current["inventory_request_generation"] == prior_inventory_generation + 1
        assert root_key not in prep._unconfirmed_writes
    finally:
        release_operation.set()
        if failure_thread is not None:
            failure_thread.join(timeout=2)
        prep.close()
