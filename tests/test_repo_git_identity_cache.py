from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import threading
import time

import pytest

from local_ai_hub.process_utils import clean_git_env, hidden_run_kwargs
from local_ai_hub.repo_git_identity import cached_git_checkout_generation
from local_ai_hub.repo_plan.storage import _git_checkout_generation
from local_ai_hub.split_changes import _git_snapshot_metadata


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        timeout=10,
        env=clean_git_env(),
        **hidden_run_kwargs(text=True),
    )
    return result.stdout.strip()


def _repository(root: Path) -> None:
    root.mkdir()
    subprocess.run(
        ["git", "init", "--quiet", str(root)],
        check=True,
        capture_output=True,
        timeout=10,
        env=clean_git_env(),
        **hidden_run_kwargs(text=True),
    )
    _git(root, "config", "user.name", "Cache Fixture")
    _git(root, "config", "user.email", "cache-fixture@example.invalid")
    (root / "value.txt").write_text("one\n", encoding="utf-8")
    _git(root, "add", "value.txt")
    _git(root, "commit", "--quiet", "-m", "initial")


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_cached_checkout_probe_reuses_unchanged_identity_and_invalidates_ref(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    _repository(root)
    calls = 0

    def probe(path: Path):
        nonlocal calls
        calls += 1
        return _git_checkout_generation(path)

    first = cached_git_checkout_generation(root, probe)
    assert first is not None
    assert cached_git_checkout_generation(root, probe) == first
    assert calls == 1

    (root / "value.txt").write_text("two\n", encoding="utf-8")
    _git(root, "add", "value.txt")
    _git(root, "commit", "--quiet", "-m", "second")
    second = cached_git_checkout_generation(root, probe)
    assert second is not None and second != first
    assert calls == 2


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_uncertain_worktree_config_falls_back_to_git_probe(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repository(root)
    (root / ".git" / "config.worktree").write_text("[core]\n", encoding="utf-8")
    calls = 0

    def probe(path: Path):
        nonlocal calls
        calls += 1
        return _git_checkout_generation(path)

    first = cached_git_checkout_generation(root, probe)
    second = cached_git_checkout_generation(root, probe)
    assert first == second
    assert calls == 2


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_detached_head_identity_is_cached_and_invalidated(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repository(root)
    _git(root, "checkout", "--quiet", "--detach")
    calls = 0

    def probe(path: Path):
        nonlocal calls
        calls += 1
        return _git_checkout_generation(path)

    first = cached_git_checkout_generation(root, probe)
    assert first is not None and first[3] == ""
    assert cached_git_checkout_generation(root, probe) == first
    assert calls == 1

    _git(root, "commit", "--quiet", "--allow-empty", "-m", "detached update")
    second = cached_git_checkout_generation(root, probe)
    assert second is not None and second != first
    assert calls == 2


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_packed_branch_ref_uses_authoritative_probe_each_time(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repository(root)
    _git(root, "pack-refs", "--all")
    calls = 0

    def probe(path: Path):
        nonlocal calls
        calls += 1
        return _git_checkout_generation(path)

    first = cached_git_checkout_generation(root, probe)
    assert first is not None
    assert cached_git_checkout_generation(root, probe) == first
    assert calls == 2


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_concurrent_checkout_identity_reads_share_one_probe(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repository(root)
    calls = 0
    call_lock = threading.Lock()

    def probe(path: Path):
        nonlocal calls
        with call_lock:
            calls += 1
        time.sleep(0.02)
        return _git_checkout_generation(path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(lambda _index: cached_git_checkout_generation(root, probe), range(8))
        )
    assert all(result is not None for result in results)
    assert all(result == results[0] for result in results)
    assert calls == 1


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_change_snapshot_metadata_cache_reuses_checkout_and_invalidates_git_index(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _repository(root)
    calls: list[tuple[str, ...]] = []

    def git(*args: str, **_kwargs) -> bytes:
        calls.append(tuple(args))
        return subprocess.check_output(
            ["git", "-C", str(root), *args], timeout=10, env=clean_git_env(),
            **hidden_run_kwargs(text=False),
        )

    first = _git_snapshot_metadata(git, root, cacheable=True)
    first_call_count = len(calls)
    assert first_call_count > 0
    assert _git_snapshot_metadata(git, root, cacheable=True) == first
    assert len(calls) == first_call_count

    (root / "value.txt").write_text("staged change\n", encoding="utf-8")
    _git(root, "add", "value.txt")
    updated = _git_snapshot_metadata(git, root, cacheable=True)
    assert len(calls) > first_call_count
    assert updated["index_digest"] != first["index_digest"]
