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
    result = subprocess.CompletedProcess(["git"], 0, stdout=b"## main...origin/main\0", stderr=b"")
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


def test_git_status_timeout_does_not_claim_root_is_not_git(tmp_path, monkeypatch):
    monkeypatch.setattr(process_utils, "run_hidden", Mock(side_effect=subprocess.TimeoutExpired("git", 3)))

    response = _engine().git_status(str(tmp_path))

    assert response["success"] is False
    assert response["is_git"] is None
    assert response["status_complete"] is False
    assert response["error_code"] == "git_status_timeout"
    assert response["timed_out"] is True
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


def test_real_git_status_preserves_renamed_and_unicode_paths(tmp_path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "old name.py").write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "other.py").write_text("value = 2\n", encoding="utf-8")
    git("add", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
    git("mv", "old name.py", "nové jméno.py")
    (tmp_path / "other.py").write_text("value = 3\n", encoding="utf-8")
    (tmp_path / ".hidden").write_text("new\n", encoding="utf-8")
    result = _engine().git_status(str(tmp_path))
    assert result["success"] and result["status_complete"]
    assert result["staged"] == ["nové jméno.py"]
    assert result["renames"] == [{"from": "old name.py", "to": "nové jméno.py", "kind": "rename"}]
    assert result["modified"] == ["other.py"] and result["untracked"] == [".hidden"]
    from local_ai_hub.repo_tools import RepositoryTools
    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    snapshot = tools.git_status(str(tmp_path))
    assert snapshot["success"]
    assert {"old name.py", "nové jméno.py"} <= set(snapshot["changed_paths"])
    assert {"old name.py", "nové jméno.py"} <= set(snapshot["staged_paths"])
    assert snapshot["renames"] == [{"from": "old name.py", "to": "nové jméno.py"}]
