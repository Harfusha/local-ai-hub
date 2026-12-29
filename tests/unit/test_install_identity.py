from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from local_ai_hub.install_identity import (
    InstallIdentity,
    InstallIdentityError,
    read_install_identity,
    read_state_owner_identity,
    restore_state_owner,
    runtime_install_root,
    state_directory_lease,
    transfer_state_owner,
    validate_runtime_identity,
)


@pytest.mark.skipif(os.name != "nt", reason="Windows 8.3 path expansion")
def test_state_lease_revalidates_its_requested_short_name(tmp_path, monkeypatch):
    from local_ai_hub import install_identity

    canonical = tmp_path / "Runner Account" / "state"
    requested = tmp_path / "RUNNER~1" / "state"
    other = tmp_path / "other"
    other.mkdir()
    directory = install_identity._directory
    resolved = canonical

    def expand_short_name(path, *, create=False):
        # Simulate the runner's 8.3 expansion on volumes with short names disabled.
        return directory(resolved if path == requested else path, create=create)

    monkeypatch.setattr(install_identity, "_directory", expand_short_name)
    with state_directory_lease(requested) as lease:
        assert lease.require_active(requested) == canonical.resolve()
        assert lease.require_active(canonical) == canonical.resolve()
        with pytest.raises(RuntimeError, match="does not cover"):
            lease.require_active(other)
        resolved = other
        with pytest.raises(RuntimeError, match="does not cover"):
            lease.require_active(requested)


@pytest.mark.skipif(os.name != "nt", reason="Windows 8.3 path expansion")
def test_state_migration_with_windows_short_temp_path(tmp_path):
    import ctypes

    from tools.state_migrations import CURRENT_STATE_VERSION, run_state_migrations

    parent = tmp_path / "Runner Account With Spaces"
    parent.mkdir()
    buf = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(parent), buf, len(buf))
    assert 0 < length < len(buf)
    requested = Path(buf.value) / "state"
    if requested == parent / "state":
        pytest.skip("volume does not assign short names")
    with state_directory_lease(requested) as lease:
        assert lease.require_active(requested) == (parent / "state").resolve()
        result = run_state_migrations(requested, create_backup=False, lease=lease)
        assert result["version"] == CURRENT_STATE_VERSION
        assert (parent / "state" / "state_version.json").is_file()


INSTALL_MANIFEST = ".local-ai-hub-install-ownership.json"
STATE_OWNER_MANIFEST = ".local-ai-hub-state-owner.json"

_WINDOWS_LOCK_WORKER = r"""
import sys
import time
from pathlib import Path

src_root, mode, state_value, ready_value, blocked_value = sys.argv[1:]
sys.path.insert(0, src_root)

from local_ai_hub.install_identity import state_directory_lease
from local_ai_hub.supervisor import Supervisor

state_dir = Path(state_value)
ready = Path(ready_value)
blocked = Path(blocked_value)

def supervisor_for_state():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.state_dir = state_dir
    supervisor.lock_guard_path = state_dir / "supervisor.lock.guard"
    supervisor._lock_fd = None
    return supervisor

if mode == "supervisor_hold":
    supervisor = supervisor_for_state()
    if not supervisor._lock_guard():
        raise SystemExit("supervisor guard was not acquired")
    ready.write_text("ready", encoding="utf-8")
    while True:
        time.sleep(0.05)
elif mode == "lease_wait":
    while True:
        try:
            with state_directory_lease(state_dir, timeout=0.0):
                ready.write_text("acquired", encoding="utf-8")
                print("acquired", flush=True)
                break
        except TimeoutError:
            blocked.write_text("blocked", encoding="utf-8")
            time.sleep(0.02)
elif mode == "lease_hold":
    with state_directory_lease(state_dir, timeout=2.0):
        ready.write_text("ready", encoding="utf-8")
        while True:
            time.sleep(0.05)
elif mode == "supervisor_wait":
    supervisor = supervisor_for_state()
    while True:
        if supervisor._lock_guard():
            ready.write_text("acquired", encoding="utf-8")
            print("acquired", flush=True)
            supervisor._unlock_guard()
            break
        blocked.write_text("blocked", encoding="utf-8")
        time.sleep(0.05)
else:
    raise SystemExit(f"unknown worker mode: {mode}")
"""


def _start_windows_lock_worker(
    source_root: Path,
    mode: str,
    state_dir: Path,
    ready_path: Path,
    blocked_path: Path,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            _WINDOWS_LOCK_WORKER,
            str(source_root),
            mode,
            str(state_dir),
            str(ready_path),
            str(blocked_path),
        ],
        cwd=source_root.parent,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_for_worker_marker(
    process: subprocess.Popen[str], marker: Path, *, timeout: float = 10.0
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if marker.exists():
            return
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            pytest.fail(
                f"worker exited before {marker.name}: "
                f"exit={process.returncode}, stdout={stdout!r}, stderr={stderr!r}"
            )
        time.sleep(0.02)
    pytest.fail(f"worker did not create marker: {marker}")


def _terminate_lock_worker(process: subprocess.Popen[str] | None) -> None:
    if process is None:
        return
    if process.poll() is None:
        process.terminate()
    try:
        process.communicate(timeout=5.0)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=5.0)


def _install_root(root: Path, install_id: str) -> InstallIdentity:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    (root / INSTALL_MANIFEST).write_text(
        json.dumps(
            {
                "schema_version": 2,
                "product": "local-ai-hub",
                "install_id": install_id,
                "install_root": str(root),
                "managed_paths": [],
                "external_ownership": [],
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return read_install_identity(root)


def _state_owner_bytes(state_dir: Path, owner: InstallIdentity) -> bytes:
    state_dir = state_dir.resolve()
    return (
        json.dumps(
            {
                "schema_version": 1,
                "product": "local-ai-hub",
                "state_dir": str(state_dir),
                "install_id": owner.install_id,
                "install_root": str(owner.install_root),
            },
            sort_keys=False,
            indent=2,
        )
        + "\n"
    ).encode("utf-8")


def _write_state_owner(state_dir: Path, owner: InstallIdentity) -> bytes:
    state_dir.mkdir(parents=True, exist_ok=True)
    raw = _state_owner_bytes(state_dir, owner)
    (state_dir / STATE_OWNER_MANIFEST).write_bytes(raw)
    return raw


@pytest.mark.parametrize("layout", ["editable", "wheel"])
def test_install_identity_uses_explicit_root_for_editable_and_wheel_layouts(
    tmp_path: Path, layout: str
) -> None:
    root = tmp_path / layout
    package_dir = (
        root / "src" / "local_ai_hub"
        if layout == "editable"
        else root / ".venv" / "Lib" / "site-packages" / "local_ai_hub"
    )
    package_dir.mkdir(parents=True)
    identity = _install_root(root, "install-123")

    assert identity == InstallIdentity("install-123", root.resolve())
    assert identity.install_root == root.resolve()
    with pytest.raises(FrozenInstanceError):
        identity.install_id = "other-install"  # type: ignore[misc]


@pytest.mark.parametrize("layout", ["editable", "wheel"])
def test_runtime_install_root_accepts_launcher_and_matching_explicit_root(
    tmp_path: Path, layout: str
) -> None:
    root = tmp_path / layout
    package_dir = (
        root / "src" / "local_ai_hub"
        if layout == "editable"
        else root / ".venv" / "Lib" / "site-packages" / "local_ai_hub"
    )
    package_dir.mkdir(parents=True)
    launcher_env = {"LOCAL_AI_INSTALL_ROOT": str(root)}

    assert runtime_install_root(environ=launcher_env) == root.resolve()
    assert runtime_install_root(root, environ={}) == root.resolve()
    assert runtime_install_root(root, environ=launcher_env) == root.resolve()

    other_root = tmp_path / "other-install"
    other_root.mkdir()
    with pytest.raises(InstallIdentityError):
        runtime_install_root(
            root, environ={"LOCAL_AI_INSTALL_ROOT": str(other_root)}
        )


def test_read_install_identity_rejects_missing_or_mismatched_manifest(
    tmp_path: Path,
) -> None:
    root = tmp_path / "install"
    root.mkdir()
    with pytest.raises(InstallIdentityError):
        read_install_identity(root)

    identity = _install_root(root, "install-123")
    marker = json.loads((root / INSTALL_MANIFEST).read_text(encoding="utf-8"))
    marker["install_root"] = str(tmp_path / "different-root")
    (root / INSTALL_MANIFEST).write_text(json.dumps(marker), encoding="utf-8")

    with pytest.raises(InstallIdentityError):
        read_install_identity(identity.install_root)


def test_missing_state_owner_is_legacy_only_and_claim_requires_empty_state(
    tmp_path: Path,
) -> None:
    owner = _install_root(tmp_path / "install", "install-123")
    empty_state = tmp_path / "empty-state"

    with state_directory_lease(empty_state) as lease:
        assert lease.empty_at_acquire is True
        assert validate_runtime_identity(lease) is None
        receipt = transfer_state_owner(
            lease, expected_owner=None, new_owner=owner
        )
        assert read_state_owner_identity(empty_state) == owner
        restore_state_owner(lease, receipt)
        assert read_state_owner_identity(empty_state) is None


def test_stale_runtime_markers_do_not_enable_markerless_state_claim(
    tmp_path: Path,
) -> None:
    owner = _install_root(tmp_path / "install", "install-123")
    state_dir = tmp_path / "stale-state"
    state_dir.mkdir()
    stale_markers = (
        "supervisor.pid",
        "supervisor.owner.json",
        "supervisor.status.json",
        "supervisor.lock.guard",
        "hub.pid",
        "hub.owner.json",
    )
    for name in stale_markers:
        (state_dir / name).write_text("stale\n", encoding="utf-8")

    with state_directory_lease(state_dir) as lease:
        assert lease.empty_at_acquire is False
        with pytest.raises(InstallIdentityError):
            transfer_state_owner(lease, expected_owner=None, new_owner=owner)

    assert not (state_dir / STATE_OWNER_MANIFEST).exists()
    assert all(
        (state_dir / name).read_text(encoding="utf-8") == "stale\n"
        for name in stale_markers
    )


def test_populated_markerless_state_fails_closed_for_owner_claim(
    tmp_path: Path,
) -> None:
    owner = _install_root(tmp_path / "install", "install-123")
    state_dir = tmp_path / "populated-state"
    state_dir.mkdir()
    user_data = state_dir / "agent_state.sqlite"
    user_data.write_bytes(b"operator data\x00\x01")

    with state_directory_lease(state_dir) as lease:
        assert lease.empty_at_acquire is False
        assert validate_runtime_identity(lease) is None
        with pytest.raises(InstallIdentityError):
            transfer_state_owner(lease, expected_owner=None, new_owner=owner)

    assert user_data.read_bytes() == b"operator data\x00\x01"
    assert not (state_dir / STATE_OWNER_MANIFEST).exists()


def test_legacy_markerless_state_adoption_requires_same_verified_install_and_rolls_back(
    tmp_path: Path,
) -> None:
    owner = _install_root(tmp_path / "install", "install-123")
    state_dir = tmp_path / "legacy-state"
    state_dir.mkdir()
    user_data = state_dir / "agent_state.sqlite"
    user_data.write_bytes(b"operator data\x00\x01")

    with state_directory_lease(state_dir) as lease:
        receipt = transfer_state_owner(
            lease,
            expected_owner=None,
            new_owner=owner,
            legacy_adoption_owner=owner,
        )
        assert read_state_owner_identity(state_dir) == owner
        assert user_data.read_bytes() == b"operator data\x00\x01"
        restore_state_owner(lease, receipt)

    assert user_data.read_bytes() == b"operator data\x00\x01"
    assert not (state_dir / STATE_OWNER_MANIFEST).exists()


@pytest.mark.parametrize("stale_identity", [False, True], ids=["different-install", "changed-manifest"])
def test_legacy_markerless_state_adoption_rejects_mismatched_or_stale_identity(
    tmp_path: Path, stale_identity: bool,
) -> None:
    owner = _install_root(tmp_path / "install", "install-123")
    legacy_adoption_owner = owner
    new_owner = owner
    if stale_identity:
        manifest_path = owner.install_root / INSTALL_MANIFEST
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["install_id"] = "install-replaced"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        legacy_adoption_owner = _install_root(tmp_path / "other-install", "install-456")

    state_dir = tmp_path / "legacy-state"
    state_dir.mkdir()
    user_data = state_dir / "agent_state.sqlite"
    user_data.write_bytes(b"operator data\x00\x01")

    with state_directory_lease(state_dir) as lease:
        with pytest.raises(InstallIdentityError):
            transfer_state_owner(
                lease,
                expected_owner=None,
                new_owner=new_owner,
                legacy_adoption_owner=legacy_adoption_owner,
            )

    assert user_data.read_bytes() == b"operator data\x00\x01"
    assert not (state_dir / STATE_OWNER_MANIFEST).exists()


def test_claimed_state_requires_explicit_matching_runtime_identity(
    tmp_path: Path,
) -> None:
    install = _install_root(tmp_path / "install", "install-123")
    other_install = _install_root(tmp_path / "other-install", "install-456")
    state_dir = tmp_path / "state"
    _write_state_owner(state_dir, install)

    with state_directory_lease(state_dir) as lease:
        with pytest.raises(InstallIdentityError):
            validate_runtime_identity(lease)
        assert validate_runtime_identity(lease, install_root=install.install_root) == install
        with pytest.raises(InstallIdentityError):
            validate_runtime_identity(lease, install_root=other_install.install_root)


def test_runtime_identity_requires_an_active_state_lease(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    lease = state_directory_lease(state_dir)

    with lease:
        assert validate_runtime_identity(lease) is None

    with pytest.raises(RuntimeError):
        validate_runtime_identity(lease)


def test_state_owner_manifest_mismatch_or_malformed_data_is_rejected(
    tmp_path: Path,
) -> None:
    install = _install_root(tmp_path / "install", "install-123")
    state_dir = tmp_path / "state"
    marker_path = state_dir / STATE_OWNER_MANIFEST
    state_dir.mkdir()
    marker_path.write_text("{not-json", encoding="utf-8")

    with pytest.raises(InstallIdentityError):
        read_state_owner_identity(state_dir)

    marker_path.write_bytes(
        _state_owner_bytes(
            state_dir,
            InstallIdentity("different-id", install.install_root),
        )
    )
    with pytest.raises(InstallIdentityError):
        read_state_owner_identity(state_dir)


def test_transfer_and_restore_preserve_exact_previous_manifest_bytes(
    tmp_path: Path,
) -> None:
    old_owner = _install_root(tmp_path / "old-install", "old-install-id")
    new_owner = _install_root(tmp_path / "new-install", "new-install-id")
    state_dir = tmp_path / "state"
    original_bytes = _write_state_owner(state_dir, old_owner)
    marker_path = state_dir / STATE_OWNER_MANIFEST

    with state_directory_lease(state_dir) as lease:
        receipt = transfer_state_owner(
            lease, expected_owner=old_owner, new_owner=new_owner
        )
        assert read_state_owner_identity(state_dir) == new_owner
        restore_state_owner(lease, receipt)

    assert marker_path.read_bytes() == original_bytes
    assert read_state_owner_identity(state_dir) == old_owner


def test_restore_refuses_compare_and_swap_conflict_without_overwriting_it(
    tmp_path: Path,
) -> None:
    old_owner = _install_root(tmp_path / "old-install", "old-install-id")
    new_owner = _install_root(tmp_path / "new-install", "new-install-id")
    concurrent_owner = _install_root(tmp_path / "concurrent-install", "concurrent-id")
    state_dir = tmp_path / "state"
    _write_state_owner(state_dir, old_owner)
    marker_path = state_dir / STATE_OWNER_MANIFEST

    with state_directory_lease(state_dir) as lease:
        receipt = transfer_state_owner(
            lease, expected_owner=old_owner, new_owner=new_owner
        )
        conflicting_bytes = _state_owner_bytes(state_dir, concurrent_owner)
        marker_path.write_bytes(conflicting_bytes)

        with pytest.raises(InstallIdentityError):
            restore_state_owner(lease, receipt)
        assert marker_path.read_bytes() == conflicting_bytes


@pytest.mark.skipif(os.name != "nt", reason="Windows byte-lock interoperability")
def test_supervisor_guard_and_state_lease_exclude_across_process_termination(
    tmp_path: Path,
) -> None:
    source_root = Path(__file__).resolve().parents[2] / "src"
    directions = (
        ("supervisor-holds", "supervisor_hold", "lease_wait"),
        ("lease-holds", "lease_hold", "supervisor_wait"),
    )

    for name, holder_mode, contender_mode in directions:
        phase = tmp_path / name
        state_dir = phase / "state"
        state_dir.mkdir(parents=True)
        holder_ready = phase / "holder.ready"
        contender_blocked = phase / "contender.blocked"
        contender_acquired = phase / "contender.acquired"
        holder = _start_windows_lock_worker(
            source_root, holder_mode, state_dir, holder_ready, phase / "unused.blocked"
        )
        contender: subprocess.Popen[str] | None = None
        try:
            _wait_for_worker_marker(holder, holder_ready)
            contender = _start_windows_lock_worker(
                source_root,
                contender_mode,
                state_dir,
                contender_acquired,
                contender_blocked,
            )
            _wait_for_worker_marker(contender, contender_blocked)
            assert not contender_acquired.exists()

            _terminate_lock_worker(holder)
            holder = None
            _wait_for_worker_marker(contender, contender_acquired)
            stdout, stderr = contender.communicate(timeout=5.0)
            assert contender.returncode == 0, stderr
            assert stdout.strip() == "acquired"
        finally:
            _terminate_lock_worker(holder)
            _terminate_lock_worker(contender)


def test_supervisor_acquire_validates_state_owner_before_publishing_process_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from local_ai_hub import supervisor as supervisor_module

    current_pid = os.getpid()

    def owner_record(pid: int, state_dir: Path, role: str) -> dict[str, object]:
        return {
            "pid": pid,
            "executable": "python",
            "creation_identity": "test-process",
            "creation_identity_type": "test",
            "state_dir": str(Path(state_dir).resolve()),
            "role": role,
        }

    monkeypatch.setattr(
        supervisor_module,
        "process_owner_record",
        owner_record,
    )
    monkeypatch.setattr(
        supervisor_module,
        "process_owner_state",
        lambda owner, state_dir, role: (
            "owned"
            if isinstance(owner, dict)
            and owner.get("pid") == current_pid
            and owner.get("state_dir") == str(Path(state_dir).resolve())
            and owner.get("role") == role
            else "unknown"
        ),
    )

    scenarios = (
        ("markerless", None, None, True),
        ("claimed-matching", "install", "install", True),
        ("claimed-missing-root", "install", None, False),
        ("claimed-mismatching-root", "install", "other-install", False),
    )
    for name, state_owner_name, runtime_root_name, expected in scenarios:
        state_dir = tmp_path / name / "state"
        state_dir.parent.mkdir(parents=True)
        state_owner = None
        if state_owner_name is not None:
            state_owner = _install_root(
                tmp_path / name / state_owner_name, f"{name}-owner"
            )
            _write_state_owner(state_dir, state_owner)

        if runtime_root_name is None:
            monkeypatch.delenv("LOCAL_AI_INSTALL_ROOT", raising=False)
        elif runtime_root_name == state_owner_name:
            assert state_owner is not None
            monkeypatch.setenv(
                "LOCAL_AI_INSTALL_ROOT", str(state_owner.install_root)
            )
        else:
            runtime_root = _install_root(
                tmp_path / name / runtime_root_name,
                f"{name}-{runtime_root_name}",
            )
            monkeypatch.setenv("LOCAL_AI_INSTALL_ROOT", str(runtime_root.install_root))

        supervisor = supervisor_module.Supervisor.__new__(supervisor_module.Supervisor)
        supervisor.state_dir = state_dir
        supervisor.pid_path = state_dir / "supervisor.pid"
        supervisor.owner_path = state_dir / "supervisor.owner.json"
        supervisor.lock_path = state_dir / "supervisor.lock"
        supervisor.lock_guard_path = state_dir / "supervisor.lock.guard"
        supervisor._lock_fd = None

        try:
            acquired = supervisor.acquire()
            assert acquired is expected, name
            if acquired:
                assert supervisor.pid_path.read_text(encoding="utf-8") == str(current_pid)
                assert json.loads(supervisor.owner_path.read_text(encoding="utf-8"))["pid"] == current_pid
                assert supervisor.lock_path.exists()
                supervisor.release_lock()
            else:
                assert not supervisor.pid_path.exists()
                assert not supervisor.owner_path.exists()
                assert not supervisor.lock_path.exists()
                with state_directory_lease(state_dir, timeout=0.0) as lease:
                    assert lease.active
        finally:
            if getattr(supervisor, "_state_directory_lease", None) is not None:
                supervisor._unlock_guard()
