from __future__ import annotations

import io
import os

import pytest

from local_ai_hub import repo_tools_inventory
from local_ai_hub.process_utils import run_hidden
from local_ai_hub.repo_tools import RepositoryTools


class _GitInventoryProcess:
    def __init__(self, output: bytes) -> None:
        self.stdout = io.BytesIO(output)
        self.pid = 0

    def poll(self) -> int:
        return 0

    def wait(self, timeout: float | None = None) -> int:
        return 0


def _tools_with_git_inventory(
    root,
    monkeypatch: pytest.MonkeyPatch,
    git_paths: list[str],
) -> tuple[RepositoryTools, list[str], dict[str, bytes], list[list[str]], dict[str, str]]:
    (root / ".git").mkdir()
    current_paths = list(git_paths)
    current_status = {"output": b""}
    current_head = {"revision": "a" * 40}
    commands: list[list[str]] = []

    def fake_popen(command, *_args, **_kwargs):
        command = list(command)
        commands.append(command)
        if "rev-parse" in command:
            output = (current_head["revision"] + "\n").encode("ascii")
        elif "status" in command:
            return _GitInventoryProcess(current_status["output"])
        else:
            output = b"\0".join(path.encode("utf-8") for path in current_paths) + b"\0"
        return _GitInventoryProcess(output)

    monkeypatch.setattr(
        repo_tools_inventory,
        "popen_managed",
        fake_popen,
    )
    tools = RepositoryTools({"search": {"git_files_cache_ttl_seconds": 60.0}})
    return tools, current_paths, current_status, commands, current_head


@pytest.mark.parametrize("change", ["add", "move", "delete"])
def test_find_files_refreshes_git_inventory_after_incremental_changes(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    old_path = tmp_path / "src" / "old.py"
    old_path.parent.mkdir()
    old_path.write_text("old", encoding="utf-8")
    tools, _git_paths, git_status, commands, _head = _tools_with_git_inventory(
        tmp_path,
        monkeypatch,
        ["src/old.py"],
    )

    first = tools.find_files(str(tmp_path), pattern="*.py")
    assert first["files"] == ["src/old.py"]
    inventory_time = next(iter(tools._git_files_cache.values()))[0]

    if change == "add":
        new_path = tmp_path / "src" / "new.py"
        new_path.write_text("new", encoding="utf-8")
        git_status["output"] = b"?? src/new.py\0"
        expected = ["src/new.py", "src/old.py"]
    elif change == "move":
        old_path.rename(tmp_path / "src" / "new.py")
        git_status["output"] = b" D src/old.py\0?? src/new.py\0"
        expected = ["src/new.py"]
    else:
        old_path.unlink()
        git_status["output"] = b" D src/old.py\0"
        expected = []

    updated = tools.find_files(str(tmp_path), pattern="*.py")
    assert updated["files"] == expected
    assert updated["total_matches"] == len(expected)
    assert next(iter(tools._git_files_cache.values()))[0] == inventory_time
    assert sum("ls-files" in command for command in commands) == 1
    assert sum("status" in command for command in commands) == 1


def test_find_files_prunes_missing_cached_path_without_git_status_record(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_path = tmp_path / "src" / "old.py"
    old_path.parent.mkdir()
    old_path.write_text("old", encoding="utf-8")
    tools, _git_paths, git_status, commands, _head = _tools_with_git_inventory(
        tmp_path,
        monkeypatch,
        ["src/old.py"],
    )

    first = tools.find_files(str(tmp_path), pattern="*.py")
    assert first["files"] == ["src/old.py"]

    old_path.unlink()
    # A vanished untracked path or a committed deletion leaves no status record.
    git_status["output"] = b""

    updated = tools.find_files(str(tmp_path), pattern="*.py")

    assert updated["files"] == []
    assert next(iter(tools._git_files_cache.values()))[1] == ()
    assert sum("ls-files" in command for command in commands) == 1
    assert sum("status" in command for command in commands) == 1


def test_find_files_matches_windows_style_glob_against_normalized_paths(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "src" / "app.py"
    source.parent.mkdir()
    source.write_text("print('ok')\n", encoding="utf-8")
    tools, _git_paths, _git_status, _commands, _head = _tools_with_git_inventory(
        tmp_path,
        monkeypatch,
        [r"src\app.py"],
    )

    result = tools.find_files(str(tmp_path), pattern=r"src\*.py")

    assert result["success"] is True
    assert result["root"] == str(tmp_path.resolve())
    assert result["files"] == ["src/app.py"]


@pytest.mark.parametrize("change", ["add", "delete"])
def test_find_files_refreshes_inventory_after_clean_commit(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    old_path = tmp_path / "src" / "old.py"
    old_path.parent.mkdir()
    old_path.write_text("old", encoding="utf-8")
    tools, git_paths, git_status, commands, head = _tools_with_git_inventory(
        tmp_path,
        monkeypatch,
        ["src/old.py"],
    )

    assert tools.find_files(str(tmp_path), pattern="*.py")["files"] == ["src/old.py"]

    if change == "add":
        (tmp_path / "src" / "new.py").write_text("new", encoding="utf-8")
        git_paths.append("src/new.py")
        expected = ["src/new.py", "src/old.py"]
    else:
        old_path.unlink()
        git_paths.clear()
        expected = []
    head["revision"] = "b" * 40
    # A committed change has no working-tree status entry.
    git_status["output"] = b""

    result = tools.find_files(str(tmp_path), pattern="*.py")

    assert result["files"] == expected
    assert sum("ls-files" in command for command in commands) == 2
    assert sum("status" in command for command in commands) == 1


@pytest.mark.parametrize("change", ["add", "delete"])
def test_find_files_refreshes_after_real_clean_git_commit(tmp_path, change: str) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    global_config = tmp_path / "empty.gitconfig"
    global_config.write_text("", encoding="utf-8")
    env = os.environ.copy()
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(global_config),
        "GIT_AUTHOR_NAME": "Freshness Test",
        "GIT_AUTHOR_EMAIL": "freshness@example.invalid",
        "GIT_COMMITTER_NAME": "Freshness Test",
        "GIT_COMMITTER_EMAIL": "freshness@example.invalid",
    })

    def git(*args: str) -> None:
        run_hidden(["git", "-C", str(root), *args], env=env, check=True, capture_output=True, timeout=10)

    git("init", "--quiet")
    old_path = root / "old.py"
    old_path.write_text("old = True\n", encoding="utf-8")
    git("add", "old.py")
    git("commit", "--quiet", "-m", "initial")
    tools = RepositoryTools({"search": {"git_files_cache_ttl_seconds": 60.0}})

    assert tools.find_files(str(root), pattern="*.py")["files"] == ["old.py"]

    if change == "add":
        (root / "new.py").write_text("new = True\n", encoding="utf-8")
        git("add", "new.py")
        expected = ["new.py", "old.py"]
    else:
        old_path.unlink()
        git("add", "-u")
        expected = []
    git("commit", "--quiet", "-m", f"clean {change}")
    assert git("status", "--porcelain") is None

    result = tools.find_files(str(root), pattern="*.py")

    assert result["files"] == expected
