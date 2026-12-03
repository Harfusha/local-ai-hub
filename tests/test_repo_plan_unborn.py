from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError
from local_ai_hub.repo_plan.storage import RepoPlanStorage, get_git_context
from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace
from local_ai_hub.process_utils import GIT_METADATA_TIMEOUT_SECONDS


def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, text=True, check=True)


def test_new_git_repository_can_create_its_first_project_plan(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    workspace = RepoPlanWorkspace(tmp_path)

    assert workspace.init_workspace()["success"] is True
    created = workspace.create_plan("plan_first", "First feature")

    assert created["success"] is True
    assert (tmp_path / ".local-ai-hub/project.json").is_file()
    assert workspace.get_plan("plan_first")["plan"]["title"] == "First feature"
    assert get_git_context(tmp_path) == ("main", "unborn")


def test_first_commit_invalidates_an_unborn_write_fence(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    storage = RepoPlanStorage(tmp_path)
    before = storage._context()
    _git(tmp_path, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "commit", "--allow-empty", "-m", "Initial commit")

    with pytest.raises(RepoPlanConflictError, match="Git context changed"):
        storage._check_fence(before, None)


def test_broken_branch_ref_is_not_treated_as_an_unborn_repository(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    (tmp_path / ".git/refs/heads/main").write_text("a" * 40 + "\n", encoding="ascii")

    with pytest.raises(RepoPlanConflictError, match="Git context unavailable"):
        RepoPlanStorage(tmp_path)._context()


def test_git_context_uses_fewer_probes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = subprocess.run
    deadlines = []

    def counted_run(*args, **kwargs):
        deadlines.append(kwargs["timeout"])
        return run(*args, **kwargs)

    def check(
        checkout: Path, expected: tuple[str | None, str | None], probes: int = 2,
    ) -> None:
        deadlines.clear()
        with monkeypatch.context() as patch:
            patch.setattr(subprocess, "run", counted_run)
            assert get_git_context(checkout) == expected
        assert deadlines == [GIT_METADATA_TIMEOUT_SECONDS] * probes

    root = tmp_path / "primary"
    root.mkdir()
    check(root, (None, None), 0)
    _git(root, "init", "-b", "main")
    check(root, ("main", "unborn"), 4)
    _git(root, "config", "core.warnAmbiguousRefs", "true")
    _git(root, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "commit", "--allow-empty", "-m", "Initial commit")
    revision = _git(root, "rev-parse", "--verify", "HEAD^{commit}").stdout.strip()
    check(root, ("main", revision))

    linked = tmp_path / "linked checkout"
    _git(root, "worktree", "add", "-b", "feature/example", str(linked))
    check(linked, ("feature/example", revision))
    _git(linked, "switch", "--detach")
    check(linked, ("", revision))
    _git(root, "tag", "main")
    check(root, ("main", revision))

    _git(root, "update-ref", "refs/heads/HEAD", revision)
    _git(root, "symbolic-ref", "HEAD", "refs/heads/HEAD")
    check(root, ("HEAD", revision))
    assert RepoPlanStorage(root)._context()["git_branch"] == "HEAD"


def test_detaching_branch_named_head_invalidates_write_fence(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "commit", "--allow-empty", "-m", "Initial commit")
    revision = _git(tmp_path, "rev-parse", "--verify", "HEAD").stdout.strip()
    _git(tmp_path, "update-ref", "refs/heads/HEAD", revision)
    _git(tmp_path, "symbolic-ref", "HEAD", "refs/heads/HEAD")
    storage = RepoPlanStorage(tmp_path)
    before = storage._context()
    assert get_git_context(tmp_path) == ("HEAD", revision)

    _git(tmp_path, "switch", "--detach", revision)

    assert get_git_context(tmp_path) == ("", revision)
    with pytest.raises(RepoPlanConflictError, match="Git context changed"):
        storage._check_fence(before, None)
