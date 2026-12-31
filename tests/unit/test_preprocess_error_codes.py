import errno
import sqlite3

import pytest

from local_ai_hub.preprocess_status import _preprocess_error_code, _project_recovery_action
from local_ai_hub.preprocess_write_actor import BatchRolledBackError, WriteOutcomeUnknown


@pytest.mark.parametrize(("error", "code"), [
    (PermissionError("private path"), "access_denied"),
    (FileNotFoundError("private path"), "file_not_found"),
    (TimeoutError("private endpoint"), "operation_timeout"),
    (OSError(errno.ENOSPC, "private path"), "storage_full"),
    (RuntimeError("private message"), None),
])
def test_preprocess_errors_are_classified_without_messages(error, code):
    assert _preprocess_error_code(error) == code


@pytest.mark.parametrize(("sqlite_code", "code"), [
    (sqlite3.SQLITE_FULL, "storage_full"),
    (sqlite3.SQLITE_BUSY, "storage_busy"),
    (sqlite3.SQLITE_LOCKED, "storage_busy"),
    (sqlite3.SQLITE_CORRUPT, "storage_corrupt"),
    (sqlite3.SQLITE_NOTADB, "storage_corrupt"),
])
def test_sqlite_errors_use_safe_codes(sqlite_code, code):
    error = sqlite3.OperationalError("private database path")
    error.sqlite_errorcode = sqlite_code
    assert _preprocess_error_code(error) == code


def test_explicit_error_code_and_unknown_outcome_take_precedence():
    error = PermissionError("private path")
    error.error_code = "rag_outcome_unknown"
    code = _preprocess_error_code(error)
    assert code == "rag_outcome_unknown"
    assert _project_recovery_action("error", True, code, 0, 0) == "inspect_unknown_outcome"


@pytest.mark.parametrize(("code", "detail", "action"), [
    ("backend_outcome_unknown", "outcome is unknown", "inspect_unknown_outcome"),
    ("backend_output_truncated", "output was truncated", "preprocess_resume"),
    ("backend_generation_failed", "no usable card", "preprocess_resume"),
    ("context_budget_exceeded", "context budget", "preprocess_resume"),
])
def test_project_failure_projection_exposes_safe_reason(tmp_path, code, detail, action):
    import json
    from types import SimpleNamespace
    from local_ai_hub.preprocess import ProjectPreprocessor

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
        prep._set_project(str(root), status="error", phase="project", paused=True,
                          last_error="private path and provider response",
                          stats_json=json.dumps({"last_error_code": code, "last_error_class": "RuntimeError"}))
        project = prep.status(root=str(root))["projects"][0]
        assert project["error_code"] == code and project["recovery_action"] == action
        assert detail in project["waiting_reason"] and detail in project["active_detail"]
        assert "private path" not in str(project)
        prep._set_project(str(root), phase="files")
        other_phase = prep.status(root=str(root))["projects"][0]
        assert detail not in other_phase["waiting_reason"]
    finally:
        prep.close()


@pytest.mark.parametrize(("scheduled", "action"), [(True, "wait_for_retry"), (False, "preprocess_refresh")])
def test_inventory_limit_replaces_stale_exception_and_reports_retry(tmp_path, scheduled, action):
    import json
    import time
    from types import SimpleNamespace
    from local_ai_hub.preprocess import ProjectPreprocessor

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
        prep._set_project(str(root), status="error" if scheduled else "waiting", phase="inventory",
                          paused=False, last_error="inventory_incomplete:oversized_file,time_limit,inventory_raw_scan_limit",
                          retry_after=time.time() + 300 if scheduled else 0,
                          stats_json=json.dumps({"last_error_class": "ProjectConfigError",
                                                 "last_error_code": "config_changed",
                                                 "last_error_at": time.time() - 1800}))
        project = prep.status(root=str(root))["projects"][0]
        assert project["error_code"] == "inventory_incomplete"
        assert project["error_class"] is None and project["error_age_seconds"] is None
        assert project["recovery_action"] == action
        assert ("automatic retry scheduled" in project["waiting_reason"]) is scheduled
        assert _project_recovery_action("error", False, "inventory_incomplete", 1, 0, 300) == "inspect_unknown_outcome"
    finally:
        prep.close()


def test_write_actor_preserves_storage_and_unknown_outcomes():
    wrapped = BatchRolledBackError("private path", cause_sqlite_code=sqlite3.SQLITE_FULL | (1 << 8))
    assert _preprocess_error_code(wrapped) == "storage_full"
    assert _preprocess_error_code(WriteOutcomeUnknown("private path")) == "write_outcome_unknown"


@pytest.mark.parametrize(("reason", "expected"), [
    ("invalid_config", "invalid_config"),
    ("private path / secret", None),
])
def test_project_config_error_uses_safe_code(reason, expected):
    from local_ai_hub.project_config import ProjectConfigError

    assert _preprocess_error_code(ProjectConfigError(reason)) == expected
