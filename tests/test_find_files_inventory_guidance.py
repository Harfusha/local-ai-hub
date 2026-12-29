"""Find-file failure scope and recovery hints, with no repository I/O."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_skill_markdown
from local_ai_hub.operation_contracts import operation_action_guide, validate_operation_call
from local_ai_hub.repo_tools_files import RepoToolsFilesMixin
from local_ai_hub.repo_tools_models import GitFileInventory


ROOT = Path("/synthetic/repository")
PATTERNS = ("*", "*.py", "src/deep/only_this.py", "nothing_can_match_here")


@pytest.mark.parametrize(("failure", "status", "code", "reason"), (
    ("git_incomplete", 422, "repository_inventory_incomplete", "Git file inventory for this root is incomplete"),
    ("git_cooldown", 503, "repository_inventory_unavailable", "cooldown after a timeout or I/O error"),
    ("fallback_time", 422, "repository_inventory_incomplete", "time_limit"),
    ("fallback_count", 422, "repository_inventory_incomplete", "file_limit"),
))
def test_pattern_cannot_repair_incomplete_whole_root_inventory(failure, status, code, reason):
    calls = []

    def inventory(root, **kwargs):
        calls.append(("git", root, sorted(kwargs)))
        return GitFileInventory([], complete=False) if failure == "git_incomplete" else None

    def fallback(root, **kwargs):
        calls.append(("fallback", root, sorted(kwargs)))
        kwargs["inventory_status"]["reasons"].append("time_limit" if failure == "fallback_time" else "file_limit")
        return iter(())

    owner = SimpleNamespace(
        _root=lambda _: ROOT, git_files_timeout=3, max_files=10,
        _git_files=inventory, _git_files_lock=threading.Lock(),
        _git_files_slow_until={str(ROOT): time.monotonic() + 300} if failure == "git_cooldown" else {},
        _iter_files_with_stat=fallback,
    )
    results = [RepoToolsFilesMixin.find_files(owner, str(ROOT), pattern, limit=1, offset=0)
               for pattern in PATTERNS]
    assert all(receipt == results[0] for receipt in results)
    receipt = results[0]
    assert receipt["success"] is False and receipt["status_code"] == status
    assert receipt["error_code"] == code
    assert receipt["terminal"] is True and receipt["retryable"] is False
    assert reason in receipt["error"]
    assert "Changing only the pattern cannot repair an incomplete whole-root inventory." in receipt["error"]
    assert "authorized narrower directory root if the task permits" in receipt["error"]
    assert "indexed/native file lookup" in receipt["error"]
    assert "Do not immediately retry the same root or infer absence" in receipt["error"]
    assert "files" not in receipt and "has_more" not in receipt
    # An unclassified/incomplete root receipt still fails closed for every
    # requested pattern. One existing Git attempt, fallback only as before.
    git_calls = [call for call in calls if call[0] == "git"]
    assert len(git_calls) == len(PATTERNS)
    assert all(call == git_calls[0] for call in git_calls)
    assert git_calls[0][2] == ["deadline", "refresh_changes", "selected_pattern"]
    assert len([call for call in calls if call[0] == "fallback"]) == (len(PATTERNS) if failure.startswith("fallback") else 0)


class FakePath:
    def __init__(self, path):
        self.relative = Path(path)
        self.name = self.relative.name

    def relative_to(self, base):
        assert base == ROOT
        return self.relative

    def lstat(self):
        return SimpleNamespace(st_size=10)


def test_complete_file_page_contract_retains_glob_and_order():
    paths = [FakePath("src/A.py"), FakePath("src/deep/b.PY"), FakePath("README.md")]
    calls = []

    def inventory(root, **kwargs):
        calls.append((root, sorted(kwargs)))
        return GitFileInventory(paths, complete=True)

    owner = SimpleNamespace(_root=lambda _: ROOT, git_files_timeout=3, _git_files=inventory,
                            _is_ignored_relative_path=lambda _: False,
                            _inventory_path_safe=lambda *_: True, max_file_bytes=100)
    first = RepoToolsFilesMixin.find_files(owner, str(ROOT), " *.py ", limit=1, offset=0)
    assert first == {"success": True, "root": str(ROOT), "pattern": "*.py",
                     "files": ["src/A.py"], "count": 1, "total_matches": 2,
                     "limit": 1, "offset": 0, "has_more": True}
    second = RepoToolsFilesMixin.find_files(owner, str(ROOT), "*.py", limit=1, offset=1)
    assert second["files"] == ["src/deep/b.PY"] and second["total_matches"] == 2 and second["has_more"] is False
    exact = RepoToolsFilesMixin.find_files(owner, str(ROOT), "src/deep/b.py", limit=1)
    assert exact["files"] == ["src/deep/b.PY"] and exact["total_matches"] == 1
    empty = RepoToolsFilesMixin.find_files(owner, str(ROOT), "missing.py", limit=1)
    assert empty["success"] is True and empty["files"] == [] and empty["total_matches"] == 0
    assert len(calls) == 4 and all(call == calls[0] for call in calls)


def test_generated_agent_guidance_distinguishes_failure_from_successful_page_window():
    cfg = {"hardware": {"profile": "high"}, "features": {"repo": True, "tasks": True, "local_models": True},
           "models": {"primary": "fixture"}, "ollama": {"enabled": True}}
    features = FeatureSet(cfg)
    lines = [line for line in generate_skill_markdown(cfg).splitlines()
             if "repository_inventory_incomplete" in line]
    assert len(lines) == 1
    line = lines[0]
    assert "repository_inventory_unavailable" in line
    assert "changing only `pattern` cannot recover the whole-root scan" in line
    assert "authorized narrower directory root if the task permits" in line
    assert "never repeat the same broad root immediately" in line
    assert "On `repository_inventory_retention_limit`, narrow `pattern` to reduce candidate paths" in line
    assert "For `page_window_limit` on a successful page, narrow `pattern` to reduce matches" in line
    assert "root or query" not in line
    guide = operation_action_guide("local_ai_repo", "find_files", features)
    assert validate_operation_call("local_ai_repo", guide["example"], features) is None
    assert validate_operation_call("local_ai_repo", {"action": "find_files", "root": "C:/fixture",
                                                      "pattern": "*.py"}, features) is None
    assert validate_operation_call("local_ai_repo", {"action": "find_files", "root": "C:/fixture",
                                                      "query": "*.py"}, features)[0] == 400
