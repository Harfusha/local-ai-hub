"""Nested Git status roots stay scoped to the requested directory."""

import shutil
import subprocess
from pathlib import Path

import pytest

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools


def _git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)


def _all_paths(status: dict) -> set[str]:
    paths: set[str] = set()
    for key in ("modified", "staged", "untracked", "conflicts",
                "changed_paths", "staged_paths", "untracked_paths"):
        value = status.get(key, [])
        if isinstance(value, list):
            paths.update(item for item in value if isinstance(item, str))
    for item in status.get("renames", []):
        if isinstance(item, dict):
            paths.update(value for value in (item.get("from"), item.get("to"))
                         if isinstance(value, str))
    return paths


def _rename_pairs(status: dict) -> set[tuple[str, str]]:
    return {
        (item["from"], item["to"])
        for item in status.get("renames", [])
        if isinstance(item, dict) and isinstance(item.get("from"), str)
        and isinstance(item.get("to"), str)
    }


@pytest.fixture
def nested_git_status(tmp_path: Path):
    if shutil.which("git") is None:
        pytest.skip("git is required for this repository status test")

    repository = tmp_path / "repository"
    nested = repository / "nested"
    sibling = repository / "sibling"
    nested.mkdir(parents=True)
    sibling.mkdir()
    for relative, content in {
        "nested/staged-and-unstaged.txt": "initial staged content\n",
        "nested/rename-before.txt": "same rename payload\n",
        "nested/cross-boundary.txt": "cross-boundary payload\n",
        "sibling/untouched.txt": "sibling baseline\n",
    }.items():
        path = repository / relative
        path.write_text(content, encoding="utf-8")

    _git(repository, "init", "-q")
    _git(repository, "config", "status.showUntrackedFiles", "no")
    _git(repository, "config", "user.name", "Nested Status Test")
    _git(repository, "config", "user.email", "nested-status@example.invalid")
    _git(repository, "add", ".")
    _git(repository, "commit", "-qm", "baseline")

    edited = nested / "staged-and-unstaged.txt"
    edited.write_text("staged version\n", encoding="utf-8")
    _git(repository, "add", "nested/staged-and-unstaged.txt")
    edited.write_text("unstaged version\n", encoding="utf-8")
    (nested / "untracked.txt").write_text("untracked\n", encoding="utf-8")
    _git(repository, "mv", "nested/rename-before.txt", "nested/rename-after.txt")
    _git(repository, "mv", "nested/cross-boundary.txt", "sibling/moved-out.txt")

    config = {"server": {"state_dir": str(tmp_path / "state")}}
    repo_tools = RepositoryTools(config)
    deterministic = DeterministicEngine(config, repo_tools=repo_tools)
    try:
        yield repository, nested, deterministic, repo_tools
    finally:
        observer = getattr(deterministic, "_cache_observer", None)
        if observer is not None:
            observer.close()


@pytest.mark.parametrize("producer", ["deterministic", "repo_tools"])
def test_nested_root_status_is_scoped_and_root_relative(nested_git_status, producer):
    repository, nested, deterministic, repo_tools = nested_git_status
    service = deterministic if producer == "deterministic" else repo_tools

    nested_status = service.git_status(str(nested))
    assert nested_status["success"] is True, nested_status
    assert Path(nested_status["root"]) == nested

    paths = _all_paths(nested_status)
    assert {
        "staged-and-unstaged.txt",
        "rename-before.txt",
        "rename-after.txt",
        "cross-boundary.txt",
        "untracked.txt",
    } <= paths
    assert not any(path.startswith(("nested/", "sibling/")) for path in paths)
    assert "moved-out.txt" not in paths
    assert _rename_pairs(nested_status) == {("rename-before.txt", "rename-after.txt")}

    if producer == "deterministic":
        assert "staged-and-unstaged.txt" in nested_status["modified"]
        assert "staged-and-unstaged.txt" in nested_status["staged"]
    else:
        assert "staged-and-unstaged.txt" in nested_status["changed_paths"]
        assert "staged-and-unstaged.txt" in nested_status["staged_paths"]

    # A true repository root keeps the normal repository-relative contract.
    root_status = service.git_status(str(repository))
    assert root_status["success"] is True, root_status
    root_paths = _all_paths(root_status)
    assert "nested/staged-and-unstaged.txt" in root_paths
    assert "nested/untracked.txt" in root_paths

    assert "sibling/moved-out.txt" in root_paths
    assert "nested/rename-before.txt" in root_paths
    assert "nested/rename-after.txt" in root_paths
    assert _rename_pairs(root_status) == {
        ("nested/rename-before.txt", "nested/rename-after.txt"),
        ("nested/cross-boundary.txt", "sibling/moved-out.txt"),
    }

    fresh = repository / "další složka"
    fresh.mkdir()
    (fresh / "untracked.txt").write_text("new", encoding="utf-8")
    new_status = service.git_status(str(fresh))
    assert new_status["success"] is True
    assert _all_paths(new_status) == {"untracked.txt"}


@pytest.mark.parametrize("name", ["sibling/file.txt", "nested-other/file.txt", "nested/"])
def test_scoped_status_rejects_unexpected_git_records(name):
    from local_ai_hub.git_status_paths import status_relative_path

    with pytest.raises(ValueError, match="outside requested directory"):
        status_relative_path(name, "nested/")
