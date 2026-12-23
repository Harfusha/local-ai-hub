from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from local_ai_hub import service_repository
from local_ai_hub.service_repository import ServiceRepositoryMixin


@pytest.mark.parametrize(
    ("status_stdout", "truncated", "expected_count", "expected_complete"),
    [
        ("", False, 0, True),
        ("?? partial.py\n", True, None, False),
    ],
)
def test_repo_briefing_bounds_git_output_and_distinguishes_unknown_status(
    tmp_path, monkeypatch, status_stdout, truncated, expected_count, expected_complete,
):
    calls = []

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[1:3] == ["branch", "--show-current"]:
            stdout = "main\n"
        elif argv[1:3] == ["status", "--porcelain"]:
            stdout = status_stdout
        else:
            stdout = "abc123 initial commit\n"
        result = subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")
        result.stdout_truncated = truncated if argv[1:3] == ["status", "--porcelain"] else False
        return result

    monkeypatch.setattr(service_repository, "run_hidden", run_hidden)
    service = SimpleNamespace(preprocessor=None, task_store=None)
    briefing = ServiceRepositoryMixin.repo_briefing(service, str(tmp_path))

    assert briefing["success"] is True
    assert briefing["git"]["dirty_files"] == expected_count
    assert briefing["git"]["status_complete"] is expected_complete
    assert ("dirty count unknown" in briefing["markdown_card"]) is (not expected_complete)
    assert len(calls) == 3
    status_call = next((argv, kwargs) for argv, kwargs in calls if argv[1:3] == ["status", "--porcelain"])
    assert status_call[1]["capture_output"] is True
    assert status_call[1]["timeout"] == 2
    assert status_call[1]["max_output_bytes"] == 1_000_000
    assert all(kwargs["max_output_bytes"] == 8_000 for argv, kwargs in calls if argv[1:3] != ["status", "--porcelain"])
