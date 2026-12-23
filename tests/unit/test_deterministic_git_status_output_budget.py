from __future__ import annotations

import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub import process_utils
from local_ai_hub.deterministic_security import DeterministicSecurityMixin


def _engine():
    engine = SimpleNamespace(_root=lambda root: root)
    engine.git_status = DeterministicSecurityMixin.git_status.__get__(engine)
    return engine


def test_git_status_bounds_capture_and_returns_known_zero_for_complete_status(tmp_path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 0, stdout="## main...origin/main\n", stderr="")
    run = Mock(return_value=result)
    monkeypatch.setattr(process_utils, "run_hidden", run)

    response = _engine().git_status(str(tmp_path))

    assert response["success"] is True
    assert response["is_git"] is True
    assert response["status_complete"] is True
    assert response["modified_count"] == response["untracked_count"] == 0
    assert run.call_args.kwargs["timeout"] == 3.0
    assert run.call_args.kwargs["max_output_bytes"] == 1_000_000


def test_git_status_does_not_project_partial_inventory_as_complete(tmp_path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 0, stdout="## main\n?? partial.py\n", stderr="")
    result.stdout_truncated = True
    monkeypatch.setattr(process_utils, "run_hidden", Mock(return_value=result))

    response = _engine().git_status(str(tmp_path))

    assert response["success"] is False
    assert response["is_git"] is True
    assert response["status_complete"] is False
    assert response["error_code"] == "git_status_incomplete"
    assert response["retryable"] is False
    assert "modified_count" not in response


def test_git_status_separates_non_repository_from_other_git_failure(tmp_path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 128, stdout="", stderr="fatal: not a git repository")
    monkeypatch.setattr(process_utils, "run_hidden", Mock(return_value=result))

    response = _engine().git_status(str(tmp_path))

    assert response["success"] is True and response["is_git"] is False
    assert response["status_complete"] is True

    result.stderr = "fatal: unable to read index"
    response = _engine().git_status(str(tmp_path))
    assert response["success"] is False and response["is_git"] is None
    assert response["error_code"] == "git_status_failed"
