from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "rollback_snapshot_under_test", _ROOT / "tools" / "rollback_snapshot.py"
)
assert _SPEC is not None and _SPEC.loader is not None
rollback_snapshot = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(rollback_snapshot)


def _roots(tmp_path: Path) -> dict[str, Path]:
    roots = {}
    for label in ("code", "config", "state"):
        path = tmp_path / f"{label}.bin"
        path.write_bytes(f"original-{label}".encode("utf-8"))
        roots[label] = path
    return roots


def _digests(roots: dict[str, Path]) -> dict[str, str]:
    return {
        label: hashlib.sha256(path.read_bytes()).hexdigest()
        for label, path in roots.items()
    }


def test_restore_rejects_tampered_snapshot_without_changing_originals(tmp_path: Path) -> None:
    roots = _roots(tmp_path)
    original = _digests(roots)
    snapshot = rollback_snapshot.create_snapshot(
        tmp_path / "snapshot",
        roots,
        coverage=("code", "config", "state"),
        service_stopped=True,
    )
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    payload = snapshot / manifest["roots"][1]["payload"]
    payload.write_bytes(b"corrupt partial payload")

    with pytest.raises(rollback_snapshot.SnapshotError, match="integrity check failed"):
        rollback_snapshot.restore_snapshot(
            snapshot,
            roots,
            coverage=("code", "config", "state"),
            service_stopped=True,
        )

    assert _digests(roots) == original
    assert not list(tmp_path.glob(".*.restore-*"))


def test_restore_recovers_snapshot_and_preserves_candidate_state(tmp_path: Path) -> None:
    roots = _roots(tmp_path)
    original = {label: path.read_bytes() for label, path in roots.items()}
    snapshot = rollback_snapshot.create_snapshot(
        tmp_path / "snapshot",
        roots,
        coverage=("code", "config", "state"),
        service_stopped=True,
    )
    for path in roots.values():
        path.write_bytes(b"candidate state")

    preserved = rollback_snapshot.restore_snapshot(
        snapshot,
        roots,
        coverage=("code", "config", "state"),
        service_stopped=True,
    )

    assert {label: path.read_bytes() for label, path in roots.items()} == original
    assert len(preserved) == 3
    assert all(path.read_bytes() == b"candidate state" for path in preserved)


@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
@pytest.mark.parametrize("after_publish", [False, True])
def test_restore_second_root_failure_reverts_all_published_roots_and_allows_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure, after_publish: bool,
) -> None:
    roots = _roots(tmp_path)
    original = _digests(roots)
    snapshot = rollback_snapshot.create_snapshot(
        tmp_path / "snapshot", roots, coverage=roots, service_stopped=True,
    )
    for label, path in roots.items():
        path.write_bytes(f"candidate-{label}".encode())
    candidate = _digests(roots)
    replace = rollback_snapshot.os.replace

    def fail_second_publish(source: Path, target: Path) -> None:
        if target == roots["config"] and ".restore-" in source.name:
            assert roots["code"].read_bytes() == b"original-code"
            assert roots["state"].read_bytes() == b"candidate-state"
            if after_publish:
                replace(source, target)
            raise failure("second root write interrupted")
        replace(source, target)

    with monkeypatch.context() as patch:
        isolated_os = SimpleNamespace(**{**vars(rollback_snapshot.os), "replace": fail_second_publish})
        patch.setattr(rollback_snapshot, "os", isolated_os)
        with pytest.raises(failure, match="second root write interrupted"):
            rollback_snapshot.restore_snapshot(snapshot, roots, coverage=roots, service_stopped=True)

    assert _digests(roots) == candidate
    assert not list(tmp_path.glob(".*.restore-*"))
    assert not list(tmp_path.glob("*.pre-rollback-*"))
    preserved = rollback_snapshot.restore_snapshot(snapshot, roots, coverage=roots, service_stopped=True)
    assert _digests(roots) == original
    assert {path.read_bytes() for path in preserved} == {f"candidate-{label}".encode() for label in roots}


def test_cancelled_partial_snapshot_cleans_up_and_allows_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    roots = _roots(tmp_path)
    original = {label: path.read_bytes() for label, path in roots.items()}
    snapshot_path = tmp_path / "snapshot"
    copy = rollback_snapshot._copy
    calls = 0

    def cancel_after_first_copy(source: Path, destination: Path, kind: str) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt("simulated transfer cancellation")
        copy(source, destination, kind)

    monkeypatch.setattr(rollback_snapshot, "_copy", cancel_after_first_copy)
    with pytest.raises(KeyboardInterrupt, match="simulated transfer cancellation"):
        rollback_snapshot.create_snapshot(
            snapshot_path,
            roots,
            coverage=("code", "config", "state"),
            service_stopped=True,
        )

    assert not snapshot_path.exists()
    assert {label: path.read_bytes() for label, path in roots.items()} == original

    monkeypatch.setattr(rollback_snapshot, "_copy", copy)
    rollback_snapshot.create_snapshot(
        snapshot_path,
        roots,
        coverage=("code", "config", "state"),
        service_stopped=True,
    )
    for path in roots.values():
        path.write_bytes(b"candidate state")

    preserved = rollback_snapshot.restore_snapshot(
        snapshot_path,
        roots,
        coverage=("code", "config", "state"),
        service_stopped=True,
    )

    assert {label: path.read_bytes() for label, path in roots.items()} == original
    assert len(preserved) == 3
    assert all(path.read_bytes() == b"candidate state" for path in preserved)


def test_snapshot_rejects_symlink_root_without_os_symlink_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    fake_link = tmp_path / "state-link"
    roots["state"] = fake_link
    original_is_symlink = Path.is_symlink

    def is_fake_link(path: Path) -> bool:
        return path == fake_link or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", is_fake_link)

    with pytest.raises(rollback_snapshot.SnapshotError, match="snapshot roots cannot pass through"):
        rollback_snapshot.create_snapshot(
            tmp_path / "snapshot",
            roots,
            coverage=("code", "config", "state"),
            service_stopped=True,
        )

    assert not (tmp_path / "snapshot").exists()


def test_snapshot_rejects_junction_ancestor_without_windows_reparse_point(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    junction_parent = tmp_path / "junction-parent"
    junction_parent.mkdir()
    redirected_state = junction_parent / "state.bin"
    redirected_state.write_bytes(b"state")
    roots["state"] = redirected_state
    is_junction = rollback_snapshot._is_junction
    monkeypatch.setattr(
        rollback_snapshot,
        "_is_junction",
        lambda path: path == junction_parent or is_junction(path),
    )

    with pytest.raises(rollback_snapshot.SnapshotError, match="symlinks or junctions"):
        rollback_snapshot.create_snapshot(
            tmp_path / "snapshot",
            roots,
            coverage=("code", "config", "state"),
            service_stopped=True,
        )

    assert not (tmp_path / "snapshot").exists()


def test_snapshot_rejects_physical_windows_junction_ancestor(
    tmp_path: Path,
) -> None:
    import os
    import subprocess

    if os.name != "nt":
        pytest.skip("Windows junctions")

    from local_ai_hub.process_utils import hidden_run_kwargs

    roots = _roots(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_state = outside / "state.bin"
    outside_state.write_bytes(b"outside-state")
    junction = tmp_path / "state-junction"
    created = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
        timeout=10,
        **hidden_run_kwargs(),
    )
    if created.returncode != 0:
        pytest.skip("junction creation unavailable")
    assert rollback_snapshot._is_junction(junction)

    roots["state"] = junction / "state.bin"
    snapshot = tmp_path / "snapshot"
    try:
        with pytest.raises(rollback_snapshot.SnapshotError, match="snapshot roots cannot pass through"):
            rollback_snapshot.create_snapshot(
                snapshot,
                roots,
                coverage=("code", "config", "state"),
                service_stopped=True,
            )

        assert not snapshot.exists()
        assert outside_state.read_bytes() == b"outside-state"
    finally:
        os.rmdir(junction)


def test_snapshot_rejects_physical_junction_nested_in_source_tree(
    tmp_path: Path,
) -> None:
    import os
    import subprocess

    if os.name != "nt":
        pytest.skip("Windows junctions")

    from local_ai_hub.process_utils import hidden_run_kwargs

    roots = _roots(tmp_path)
    code = tmp_path / "code-root"
    code.mkdir()
    (code / "regular.txt").write_bytes(b"ordinary source file")
    roots["code"].unlink()
    roots["code"] = code
    outside = tmp_path / "outside-source"
    outside.mkdir()
    outside_file = outside / "private.txt"
    outside_file.write_bytes(b"synthetic external content")
    junction = code / "linked-data"
    created = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
        timeout=10,
        **hidden_run_kwargs(),
    )
    if created.returncode != 0:
        pytest.skip("junction creation unavailable")
    assert rollback_snapshot._is_junction(junction)

    snapshot = tmp_path / "snapshot"
    try:
        with pytest.raises(rollback_snapshot.SnapshotError, match="directory copy source cannot contain junctions"):
            rollback_snapshot.create_snapshot(
                snapshot,
                roots,
                coverage=("code", "config", "state"),
                service_stopped=True,
            )

        assert not snapshot.exists()
        assert outside_file.read_bytes() == b"synthetic external content"
    finally:
        os.rmdir(junction)


def test_restore_rejects_symlink_payload_without_os_symlink_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    roots = _roots(tmp_path)
    snapshot = rollback_snapshot.create_snapshot(
        tmp_path / "snapshot",
        roots,
        coverage=("code", "config", "state"),
        service_stopped=True,
    )
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    payload = snapshot / manifest["roots"][0]["payload"]
    original_is_symlink = Path.is_symlink

    def is_fake_payload_link(path: Path) -> bool:
        return path == payload or original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", is_fake_payload_link)

    with pytest.raises(rollback_snapshot.SnapshotError, match="snapshot payload cannot pass through"):
        rollback_snapshot.restore_snapshot(
            snapshot,
            roots,
            coverage=("code", "config", "state"),
            service_stopped=True,
        )

    assert {label: path.read_bytes() for label, path in roots.items()} == {
        "code": b"original-code",
        "config": b"original-config",
        "state": b"original-state",
    }


def test_restore_rejects_physical_windows_junction_payload(
    tmp_path: Path,
) -> None:
    import os
    import shutil
    import subprocess

    if os.name != "nt":
        pytest.skip("Windows junctions")

    from local_ai_hub.process_utils import hidden_run_kwargs

    roots = _roots(tmp_path)
    code = tmp_path / "code-root"
    code.mkdir()
    code_section = code / "section"
    code_section.mkdir()
    (code_section / "source.txt").write_bytes(b"same synthetic snapshot content")
    roots["code"].unlink()
    roots["code"] = code
    snapshot = rollback_snapshot.create_snapshot(
        tmp_path / "snapshot",
        roots,
        coverage=("code", "config", "state"),
        service_stopped=True,
    )
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    code_entry = next(entry for entry in manifest["roots"] if entry["name"] == "code")
    payload = snapshot / code_entry["payload"]
    outside = tmp_path / "outside-payload"
    outside.mkdir()
    (outside / "source.txt").write_bytes(b"same synthetic snapshot content")
    junction = payload / "section"
    shutil.rmtree(junction)

    created = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
        timeout=10,
        **hidden_run_kwargs(),
    )
    if created.returncode != 0:
        pytest.skip("junction creation unavailable")
    assert rollback_snapshot._is_junction(junction)

    try:
        with pytest.raises(rollback_snapshot.SnapshotError, match="payload.*reparse|payload.*junction"):
            rollback_snapshot.restore_snapshot(
                snapshot,
                roots,
                coverage=("code", "config", "state"),
                service_stopped=True,
            )

        assert (code_section / "source.txt").read_bytes() == b"same synthetic snapshot content"
        assert (outside / "source.txt").read_bytes() == b"same synthetic snapshot content"
    finally:
        os.rmdir(junction)


def test_windows_junction_reparse_tag_is_recognized_from_lstat_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    junction = tmp_path / "junction"
    junction.mkdir()
    info = SimpleNamespace(
        st_file_attributes=0x0400,
        st_reparse_tag=0xA0000003,
    )
    original_lstat = Path.lstat

    def lstat(path: Path):
        if path == junction:
            return info
        return original_lstat(path)

    monkeypatch.setattr(rollback_snapshot, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(Path, "lstat", lstat)

    assert rollback_snapshot._is_junction(junction) is True

    info.st_reparse_tag = 0xA000000C
    assert rollback_snapshot._is_junction(junction) is False


@pytest.mark.parametrize("failure", ["partial_copy", "payload_changed"])
def test_failed_staging_preserves_originals_and_cleans_partial_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    roots = _roots(tmp_path)
    coverage = ("code", "config", "state")
    snapshot = rollback_snapshot.create_snapshot(
        tmp_path / "snapshot", roots, coverage=coverage, service_stopped=True,
    )
    roots["code"].write_bytes(b"candidate")
    original = _digests(roots)
    copy = rollback_snapshot._copy

    def interrupted_copy(source: Path, destination: Path, kind: str) -> None:
        if source.name == "001":
            if failure == "partial_copy":
                destination.write_bytes(b"partial")
                raise OSError("copy interrupted")
            source.write_bytes(b"changed after manifest verification")
        copy(source, destination, kind)

    monkeypatch.setattr(rollback_snapshot, "_copy", interrupted_copy)
    error = OSError if failure == "partial_copy" else rollback_snapshot.SnapshotError
    with pytest.raises(error, match="copy interrupted|staged restore integrity check failed"):
        rollback_snapshot.restore_snapshot(
            snapshot, roots, coverage=coverage, service_stopped=True,
        )
    assert _digests(roots) == original
    assert not list(tmp_path.glob(".*.restore-*"))
