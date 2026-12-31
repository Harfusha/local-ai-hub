import shutil
import subprocess

import pytest

import local_ai_hub.repo_tools as repo_tools
from local_ai_hub.repo_tools import _BoundedSortedPaths
from local_ai_hub.repo_tools import RepositoryTools


def test_bounded_git_inventory_sorts_and_deduplicates_within_limit():
    inventory = _BoundedSortedPaths(3)
    for path in ("z.py", "b.py", "a.py", "b.py"):
        inventory.add(path)

    assert inventory.finish() == (["a.py", "b.py", "z.py"], True)


def test_bounded_git_inventory_keeps_lexically_first_paths_and_marks_incomplete():
    inventory = _BoundedSortedPaths(3)
    for path in ("z.py", "d.py", "b.py", "a.py", "b.py"):
        inventory.add(path)

    assert inventory.finish() == (["a.py", "b.py", "d.py"], False)


def test_bounded_git_inventory_zero_limit_reports_eligible_paths():
    inventory = _BoundedSortedPaths(0)
    inventory.add("a.py")

    assert inventory.finish() == ([], False)


def test_git_inventory_sorts_tracked_and_untracked_paths_with_bounded_result(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("Git is required for the Git inventory integration test")

    root = tmp_path / "repository"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, timeout=10)
    (root / "z-tracked.txt").write_text("tracked", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(root), "add", "--", "z-tracked.txt"],
        check=True,
        timeout=10,
    )
    (root / "a-untracked.txt").write_text("untracked", encoding="utf-8")

    inventory = RepositoryTools({})._git_files(root, max_files=1)

    assert inventory is not None
    assert [path.name for path in inventory] == ["a-untracked.txt"]
    assert inventory.complete is False


@pytest.mark.skipif(not shutil.which("git"), reason="Git unavailable")
def test_git_metadata_checks_each_leaf_without_following_it_again(tmp_path, monkeypatch):
    from pathlib import Path

    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True, timeout=10)
    small = tmp_path / "small.py"
    large = tmp_path / "large.py"
    small.write_bytes(b"ok")
    large.write_bytes(b"large")
    tools = RepositoryTools({})
    tools.max_file_bytes = 3
    original = Path.stat
    checked = []

    def observe(path, *, follow_symlinks=True):
        if path in (small, large):
            checked.append((path.name, follow_symlinks))
        return original(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", observe)
    page = tools.file_inventory_metadata_page(str(tmp_path))
    assert page["page_valid"] and not page["complete"]
    assert page["inventory_status"]["reasons"] == ["oversized_file"]
    assert [(row["path"], row["size"]) for row in page["files"]] == [("small.py", 2)]
    # The retained candidate is revalidated before publication. Neither pass
    # should follow a link swapped in after checking the leaf.
    assert sorted(checked) == [("large.py", False), ("small.py", False), ("small.py", False)]


def test_git_inventory_sorts_unicode_paths(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("Git is required for the Git inventory integration test")

    root = tmp_path / "repository"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, timeout=10)
    for name in ("z-tracked.txt", "a-untracked.txt", "é-untracked.txt"):
        (root / name).write_text(name, encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(root), "add", "--", "z-tracked.txt"],
        check=True,
        timeout=10,
    )

    inventory = RepositoryTools({})._git_files(root, max_files=5)

    assert inventory is not None
    assert [path.name for path in inventory] == [
        "a-untracked.txt",
        "z-tracked.txt",
        "é-untracked.txt",
    ]
    assert inventory.complete is True


def test_search_candidate_limit_bounds_parallel_path_validation(tmp_path, monkeypatch):
    root = tmp_path / "repository"
    root.mkdir()
    for index in range(100):
        (root / f"file-{index:03}.py").write_text("needle\n", encoding="utf-8")

    tools = RepositoryTools({"search": {"prefer_git_files": False, "max_files": 1000}})
    validated = []

    def allow(_base, path, _settings, **_kwargs):
        validated.append(path)
        return True

    monkeypatch.setattr(tools, "_project_file_allowed", allow)

    result = list(tools._iter_project_search_files(
        root, None, max_depth=8, candidate_limit=8,
    ))

    assert len(result) == 8
    assert len(validated) == 8


@pytest.mark.parametrize("priority_terms", [("needle",), ()])
def test_search_candidate_priority_keeps_stable_top_k(tmp_path, priority_terms):
    from local_ai_hub.project_config import ProjectSettings

    root = tmp_path / "repository"
    root.mkdir()
    names = ["needle-two.py", "other.py", "needle-one.py", "needle.py"]
    paths = []
    for name in names:
        path = root / name
        path.write_text("needle", encoding="utf-8")
        paths.append(path)

    tools = RepositoryTools({"search": {"prefer_git_files": False}})
    result = list(tools._iter_project_search_files(
        root, ProjectSettings(), max_depth=8,
        git_inventory=repo_tools.GitFileInventory(paths, complete=True),
        candidate_limit=2,
        candidate_priority_terms=priority_terms,
        candidate_path_priority=lambda path: 0 if path in {"needle-one.py", "needle.py"} else 1,
    ))

    assert result == [paths[2], paths[3]]


@pytest.mark.parametrize(
    ("cap_name", "cap_value"),
    [("MAX_EXACT_GIT_PATHS", 1), ("MAX_EXACT_GIT_PATH_BYTES", 1)],
)
def test_git_inventory_marks_scan_caps_incomplete(tmp_path, monkeypatch, cap_name, cap_value):
    if shutil.which("git") is None:
        pytest.skip("Git is required for the Git inventory integration test")

    root = tmp_path / "repository"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, timeout=10)
    (root / "z-tracked.txt").write_text("tracked", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(root), "add", "--", "z-tracked.txt"],
        check=True,
        timeout=10,
    )
    (root / "a-untracked.txt").write_text("untracked", encoding="utf-8")
    monkeypatch.setattr(repo_tools, cap_name, cap_value)

    inventory = RepositoryTools({})._git_files(root, max_files=5)

    assert inventory is not None
    assert len(inventory) <= 1
    assert inventory.complete is False
