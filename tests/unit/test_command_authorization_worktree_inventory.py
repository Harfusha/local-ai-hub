from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from local_ai_hub import command_authorization
from local_ai_hub.command_authorization import CommandAuthorizationMixin


def _identity_fixture(root: Path, monkeypatch, *, worktree_list_truncated: bool):
    (root / ".git").mkdir()
    calls = []

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        args = argv[3:]
        if args == ["rev-parse", "--show-toplevel"]:
            stdout = str(root)
        elif args == ["rev-parse", "--git-common-dir"]:
            stdout = ".git"
        elif args == ["symbolic-ref", "--quiet", "--short", "HEAD"]:
            stdout = "main"
        else:
            stdout = f"worktree {root}\nHEAD {'a' * 40}\nbranch refs/heads/main\n\n"
        result = subprocess.CompletedProcess(argv, 0, stdout, "")
        result.stdout_truncated = worktree_list_truncated and args == ["worktree", "list", "--porcelain"]
        result.stderr_truncated = False
        return result

    monkeypatch.setattr(command_authorization, "run_hidden", run_hidden)
    error = CommandAuthorizationMixin._validate_registered_git_worktree(
        SimpleNamespace(), root, {"repo_root": str(root), "branch": "main"},
    )
    return error, calls


def test_registered_worktree_identity_accepts_complete_bounded_inventory(tmp_path, monkeypatch):
    error, calls = _identity_fixture(tmp_path, monkeypatch, worktree_list_truncated=False)

    assert error is None
    assert len(calls) == 6
    assert [kwargs["max_output_bytes"] for _, kwargs in calls] == [8_000] * 5 + [1_000_000]
    assert all(kwargs["timeout"] == 5 for _, kwargs in calls)


def test_registered_worktree_identity_fails_closed_on_truncated_inventory(tmp_path, monkeypatch):
    error, calls = _identity_fixture(tmp_path, monkeypatch, worktree_list_truncated=True)

    assert error == "registered task worktree Git identity could not be verified"
    assert len(calls) == 6
