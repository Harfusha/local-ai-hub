from __future__ import annotations

import hashlib
import io
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

from local_ai_hub.config import load_config
import local_ai_hub.repo_tools_search_backend as repo_tools_search_backend
import local_ai_hub.repo_tools as repo_tools_module
from local_ai_hub.repo_tools import RepositoryTools


def test_git_diff_retains_bounded_text_but_hashes_full_stream(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "large.txt"
    baseline = "\n".join(f"base-{index}" for index in range(1200)) + "\n"
    target.write_text(baseline, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "large.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "base"], check=True)

    first = "\n".join(f"changed-{index}" for index in range(1200)) + "\nTAIL-A\n"
    target.write_text(first, encoding="utf-8")
    tools = RepositoryTools(_cfg(tmp_path))
    result_a = tools.git_diff(str(repo), max_tokens=32)

    second = "\n".join(f"changed-{index}" for index in range(1200)) + "\nTAIL-B\n"
    target.write_text(second, encoding="utf-8")
    result_b = tools.git_diff(str(repo), max_tokens=32)

    assert result_a["success"] and result_b["success"]
    assert result_a["truncated"] and result_b["truncated"]
    assert len(result_a["diff"]) < len(first) * 2
    assert len(result_a["diff_sha256"]) == 64
    assert result_a["diff_sha256"] != result_b["diff_sha256"]


def _cfg(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[hardware]\nprofile="cpu"\n',
        encoding="utf-8",
    )
    return load_config(str(path))


def test_inventory_path_safety_reuses_resolved_project_root(tmp_path: Path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    target = root / "module.py"
    target.write_bytes(b"safe\n")
    resolved_root = root.resolve(strict=True)
    original_resolve = Path.resolve
    root_resolve_calls = 0

    def track_resolve(path: Path, *args, **kwargs):
        nonlocal root_resolve_calls
        if path == root:
            root_resolve_calls += 1
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", track_resolve)

    result = RepositoryTools._resolve_inventory_path_safe(
        root, target, resolved_base=resolved_root,
    )

    assert result is not None
    assert result[0] == resolved_root
    assert result[1] == target.resolve(strict=True)
    assert root_resolve_calls == 0
    other_root = tmp_path / "other"
    other_root.mkdir()
    assert RepositoryTools._resolve_inventory_path_safe(
        root, target, resolved_base=other_root.resolve(strict=True),
    ) is None


def test_inventory_path_safety_avoids_resolving_each_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    root = tmp_path / "repo"
    nested = root / "src" / "module.py"
    nested.parent.mkdir(parents=True)
    nested.write_text("safe\n", encoding="utf-8")
    resolved_root = root.resolve(strict=True)

    def reject_resolve(_path: Path, *args, **kwargs):
        pytest.fail("candidate path should use the already-resolved project root")

    monkeypatch.setattr(Path, "resolve", reject_resolve)

    result = RepositoryTools._resolve_inventory_path_safe(
        root, nested, resolved_base=resolved_root,
    )

    assert result == (resolved_root, resolved_root / "src" / "module.py")


def test_inventory_path_safety_still_rejects_lstat_link_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    root = tmp_path / "repo"
    target = root / "module.py"
    root.mkdir()
    target.write_text("unsafe\n", encoding="utf-8")
    resolved_root = root.resolve(strict=True)
    real_lstat = Path.lstat

    class LinkStat:
        st_mode = stat.S_IFLNK
        st_file_attributes = 0

    def link_target(path: Path, *args, **kwargs):
        if path == target:
            return LinkStat()
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", link_target)

    assert RepositoryTools._resolve_inventory_path_safe(
        root, target, resolved_base=resolved_root,
    ) is None


def test_inventory_path_safety_rejects_lstat_symlink_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    root = tmp_path / "repo"
    linked = root / "linked"
    target = linked / "module.py"
    root.mkdir()
    resolved_root = root.resolve(strict=True)
    real_lstat = Path.lstat

    class LinkStat:
        st_mode = stat.S_IFLNK
        st_file_attributes = 0

    def link_ancestor(path: Path, *args, **kwargs):
        if path == linked:
            return LinkStat()
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", link_ancestor)

    assert RepositoryTools._resolve_inventory_path_safe(
        root, target, resolved_base=resolved_root,
    ) is None


def test_project_file_allowed_skips_path_resolution_for_soft_ignored_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    root = tmp_path / "repo"
    ignored = root / "slow-cache" / "module.py"
    ignored.parent.mkdir(parents=True)
    ignored.write_text("ignored\n", encoding="utf-8")
    tools = RepositoryTools(_cfg(tmp_path))
    tools.ignore_dirs = {*tools.ignore_dirs, "slow-cache"}
    calls: list[Path] = []

    def record_resolution(base: Path, path: Path, *, resolved_base=None):
        calls.append(path)
        return (root, path)

    monkeypatch.setattr(tools, "_resolve_inventory_path_safe", record_resolution)

    assert tools._project_file_allowed(root, ignored, None) is False
    assert calls == []


def test_project_file_allowed_keeps_safety_resolution_for_forced_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    root = tmp_path / "repo"
    forced = root / "slow-cache" / "module.py"
    forced.parent.mkdir(parents=True)
    forced.write_text("forced\n", encoding="utf-8")
    tools = RepositoryTools(_cfg(tmp_path))
    tools.ignore_dirs = {*tools.ignore_dirs, "slow-cache"}
    calls: list[Path] = []

    def reject_resolution(base: Path, path: Path, *, resolved_base=None):
        calls.append(path)
        return None

    monkeypatch.setattr(tools, "_resolve_inventory_path_safe_with_stat", reject_resolution)

    assert tools._project_file_allowed(root, forced, None, force_include=True) is False
    assert calls == [forced]


def test_project_file_allowed_reuses_lstat_metadata_for_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    root = tmp_path / "repo"
    target = root / "src" / "module.py"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"safe\n")
    resolved_root = root.resolve(strict=True)
    tools = RepositoryTools(_cfg(tmp_path))

    class Policy:
        project_root = resolved_root

        @staticmethod
        def allows(path: Path, **kwargs) -> bool:
            assert kwargs["size_bytes"] == len(b"safe\n")
            assert kwargs["_resolved_candidate"] == path
            return True

    original_stat = Path.stat

    def reject_final_stat(path: Path, *args, **kwargs):
        if path == target and kwargs.get("follow_symlinks") is not False:
            raise AssertionError("candidate size should reuse the safety lstat result")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", reject_final_stat)

    assert tools._project_file_allowed(
        root, target, None, project_path_policy=Policy(),
    ) is True


def test_inventory_path_safety_with_cached_root_still_rejects_symlink(tmp_path: Path):
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "module.py").write_text("outside\n", encoding="utf-8")
    link = root / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks are unavailable: {exc}")

    result = RepositoryTools._resolve_inventory_path_safe(
        root, link / "module.py", resolved_base=root.resolve(strict=True),
    )

    assert result is None


def test_inventory_path_safety_with_cached_root_rejects_reparse_point(tmp_path: Path, monkeypatch):
    root = tmp_path / "repo"
    linked = root / "linked"
    root.mkdir()
    reparse_flag = 1 << 10
    monkeypatch.setattr(repo_tools_module.stat, "FILE_ATTRIBUTE_REPARSE_POINT", reparse_flag, raising=False)
    original_lstat = Path.lstat

    class ReparsePointInfo:
        st_mode = 0
        st_file_attributes = reparse_flag

    def fake_lstat(path: Path, *args, **kwargs):
        if path == linked:
            return ReparsePointInfo()
        return original_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", fake_lstat)

    result = RepositoryTools._resolve_inventory_path_safe(
        root, linked / "module.py", resolved_base=root.resolve(strict=True),
    )

    assert result is None


def test_ripgrep_project_candidates_stay_in_one_bounded_argument_batch(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(_cfg(tmp_path))
    tools._rg = "rg"
    monkeypatch.setattr(
        tools, "_resolve_under_base",
        lambda _base, path: (repo / Path(path), Path(path)),
    )
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(repo_tools_search_backend, "run_hidden", fake_run)
    paths = [Path(f"src/module_{index}.py") for index in range(250)]

    matches, failed = tools._ripgrep_candidates(repo, ["needle"], 10, candidate_paths=paths)

    assert not failed
    assert matches == []
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert "--files-from" not in cmd
    assert cmd[cmd.index("--") + 1:] == [path.as_posix() for path in paths]
    assert kwargs["cwd"] == str(repo)


def test_generated_tool_metadata_never_enters_inventory(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "main.py").write_text("def main(): return 1\n", encoding="utf-8")
    for hidden in (
        ".serena", ".codegraphcontext", ".local-ai-hub", ".handoff",
        ".t03-main-preflight-overlay",
    ):
        d = repo / hidden
        d.mkdir()
        (d / "generated.py").write_text("SHOULD_NOT_INDEX = True\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    files = RepositoryTools(_cfg(tmp_path)).iter_files(str(repo))
    rel = {p.relative_to(repo).as_posix() for p in files}
    assert "src/main.py" in rel
    assert all(not p.startswith((
        ".serena/", ".codegraphcontext/", ".local-ai-hub/", ".handoff/",
        ".t03-main-preflight-overlay/",
    )) for p in rel)


def test_unity_generated_directories_never_enter_inventory(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "Assets").mkdir(parents=True)
    (repo / "Assets" / "game.cs").write_text("class Game {}\n", encoding="utf-8")
    for generated in ("Library", "Temp", "Logs", "UserSettings"):
        d = repo / generated
        d.mkdir()
        (d / "generated.cs").write_text("class Generated {}\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)

    files = RepositoryTools(_cfg(tmp_path)).iter_files(str(repo))
    rel = {p.relative_to(repo).as_posix() for p in files}

    assert "Assets/game.cs" in rel
    assert all(not p.startswith(("Library/", "Temp/", "Logs/", "UserSettings/")) for p in rel)


def test_filesystem_inventory_does_not_suppress_unexpected_depth_errors(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("value = 1\n", encoding="utf-8")
    original_relative_to = Path.relative_to
    root_relative_calls = 0

    def fail_on_depth_check(path: Path, *other, **kwargs):
        nonlocal root_relative_calls
        result = original_relative_to(path, *other, **kwargs)
        if path == repo and other and other[0] == repo:
            root_relative_calls += 1
            if root_relative_calls == 2:
                raise RuntimeError("unexpected path failure")
        return result

    monkeypatch.setattr(Path, "relative_to", fail_on_depth_check)

    try:
        list(RepositoryTools(_cfg(tmp_path)).iter_files(str(repo)))
    except RuntimeError as exc:
        assert str(exc) == "unexpected path failure"
    else:
        raise AssertionError("unexpected depth-check errors must not be swallowed")


def test_path_escape_is_rejected(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    cfg = _cfg(tmp_path)
    result = RepositoryTools(cfg).file_slice(str(repo), "../secret.txt", 1, 10)
    assert result["success"] is False


def test_repo_map_can_use_preindexed_paths_without_inventory(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    source = repo / "src" / "main.py"
    source.write_text("class Main:\n    pass\n", encoding="utf-8")
    tools = RepositoryTools(_cfg(tmp_path))

    monkeypatch.setattr(tools, "_git_files", lambda *_args: (_ for _ in ()).throw(AssertionError("inventory")))
    result = tools.repo_map(str(repo), paths=["src/main.py"])

    assert result["success"] is True
    assert result["files"] == 1
    assert result["symbols_sample"][0]["name"] == "Main"


def test_git_diff_on_non_git_root_is_a_terminal_client_result(tmp_path: Path):
    root = tmp_path / "plain-files"
    root.mkdir()

    result = RepositoryTools(_cfg(tmp_path)).git_diff(str(root))

    assert result["success"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert result["error"] == "git diff requires a Git repository"


def test_repository_tools_returns_revision_and_changed_paths_for_guard(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    tracked = repo / "main.py"
    tracked.write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "clean_one.py").write_text("VALUE = 10\n", encoding="utf-8")
    (repo / "clean_two.py").write_text("VALUE = 20\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-qm", "initial"],
        check=True,
    )
    tracked.write_text("VALUE = 2\n", encoding="utf-8")

    result = RepositoryTools(_cfg(tmp_path)).git_diff(str(repo))
    snapshot = RepositoryTools(_cfg(tmp_path)).git_snapshot(str(repo))

    assert result["revision"]
    assert result["changed_paths"] == ["main.py"]
    assert snapshot.changed_paths == ("main.py",)


def test_http_git_diff_skips_unused_repository_snapshot(tmp_path: Path, monkeypatch):
    from local_ai_hub.deterministic import DeterministicEngine

    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "main.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-qm", "initial"],
        check=True,
    )
    target.write_text("VALUE = 2\n", encoding="utf-8")
    tools = RepositoryTools(_cfg(tmp_path))

    def unexpected_snapshot(*_args, **_kwargs):
        raise AssertionError("HTTP git diff does not consume whole-repository snapshot metadata")

    monkeypatch.setattr(tools, "git_snapshot", unexpected_snapshot)
    engine = DeterministicEngine(_cfg(tmp_path), tools)
    try:
        result = engine.git_diff(str(repo), path="main.py")
    finally:
        observer = getattr(engine, "_cache_observer", None)
        if observer is not None:
            observer.close()

    assert result["success"], result
    assert result["changed_files"] == ["main.py"]
    assert result["files"][0]["file"] == "main.py"


def test_git_diff_accepts_multiple_literal_paths(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("a.py", "b.py", "ignored.py"):
        (repo / name).write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-qm", "initial"],
        check=True,
    )
    for name in ("a.py", "b.py", "ignored.py"):
        (repo / name).write_text("value = 2\n", encoding="utf-8")

    result = RepositoryTools(_cfg(tmp_path)).git_diff(
        str(repo), path=("a.py", "b.py"), include_snapshot_metadata=False,
    )

    assert result["success"] is True
    assert result["changed_paths"] == ["a.py", "b.py"]
    assert "ignored.py" not in result["diff"]


def test_git_diff_base_range_lists_paths_beyond_content_cap(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    early = repo / "a_early.py"
    late = repo / "z_late.py"
    early.write_text("early = 1\n", encoding="utf-8")
    late.write_text("late = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-qm", "base"], check=True)
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    early.write_text("early = 2\n", encoding="utf-8")
    late.write_text("\n".join(f"late = {index}" for index in range(3000)) + "\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-qm", "changes"], check=True)
    (repo / "untracked.py").write_text("untracked = True\n", encoding="utf-8")

    result = RepositoryTools(_cfg(tmp_path)).git_diff(str(repo), base=base, max_tokens=16)

    assert result["success"] is True
    assert result["truncated"] is True
    assert result["changed_files"] == ["a_early.py", "z_late.py"]
    assert set(result["changed_paths"]) == {"a_early.py", "z_late.py", "untracked.py"}


def test_git_diff_rejects_path_capture_failure(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "main file.py"
    target.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-qm", "base"], check=True)
    target.write_text("value = 2\n", encoding="utf-8")

    real_popen = subprocess.Popen

    class FailedPathProcess:
        stdout = io.BytesIO()
        stderr = io.BytesIO(b"name-only capture failed")

        def wait(self, timeout=None):
            return 1

    def fake_popen(command, *args, **kwargs):
        if "--name-only" in command:
            return FailedPathProcess()
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(repo_tools_module, "popen_managed", fake_popen)
    result = RepositoryTools(_cfg(tmp_path)).git_diff(str(repo))

    assert result["success"] is False
    assert result["paths_complete"] is False
    assert result["retryable"] is True
    assert "path capture" in result["error"]


def test_git_diff_rejects_path_capture_cap(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "main file.py"
    target.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-qm", "base"], check=True)
    target.write_text("value = 2\n", encoding="utf-8")

    real_popen = subprocess.Popen

    class CappedPathProcess:
        stdout = io.BytesIO(("".join(f"path-{index}\0" for index in range(4097))).encode())
        stderr = io.BytesIO()

        def wait(self, timeout=None):
            return 0

    def fake_popen(command, *args, **kwargs):
        if "--name-only" in command:
            return CappedPathProcess()
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(repo_tools_module, "popen_managed", fake_popen)
    result = RepositoryTools(_cfg(tmp_path)).git_diff(str(repo))

    assert result["success"] is False
    assert result["paths_complete"] is False
    assert result["retryable"] is True
    assert "cap" in result["error"]


def test_git_diff_rejects_stream_read_failure(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "main.py"
    target.write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-qm", "base"], check=True)
    target.write_text("value = 2\n", encoding="utf-8")

    real_popen = subprocess.Popen

    class ExplodingStream:
        def read(self, _size):
            raise OSError("stream exploded")

        def close(self):
            return None

    class StreamFailureProcess:
        stdout = ExplodingStream()
        stderr = io.BytesIO()

        def wait(self, timeout=None):
            return 0

    def fake_popen(command, *args, **kwargs):
        if "--unified=3" in command:
            return StreamFailureProcess()
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(repo_tools_module, "popen_managed", fake_popen)
    result = RepositoryTools(_cfg(tmp_path)).git_diff(str(repo))

    assert result["success"] is False
    assert result["retryable"] is True
    assert "stream read" in result["error"]


def test_search_returns_bounded_retryable_result_after_accelerator_timeouts(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    tools = RepositoryTools(_cfg(tmp_path))
    tools._rg = "rg"
    tools.git_grep_timeout = 0.01

    calls = {"n": 0, "popen": 0, "killed": 0}
    def fake_run(*args, **kwargs):
        calls["n"] += 1
        raise subprocess.TimeoutExpired(args[0], 0.1)

    class TimeoutProcess:
        pid = 987654
        stdout = io.StringIO("")
        returncode = None

        def poll(self):
            return None

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("git", timeout)

    def fake_popen(*args, **kwargs):
        calls["popen"] += 1
        return TimeoutProcess()

    def fake_terminate_tree(_pid, grace_seconds=1.0, process_handle=None):
        calls["killed"] += 1

    monkeypatch.setattr(repo_tools_search_backend, "run_hidden", fake_run)
    monkeypatch.setattr(repo_tools_search_backend, "popen_managed", fake_popen)
    monkeypatch.setattr(repo_tools_search_backend, "terminate_tree", fake_terminate_tree)
    monkeypatch.setattr(tools, "iter_files", lambda *_args: (_ for _ in ()).throw(AssertionError("unbounded scan")))

    result = tools.search(str(repo), "needle")

    assert result["success"] is False
    assert result["retryable"] is True
    assert result["error"] == "bounded search accelerators timed out or failed"
    assert calls["n"] == 1
    assert calls["popen"] == 1
    assert calls["killed"] == 1


def test_git_grep_timeout_reaps_owned_process(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    tools = RepositoryTools(_cfg(tmp_path))
    tools.git_grep_timeout = 0.5
    calls = []

    class SlowOutput:
        def __iter__(self):
            time.sleep(0.6)
            yield "src/example.py:1:needle\n"

        def readline(self, *_args):
            time.sleep(0.6)
            return "src/example.py:1:needle\n"

        def close(self):
            calls.append("stdout.close")

    class Process:
        pid = 43210
        stdout = SlowOutput()
        returncode = None

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            calls.append(("wait", timeout))
            self.returncode = -9
            return self.returncode

    process = Process()
    monkeypatch.setattr(repo_tools_module, "popen_managed", lambda *args, **kwargs: process)
    monkeypatch.setattr(
        repo_tools_module,
        "terminate_tree",
        lambda pid, **kwargs: calls.append(("terminate", pid, kwargs.get("process_handle"))) or True,
    )

    matches, timed_out = tools._git_grep_candidates(repo, ["needle"], 5)

    assert matches is None
    assert timed_out is True
    assert calls[0] == ("terminate", process.pid, process)
    assert calls[1][0] == "wait"



def test_find_files_git_inventory_prefilters_pattern(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "alpha.py").write_text("print(1)\n", encoding="utf-8")
    (repo / "beta.txt").write_text("hello\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub" / "gamma.py").write_text("print(2)\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "base"], check=True)

    tools = RepositoryTools(_cfg(tmp_path))
    res = tools.find_files(str(repo), pattern="*.py")
    assert res["success"] is True
    assert sorted(res["files"]) == ["alpha.py", "sub/gamma.py"]


def test_find_files_fails_closed_when_inventory_is_incomplete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(_cfg(tmp_path))
    monkeypatch.setattr(tools, "_git_files", lambda *_args, **_kwargs: repo_tools_module.GitFileInventory([], complete=False))

    result = tools.find_files(str(repo), pattern="*.py")

    assert result["success"] is False
    assert result["status_code"] == 422
    assert result["error_code"] == "repository_inventory_incomplete"
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_find_files_bounds_fallback_and_reports_incomplete_inventory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(_cfg(tmp_path))
    monkeypatch.setattr(tools, "_git_files", lambda *_args, **_kwargs: None)

    def incomplete_inventory(_root, **kwargs):
        assert kwargs["inventory_deadline"] > time.monotonic()
        kwargs["inventory_status"]["reasons"].append("time_limit")
        return iter(())

    monkeypatch.setattr(tools, "_iter_files_with_stat", incomplete_inventory)
    result = tools.find_files(str(repo), pattern="*.py")

    assert result["success"] is False
    assert result["status_code"] == 422
    assert result["error_code"] == "repository_inventory_incomplete"
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "time_limit" in result["error"]


def test_exact_search_uses_expansion_candidates_without_scanning_unrelated_files(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "unicode.txt").write_text("İstanbul\n", encoding="utf-8")
    (repo / "unrelated.txt").write_text("xyz\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "base"],
        check=True,
    )

    tools = RepositoryTools(_cfg(tmp_path))
    if tools._rg is None or shutil.which("rg") is None:
        pytest.skip("ripgrep is required for Unicode candidate acceleration")

    result = tools.search(str(repo), "i", exact_count=True)

    assert result["success"] is True
    assert result["count_exact"] is True
    assert result["total_matches"] == 1
    assert result["scanned_files"] == 1
    assert result["results"][0]["path"] == "unicode.txt"


def test_exact_search_preserves_line_separators_in_ripgrep_paths(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    filename = "part\u2028name.py"
    (root / filename).write_text("needle\n", encoding="utf-8")
    (root / "unrelated.py").write_text("pass\n", encoding="utf-8")
    tools = RepositoryTools(_cfg(tmp_path))
    if tools._rg is None:
        pytest.skip("ripgrep is required for path framing")

    result = tools.search(str(root), "needle", exact_count=True)

    assert result["success"] is True and result["count_exact"] is True
    assert result["total_matches"] == result["scanned_files"] == 1
    assert [match["path"] for match in result["results"]] == [filename]


def test_exact_search_uses_hub_policy_with_user_ripgrep_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "match.py").write_text("needle\n", encoding="utf-8")
    ripgrep_config = tmp_path / "ripgrep.conf"
    ripgrep_config.write_text("--glob=!*.py\n", encoding="utf-8")
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", str(ripgrep_config))
    tools = RepositoryTools(_cfg(tmp_path))
    if tools._rg is None:
        pytest.skip("ripgrep is required for path policy")

    result = tools.search(str(root), "needle", exact_count=True)

    assert result["success"] is True and result["count_exact"] is True
    assert result["total_matches"] == result["scanned_files"] == 1
    assert [match["path"] for match in result["results"]] == ["match.py"]


@pytest.mark.parametrize(
    ("source", "query"),
    [
        (b"\xef\xbb\xbfhello\n", "\ufeff"),
        (b"hello \xff world\n", "\ufffd"),
        (b"\xff\xfeneedle\n\x00", "needle"),
        (b"\xfe\xffneedle\x00\n", "needle"),
    ],
)
@pytest.mark.parametrize("accelerator", ["ripgrep", "git"])
def test_exact_search_preserves_matches_from_utf8_decoding(
    tmp_path: Path, source: bytes, query: str, accelerator: str,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "text.py").write_bytes(source)
    config = _cfg(tmp_path)
    if accelerator == "git":
        config["search"]["use_ripgrep_if_available"] = False
        subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=10)
    tools = RepositoryTools(config)
    if accelerator == "ripgrep" and tools._rg is None:
        pytest.skip("ripgrep is required for this accelerator case")

    result = tools.search(str(root), query, exact_count=True)

    assert result["success"] is True and result["count_exact"] is True
    assert result["total_matches"] == 1
    assert [row["path"] for row in result["results"]] == ["text.py"]


def test_exact_search_prunes_ignored_directories_before_ripgrep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / ".venv" / "site-packages").mkdir(parents=True)
    (repo / "src" / "visible.txt").write_text("needle\n", encoding="utf-8")
    (repo / ".venv" / "site-packages" / "ignored.txt").write_text("needle\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "src/visible.txt"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "base"],
        check=True,
    )

    tools = RepositoryTools(_cfg(tmp_path))
    if tools._rg is None or shutil.which("rg") is None:
        pytest.skip("ripgrep is required for exact search candidate pruning")

    original_run = repo_tools_module.run_hidden
    ripgrep_calls: list[list[str]] = []

    def record_ripgrep(cmd, **kwargs):
        if Path(str(cmd[0])).name.lower().startswith("rg"):
            ripgrep_calls.append([str(part) for part in cmd])
        return original_run(cmd, **kwargs)

    monkeypatch.setattr(repo_tools_module, "run_hidden", record_ripgrep)
    result = tools.search(str(repo), "needle", exact_count=True)

    assert result["success"] is True
    assert result["count_exact"] is True
    assert result["total_matches"] == 1
    assert result["scanned_files"] == 1
    assert len(ripgrep_calls) == 1
    assert "!**/.venv/**" in ripgrep_calls[0]


@pytest.mark.parametrize("configured, upper_bound", [(8.0, 8.0), (45.0, 45.0), (120.0, 60.0)])
def test_exact_search_bounds_ripgrep_by_config_and_request_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, configured: float, upper_bound: float,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "match.txt").write_text("needle\n", encoding="utf-8")
    (root / "other.txt").write_text("unrelated\n", encoding="utf-8")
    config = _cfg(tmp_path)
    config["search"].update(ripgrep_timeout_seconds=configured, max_files=1)
    tools = RepositoryTools(config)
    tools._rg = "rg"
    timeouts = []

    class Clock:
        def monotonic(self):
            return 100.4289614119247

        def __getattr__(self, name):
            return getattr(time, name)

    def candidate_scan(cmd, **kwargs):
        assert cmd[0] == "rg"
        timeouts.append(kwargs["timeout"])
        return subprocess.CompletedProcess(cmd, 0, b"./match.txt\0", b"")

    monkeypatch.setattr(repo_tools_module, "run_hidden", candidate_scan)
    monkeypatch.setattr(repo_tools_module, "time", Clock())
    result = tools.search(str(root), "needle", exact_count=True)

    assert len(timeouts) == 1
    assert upper_bound - 1 < timeouts[0] <= upper_bound
    assert result["success"] is True
    assert result["count_exact"] is True
    assert result["total_matches"] == result["scanned_files"] == 1
    assert [item["path"] for item in result["results"]] == ["match.txt"]


def test_exact_search_git_ignore_uses_remaining_candidate_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    (root / "match.txt").write_text("needle\n", encoding="utf-8")
    config = _cfg(tmp_path)
    config["search"].update(ripgrep_timeout_seconds=55.0, git_files_timeout_seconds=15.0)
    tools = RepositoryTools(config)
    tools._rg = "rg"
    tick = 100.0
    timeouts = []

    class Clock:
        def monotonic(self):
            return tick

        def __getattr__(self, name):
            return getattr(time, name)

    def candidate_scan(cmd, **kwargs):
        nonlocal tick
        timeouts.append(kwargs["timeout"])
        if cmd[0] == "rg":
            tick += 55.0
            return subprocess.CompletedProcess(cmd, 0, b"./match.txt\0", b"")
        assert "check-ignore" in cmd
        return subprocess.CompletedProcess(cmd, 1, b"", b"")

    monkeypatch.setattr(repo_tools_module, "time", Clock())
    monkeypatch.setattr(repo_tools_module, "run_hidden", candidate_scan)
    result = tools.search(str(root), "needle", exact_count=True)

    assert timeouts == [55.0, 5.0]
    assert result["success"] is True and result["total_matches"] == 1


@pytest.mark.parametrize("ripgrep_timed_out", [True, False])
def test_exact_search_fails_closed_at_scan_bound_after_ripgrep_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ripgrep_timed_out: bool,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    for name in ("a.txt", "b.txt"):
        (root / name).write_text("needle\n", encoding="utf-8")
    config = _cfg(tmp_path)
    config["search"].update(ripgrep_timeout_seconds=45.0, max_files=1)
    tools = RepositoryTools(config)
    tools._rg = "rg"

    def failed_scan(cmd, **kwargs):
        if ripgrep_timed_out:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"], output=b"./a.txt\0")
        return subprocess.CompletedProcess(cmd, 2, b"", b"file unreadable")

    monkeypatch.setattr(repo_tools_module, "run_hidden", failed_scan)
    reads: list[Path] = []
    read_snapshot = tools._read_snapshot

    def track_read(path, **kwargs):
        reads.append(path)
        return read_snapshot(path, **kwargs)

    monkeypatch.setattr(tools, "_read_snapshot", track_read)
    result = tools.search(str(root), "needle", exact_count=True)

    assert result["success"] is False
    assert result["status_code"] == 503
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert result["results"] == []
    assert reads == []
    assert "1-file scan bound" in result["error"]
    assert ("ripgrep reached its 45-second limit" in result["error"]) is ripgrep_timed_out
    assert ("[search].ripgrep_timeout_seconds" in result["error"]) is ripgrep_timed_out


def test_exact_search_fallback_counts_only_eligible_paths_toward_scan_bound(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "large.txt").write_text("needle\n" * 30, encoding="utf-8")
    (root / "match.txt").write_text("needle\n", encoding="utf-8")
    config = _cfg(tmp_path)
    config["search"].update(max_files=1, use_ripgrep_if_available=False)
    config["rag"]["max_file_bytes"] = 100

    result = RepositoryTools(config).search(str(root), "needle", exact_count=True)

    assert result["success"] is True and result["count_exact"] is True
    assert result["scanned_files"] == result["total_matches"] == 1
    assert [row["path"] for row in result["results"]] == ["match.txt"]


def test_exact_search_skips_oversized_ripgrep_candidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "at-cap.txt").write_bytes(b"needle\n" + b"x" * 93)
    (root / "too-large.txt").write_bytes(b"needle\n" + b"x" * 94)
    config = _cfg(tmp_path)
    config["rag"]["max_file_bytes"] = 100
    tools = RepositoryTools(config)
    if tools._rg is None:
        pytest.skip("ripgrep is required to inspect exact candidates")
    real_run = repo_tools_module.run_hidden
    candidate_outputs: list[bytes] = []

    def record_candidates(command, **kwargs):
        result = real_run(command, **kwargs)
        if command[0] == tools._rg:
            candidate_outputs.append(result.stdout)
        return result

    monkeypatch.setattr(repo_tools_module, "run_hidden", record_candidates)
    result = tools.search(str(root), "needle", exact_count=True, force_include_paths=["too-large.txt"])

    assert result["success"] is True and result["count_exact"] is True
    assert result["total_matches"] == 1
    assert [row["path"] for row in result["results"]] == ["at-cap.txt"]
    output, = candidate_outputs
    assert [Path(raw.decode("utf-8")).name for raw in output.split(b"\0") if raw] == ["at-cap.txt"]


def test_read_snapshot_with_max_bytes_reuses_verified_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    source = tmp_path / "module.py"
    original = b"answer = 42\n"
    updated = b"answer = 43\n"
    source.write_bytes(original)
    original_stat = source.stat()
    real_stat = Path.stat
    real_open = Path.open
    change_time = [100]
    reads: list[Path] = []

    def stable_stat(path: Path, *args, **kwargs):
        if path == source:
            return original_stat
        return real_stat(path, *args, **kwargs)

    def counted_open(path: Path, mode="r", *args, **kwargs):
        if path == source and mode == "rb":
            reads.append(path)
        return real_open(path, mode, *args, **kwargs)

    tools = RepositoryTools(_cfg(tmp_path))
    monkeypatch.setattr(tools, "_windows_change_time", lambda _path: change_time[0])
    monkeypatch.setattr(Path, "stat", stable_stat)
    monkeypatch.setattr(Path, "open", counted_open)

    original_hash, original_lines = tools._read_snapshot(source, max_bytes=64)
    assert original_lines == ["answer = 42"]
    assert reads == [source]

    assert tools._read_snapshot(source, max_bytes=64) == (original_hash, original_lines)
    assert reads == [source]
    assert tools.snapshot_hits == 1

    source.write_bytes(updated)
    change_time[0] += 1
    updated_hash, updated_lines = tools._read_snapshot(source, max_bytes=64)

    assert updated_hash == hashlib.sha256(updated).hexdigest()
    assert updated_lines == ["answer = 43"]
    assert reads == [source, source]


def test_search_paths_reuses_recent_git_inventory(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "module.py"
    source.write_text("needle = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)

    tools = RepositoryTools(_cfg(tmp_path))
    first = tools.search_paths(str(root), "needle", ["module.py"])
    second = tools.search_paths(str(root), "needle", ["module.py"])

    assert first["success"] and second["success"]
    assert tools._git_stats["file_list_misses"] == 1
    assert tools._git_stats["file_list_hits"] == 1
