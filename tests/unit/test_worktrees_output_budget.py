from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub import preprocess as preprocess_services, worktrees
from local_ai_hub.preprocess_registry import PreprocessRegistryMixin


def test_worktree_discovery_returns_unknown_when_list_is_truncated(tmp_path: Path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 0, stdout=f"worktree {tmp_path}\n", stderr="")
    result.stdout_truncated = True
    run = Mock(return_value=result)
    monkeypatch.setattr(worktrees, "run_hidden", run)

    assert worktrees.discover_worktree_roots(tmp_path) is None
    assert worktrees.active_worktree_count(tmp_path) is None
    assert run.call_args.kwargs["max_output_bytes"] == 1_000_000


def test_preprocess_does_not_cache_unknown_worktree_inventory(tmp_path: Path, monkeypatch):
    registry = SimpleNamespace(
        discover_worktrees=True,
        worktree_discovery_ttl=300,
        _worktree_lock=threading.Lock(),
        _worktree_cache={},
    )
    registry._related_worktrees = PreprocessRegistryMixin._related_worktrees.__get__(registry)
    monkeypatch.setattr(preprocess_services, "discover_worktree_roots", lambda _root: None)

    assert registry._related_worktrees(str(tmp_path)) == []
    assert registry._worktree_cache == {}


def test_worktree_lock_and_dirty_checks_do_not_use_partial_lists(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = tmp_path / "worktree"
    target.mkdir()

    def run_hidden(argv, **kwargs):
        result = subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        result.stdout_truncated = True
        return result

    monkeypatch.setattr(worktrees, "run_hidden", run_hidden)

    assert worktrees.is_worktree_locked(repo, target) == (None, "worktree lock status unavailable")
    assert worktrees.check_worktree_uncommitted_changes(target) == (False, "status_failed")


def test_worktree_status_keeps_clean_unknown_distinct_from_zero_files(tmp_path: Path, monkeypatch):
    target = tmp_path / "worktree"
    target.mkdir()

    def run_hidden(argv, **kwargs):
        if argv[-2:] == ["branch", "--show-current"]:
            stdout = "main\n"
            truncated = False
        elif argv[-3:] == ["worktree", "list", "--porcelain"]:
            stdout = f"worktree {target}\nbranch refs/heads/main\n\n"
            truncated = False
        else:
            stdout = "?? partial.py\n"
            truncated = True
        result = subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")
        result.stdout_truncated = truncated
        result.stderr_truncated = False
        return result

    monkeypatch.setattr(worktrees, "run_hidden", run_hidden)

    status = worktrees.get_worktree_status(target)

    assert status["exists"] is True
    assert status["clean"] is None
    assert status["status_complete"] is False
    assert status["uncommitted_files"] == []
    assert status["branch"] == "main"
