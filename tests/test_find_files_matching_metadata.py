"""Complete Git inventories cannot prove absence when matching stat fails."""
from __future__ import annotations

from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.operation_contracts import validate_operation_output
from local_ai_hub.repo_tools_files import RepoToolsFilesMixin
from local_ai_hub.repo_tools_models import GitFileInventory


class SyntheticPath:
    def __init__(self, base, name, outcome=None):
        self.base = base
        self.relative = Path(name)
        self.name = self.relative.name
        self.outcome = outcome
        self.reads = 0

    def relative_to(self, base):
        assert base is self.base
        return self.relative

    def lstat(self):
        self.reads += 1
        if self.outcome:
            raise self.outcome("private-fixture-unavailable-path")
        return SimpleNamespace(st_size=1)


class SyntheticRoot:
    def __init__(self):
        self.recheck = {}

    def __str__(self):
        return "/synthetic/repository"

    def __truediv__(self, path):
        return self.recheck[str(path)]


def owner_for(*rows, recheck=(), ignored=()):
    root = SyntheticRoot()
    paths = [SyntheticPath(root, name, outcome) for name, outcome in rows]
    root.recheck = {name: SyntheticPath(root, name, outcome) for name, outcome in recheck}
    inventory_reads = []

    def inventory(base, **kwargs):
        assert base is root
        inventory_reads.append(sorted(kwargs))
        return GitFileInventory(paths, complete=True)

    cached = (1.0, tuple(name for name, _ in rows), "fixture-revision")
    owner = SimpleNamespace(_root=lambda _: root, git_files_timeout=3, _git_files=inventory,
                            _is_ignored_relative_path=lambda relative: relative.as_posix() in ignored,
                            _inventory_path_safe=lambda *_: True, max_file_bytes=100,
                            _git_files_lock=threading.Lock(), _git_files_cache={str(root): cached})
    return root, paths, owner, inventory_reads


def find(owner, root, pattern):
    return RepoToolsFilesMixin.find_files(owner, str(root), pattern, limit=10)


@pytest.mark.parametrize("outcome", [PermissionError, OSError])
@pytest.mark.parametrize("pattern", ["src/unavailable.py", "*.py"])
def test_matching_metadata_failure_is_incomplete_not_empty_or_partial(outcome, pattern):
    root, paths, owner, reads = owner_for(("src/known.py", None), ("src/unavailable.py", outcome), ("README.md", None))
    prior = owner._git_files_cache[str(root)]
    result = find(owner, root, pattern)
    assert result["success"] is False and result["status_code"] == 503
    assert result["error_code"] == "repository_match_metadata_unavailable"
    assert result["terminal"] is True and result["retryable"] is False
    assert "results are incomplete" in result["error"] and "Do not infer absence" in result["error"]
    assert "private-fixture-unavailable-path" not in result["error"]
    assert not {"files", "count", "total_matches", "has_more"} & result.keys()
    assert validate_operation_output("local_ai_repo", "find_files", result) is None
    assert reads == [["deadline", "refresh_changes", "selected_pattern"]]
    assert [path.reads for path in paths] == [int(pattern == "*.py"), 1, 0]
    assert owner._git_files_cache[str(root)] == prior and root.recheck == {}
    unrelated = find(owner, root, "README.md")
    assert unrelated["success"] is True and unrelated["files"] == ["README.md"] and unrelated["total_matches"] == 1
    assert paths[1].reads == 1


@pytest.mark.parametrize("outcome", [PermissionError, OSError])
def test_ignored_matching_metadata_does_not_invalidate_complete_result(outcome):
    root, paths, owner, reads = owner_for(("src/known.py", None), ("ignored/private.py", outcome),
                                        ignored=("ignored/private.py",))
    result = find(owner, root, "*.py")
    assert result["success"] is True and result["files"] == ["src/known.py"]
    assert result["total_matches"] == 1 and result["has_more"] is False
    assert [path.reads for path in paths] == [1, 1]
    assert reads == [["deadline", "refresh_changes", "selected_pattern"]]


@pytest.mark.parametrize("missing", [FileNotFoundError, NotADirectoryError])
@pytest.mark.parametrize("recheck", [None, FileNotFoundError, NotADirectoryError, PermissionError])
def test_true_missing_paths_keep_existing_cache_revalidation(missing, recheck):
    root, paths, owner, reads = owner_for(("src/missing.py", missing), ("src/known.py", None),
                                        recheck=(("src/missing.py", recheck),))
    result = find(owner, root, "src/missing.py")
    assert result["success"] is True and result["files"] == [] and result["total_matches"] == 0
    assert result["has_more"] is False
    expected = ("src/known.py",) if recheck in (FileNotFoundError, NotADirectoryError) else ("src/missing.py", "src/known.py")
    assert owner._git_files_cache[str(root)] == (1.0, expected, "fixture-revision")
    assert root.recheck["src/missing.py"].reads == 1 and [path.reads for path in paths] == [1, 0]
    assert reads == [["deadline", "refresh_changes", "selected_pattern"]]


def test_unavailable_match_retains_original_true_missing_cache_repair():
    root, paths, owner, reads = owner_for(("src/missing.py", FileNotFoundError), ("src/unavailable.py", PermissionError),
                                        ("src/known.py", None), recheck=(("src/missing.py", FileNotFoundError),))
    result = find(owner, root, "*.py")
    assert result["success"] is False and result["error_code"] == "repository_match_metadata_unavailable"
    assert owner._git_files_cache[str(root)] == (1.0, ("src/unavailable.py", "src/known.py"), "fixture-revision")
    assert [path.reads for path in paths] == [1, 1, 1]
    assert root.recheck["src/missing.py"].reads == 1 and reads == [["deadline", "refresh_changes", "selected_pattern"]]
