from __future__ import annotations

import json
import multiprocessing
from pathlib import Path

import pytest
from local_ai_hub.state_lifecycle import (
    CURRENT_STATE_VERSION,
    STATE_VERSION_FILE,
    ensure_state_version,
    read_state_version,
    write_state_version,
)


def test_fresh_directory_initialization(tmp_path: Path):
    state_dir = tmp_path / "fresh_state"
    res = ensure_state_version(state_dir, target_version=6)

    assert res["status"] == "initialized"
    assert res["version"] == 6
    assert res["wiped"] is False
    assert (state_dir / STATE_VERSION_FILE).is_file()
    assert read_state_version(state_dir) == 6
    assert json.loads((state_dir / STATE_VERSION_FILE).read_text(encoding="utf-8"))["clean_slate_wiped"] is False


def test_existing_version_preserved_without_wiping(tmp_path: Path):
    state_dir = tmp_path / "v6_state"
    state_dir.mkdir(parents=True)
    write_state_version(state_dir, version=6)
    dummy_db = state_dir / "cache.sqlite"
    dummy_db.write_bytes(b"some cache")

    res = ensure_state_version(state_dir, target_version=6)
    assert res["status"] == "current"
    assert res["wiped"] is False
    assert dummy_db.exists()
    assert dummy_db.read_bytes() == b"some cache"


@pytest.mark.parametrize("stored_version", [None, 5])
def test_version_mismatch_fails_closed_without_deleting_any_state(tmp_path: Path, stored_version: int | None):
    state_dir = tmp_path / "legacy_state"
    state_dir.mkdir(parents=True)
    durable_files = (
        "agent_state.sqlite",
        "workspace_memory.sqlite3",
        "artifacts.sqlite3",
        "evidence.sqlite3",
        "work_orders.sqlite3",
        "work_fencing.sqlite3",
    )
    before = {}
    for name in (*durable_files, "cache.sqlite", "unknown.sqlite"):
        path = state_dir / name
        before[name] = f"preserve:{name}".encode()
        path.write_bytes(before[name])
    diagnostic = state_dir / "diagnostics"
    diagnostic.mkdir()
    (diagnostic / "diag.json").write_text("preserve", encoding="utf-8")
    if stored_version is not None:
        write_state_version(state_dir, version=stored_version)
    marker_before = (state_dir / STATE_VERSION_FILE).read_bytes() if stored_version is not None else None

    with pytest.raises(RuntimeError) as error:
        ensure_state_version(state_dir, target_version=6)

    message = str(error.value)
    assert "refusing startup without changing state" in message
    assert "supported setup/update workflow" in message
    assert "docs/INSTALLER_RECOVERY.md" in message
    assert "offline state conversion" not in message
    assert {name: (state_dir / name).read_bytes() for name in before} == before
    assert (diagnostic / "diag.json").read_text(encoding="utf-8") == "preserve"
    if marker_before is None:
        assert not (state_dir / STATE_VERSION_FILE).exists()
    else:
        assert (state_dir / STATE_VERSION_FILE).read_bytes() == marker_before


def test_newer_state_version_rejection_does_not_recommend_conversion(tmp_path: Path):
    state_dir = tmp_path / "newer_state"
    state_dir.mkdir()
    write_state_version(state_dir, version=7)
    durable = state_dir / "agent_state.sqlite3"
    durable.write_bytes(b"preserve newer state")
    marker_before = (state_dir / STATE_VERSION_FILE).read_bytes()

    with pytest.raises(RuntimeError) as error:
        ensure_state_version(state_dir, target_version=6)

    message = str(error.value)
    assert "newer than supported version 6" in message
    assert "downgrade is not supported" in message
    assert "Hub version that supports this state version" in message
    assert "offline state conversion" not in message
    assert durable.read_bytes() == b"preserve newer state"
    assert (state_dir / STATE_VERSION_FILE).read_bytes() == marker_before


def test_version_mismatch_diagnostic_bounds_unexpected_file_inventory(tmp_path: Path):
    state_dir = tmp_path / "large_legacy_state"
    state_dir.mkdir()
    write_state_version(state_dir, version=11)
    for index in range(100):
        (state_dir / f"unexpected-{index:03}.lock").touch()

    with pytest.raises(RuntimeError) as error:
        ensure_state_version(state_dir, target_version=13)

    message = str(error.value)
    assert "unexpected_count=100" in message
    assert "unexpected_sample" in message
    assert "unexpected-000.lock" in message
    assert "unexpected-099.lock" not in message
    assert "supported setup/update workflow" in message
    assert len(message) < 700
    assert read_state_version(state_dir) == 11


def test_bootstrap_supervisor_files_allowed(tmp_path: Path):
    state_dir = tmp_path / "bootstrap_state"
    state_dir.mkdir(parents=True)
    # Simulate files created by supervisor before hub initializes state_version.json
    (state_dir / "supervisor.log").write_text("starting", encoding="utf-8")
    (state_dir / "supervisor.pid").write_text("12345", encoding="utf-8")
    (state_dir / "supervisor.lock").write_text("lock", encoding="utf-8")
    (state_dir / "supervisor.lock.guard").write_text("guard", encoding="utf-8")
    (state_dir / "supervisor.owner.json").write_text("{}", encoding="utf-8")
    (state_dir / "supervisor.status.json").write_text("{}", encoding="utf-8")
    logs_dir = state_dir / "logs"
    logs_dir.mkdir()
    (logs_dir / "hub_stderr.log").write_text("err", encoding="utf-8")

    res = ensure_state_version(state_dir, target_version=6)
    assert res["status"] == "initialized"
    assert res["version"] == 6
    assert (state_dir / STATE_VERSION_FILE).is_file()


def _initialize_state_version_in_process(state_dir: str, version: int, barrier, results) -> None:
    barrier.wait(timeout=10)
    results.put(ensure_state_version(state_dir, target_version=version)["status"])


@pytest.mark.parametrize("version", [6, CURRENT_STATE_VERSION])
def test_concurrent_first_start_initializes_state_once(tmp_path: Path, version: int):
    state_dir = tmp_path / "concurrent_state"
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    results = context.Queue()
    processes = [
        context.Process(target=_initialize_state_version_in_process, args=(str(state_dir), version, barrier, results))
        for _ in range(2)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
    try:
        assert all(process.exitcode == 0 for process in processes)
        assert sorted(results.get(timeout=2) for _ in processes) == ["current", "initialized"]
        assert read_state_version(state_dir) == version
        if version == CURRENT_STATE_VERSION:
            from local_ai_hub.change_snapshot_sessions import DATABASE_NAME, verify_schema

            assert verify_schema(state_dir / DATABASE_NAME)
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)
        results.close()


def test_fresh_initialization_failure_does_not_publish_current_marker(tmp_path: Path, monkeypatch):
    from local_ai_hub import change_snapshot_sessions

    state = tmp_path / "state"

    def fail_provisioning(_database):
        raise OSError("injected disk write failure")

    monkeypatch.setattr(change_snapshot_sessions, "create_schema", fail_provisioning)
    with pytest.raises(OSError, match="injected disk write failure"):
        ensure_state_version(state)
    assert read_state_version(state) is None


def _activation_startup_worker(state_dir: str, started, results) -> None:
    from local_ai_hub.state_paths import configured_state_dir

    started.set()
    root = configured_state_dir({"server": {"state_dir": state_dir}})
    results.put(ensure_state_version(root, target_version=6)["status"])


def test_startup_waits_during_state_activation(tmp_path: Path) -> None:
    from local_ai_hub.state_lifecycle import state_activation_lock

    state = tmp_path / "state"
    candidate = tmp_path / "candidate"
    write_state_version(candidate, version=6)
    (candidate / "cache.sqlite").write_bytes(b"preserve")
    ctx = multiprocessing.get_context("spawn")
    started = ctx.Event()
    results = ctx.Queue()
    process = ctx.Process(target=_activation_startup_worker, args=(str(state), started, results))
    try:
        with state_activation_lock(state):
            process.start()
            assert started.wait(timeout=15)
            import time
            time.sleep(0.2)
            assert not state.exists()
            candidate.rename(state)
        process.join(timeout=15)
        assert process.exitcode == 0
        assert results.get(timeout=2) == "current"
        assert (state / "cache.sqlite").read_bytes() == b"preserve"
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=2)
        results.close()


def test_interrupted_activation_refuses_empty_startup(tmp_path: Path) -> None:
    state = tmp_path / "state"
    original = tmp_path / ".state.pre-migration-123"
    original.mkdir()
    write_state_version(original, version=6)
    (original / "cache.sqlite").write_bytes(b"preserve")
    with pytest.raises(RuntimeError, match="Interrupted state activation"):
        ensure_state_version(state, target_version=6)
    assert read_state_version(state) is None
    assert (original / "cache.sqlite").read_bytes() == b"preserve"
def test_activation_lock_retries_only_contention_with_deadline(monkeypatch):
    import errno
    from types import SimpleNamespace
    import pytest
    from local_ai_hub import state_lifecycle

    now = [0.0]
    monkeypatch.setattr(state_lifecycle, "time", SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds)))
    attempts = []

    def busy():
        attempts.append(now[0])
        raise BlockingIOError(errno.EAGAIN, "busy")

    with pytest.raises(TimeoutError):
        state_lifecycle._acquire_state_lock(busy, timeout=0.1)
    assert len(attempts) >= 2 and now[0] == pytest.approx(0.1)

    def broken():
        raise OSError(errno.EIO, "disk error")

    with pytest.raises(OSError, match="disk error"):
        state_lifecycle._acquire_state_lock(broken, timeout=1)
