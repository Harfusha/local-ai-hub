from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from local_ai_hub.opencode_workspace import WorkspaceSnapshotError, create_git_workspace_snapshot, export_workspace_patch
from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        text=True,
    )


def test_workspace_snapshot_copies_dirty_and_untracked_files_into_independent_repository(tmp_path, request):
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "--quiet")
    _git(source, "config", "user.name", "Snapshot test")
    _git(source, "config", "user.email", "snapshot@example.invalid")
    tracked = source / "tracked.py"
    tracked.write_text("base = True\n", encoding="utf-8")
    clean = source / "clean.py"
    clean.write_text("unchanged = True\n", encoding="utf-8")
    _git(source, "add", "tracked.py")
    _git(source, "add", "clean.py")
    _git(source, "commit", "--quiet", "-m", "initial")

    tracked.write_text("base = False\n", encoding="utf-8")
    untracked = source / "new.py"
    untracked.write_text("new_value = 1\n", encoding="utf-8")
    destination = tmp_path / "private-stage" / "workspace"
    snapshot = create_git_workspace_snapshot(source, destination)
    request.addfinalizer(snapshot.close)

    assert snapshot.workspace_root == destination
    assert snapshot.baseline_commit
    assert (destination / "tracked.py").read_text(encoding="utf-8") == "base = False\n"
    assert (destination / "clean.py").read_text(encoding="utf-8") == "unchanged = True\n"
    assert (destination / "new.py").read_text(encoding="utf-8") == "new_value = 1\n"
    assert (destination / ".git").is_dir()
    git_dir = Path(_git(destination, "rev-parse", "--git-dir").stdout.strip())
    if not git_dir.is_absolute():
        git_dir = destination / git_dir
    assert git_dir.resolve().is_relative_to(destination.resolve())
    assert not (git_dir / "objects" / "info" / "alternates").exists()
    assert not os.path.samefile(clean, destination / "clean.py")
    assert _git(destination, "remote").stdout.strip() == ""
    assert tracked.read_text(encoding="utf-8") == "base = False\n"
    assert untracked.read_text(encoding="utf-8") == "new_value = 1\n"


def test_workspace_snapshot_refuses_destination_inside_source_without_creating_it(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "--quiet")
    (source / "tracked.py").write_text("value = 1\n", encoding="utf-8")
    _git(source, "add", "tracked.py")
    _git(source, "-c", "user.name=Snapshot", "-c", "user.email=snapshot@example.invalid", "commit", "--quiet", "-m", "initial")
    destination = source / "private-stage" / "workspace"

    with pytest.raises(WorkspaceSnapshotError, match="outside the source"):
        create_git_workspace_snapshot(source, destination)

    assert not destination.parent.exists()


def test_workspace_snapshot_rejects_project_root_symlink(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "--quiet")
    link = tmp_path / "source-link"
    try:
        link.symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlink creation unavailable")

    with pytest.raises(WorkspaceSnapshotError, match="symbolic links or reparse points"):
        create_git_workspace_snapshot(link, tmp_path / "stage")


def test_workspace_patch_export_includes_changes_and_refuses_stale_source(tmp_path, request):
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "--quiet")
    tracked = source / "tracked.py"
    tracked.write_text("base = True\n", encoding="utf-8")
    _git(source, "add", "tracked.py")
    _git(source, "-c", "user.name=Snapshot", "-c", "user.email=snapshot@example.invalid", "commit", "--quiet", "-m", "initial")
    snapshot = create_git_workspace_snapshot(source, tmp_path / "stage" / "workspace")
    request.addfinalizer(snapshot.close)
    (snapshot.workspace_root / "tracked.py").write_text("base = False\n", encoding="utf-8")
    (snapshot.workspace_root / "generated.py").write_text("answer = 42\n", encoding="utf-8")
    (snapshot.workspace_root / ".git" / "config").write_text("malformed config\n", encoding="utf-8")

    patch = export_workspace_patch(snapshot)

    assert b"tracked.py" in patch and b"base = False" in patch
    assert b"generated.py" in patch and b"answer = 42" in patch
    assert tracked.read_text(encoding="utf-8") == "base = True\n"
    assert export_workspace_patch(snapshot) == patch

    tracked.write_text("operator edit = True\n", encoding="utf-8")
    with pytest.raises(WorkspaceSnapshotError, match="source project changed"):
        export_workspace_patch(snapshot)
    snapshot.close()
    assert not Path(snapshot.host_metadata.name).exists()


def test_workspace_patch_export_detects_same_size_same_mtime_edit(tmp_path, request):
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "--quiet")
    (source / "tracked.py").write_bytes(b"value = 1\n")
    _git(source, "add", "tracked.py")
    _git(source, "-c", "user.name=Snapshot", "-c", "user.email=snapshot@example.invalid", "commit", "--quiet", "-m", "initial")
    snapshot = create_git_workspace_snapshot(source, tmp_path / "stage" / "workspace")
    request.addfinalizer(snapshot.close)
    tracked = snapshot.workspace_root / "tracked.py"
    before = tracked.stat()
    old_mtime = before.st_mtime_ns - 10_000_000_000
    os.utime(tracked, ns=(before.st_atime_ns, old_mtime))
    subprocess.run(
        ["git", f"--git-dir={Path(snapshot.host_metadata.name) / 'git'}",
         f"--work-tree={snapshot.workspace_root}", "update-index", "--refresh"],
        check=True, capture_output=True,
    )
    tracked.write_bytes(b"value = 2\n")
    os.utime(tracked, ns=(before.st_atime_ns, old_mtime))

    assert b"value = 2" in export_workspace_patch(snapshot)


def test_workspace_patch_export_rebuilds_allowlisted_index_for_stat_collision(tmp_path, request):
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "--quiet")
    (source / ".gitignore").write_text("opencode.json\n", encoding="utf-8")
    (source / "tracked.py").write_text("value = 1\n", encoding="utf-8")
    (source / "deleted.txt").write_text("remove me\n", encoding="utf-8")
    (source / "old.txt").write_text("rename me\n", encoding="utf-8")
    _git(source, "add", ".gitignore", "tracked.py", "deleted.txt", "old.txt")
    _git(source, "-c", "user.name=Snapshot", "-c", "user.email=snapshot@example.invalid",
         "commit", "--quiet", "-m", "initial")

    snapshot = create_git_workspace_snapshot(source, tmp_path / "stage" / "workspace")
    request.addfinalizer(snapshot.close)
    workspace = snapshot.workspace_root
    tracked = workspace / "tracked.py"
    baseline_stat = tracked.stat()
    tracked.write_text("value = 2\n", encoding="utf-8")
    os.utime(tracked, ns=(baseline_stat.st_atime_ns, baseline_stat.st_mtime_ns))
    (workspace / "deleted.txt").unlink()
    (workspace / "old.txt").rename(workspace / "new.txt")
    (workspace / "asset.bin").write_bytes(b"\x00\xff\x10\x80")
    (workspace / "opencode.json").write_text('{"private":"runtime"}\n', encoding="utf-8")

    workspace_index = (workspace / ".git" / "index").read_bytes()
    host_index = (Path(snapshot.host_metadata.name) / "git" / "index").read_bytes()
    patch = export_workspace_patch(snapshot)

    assert b"value = 2" in patch
    assert b"deleted.txt" in patch
    assert b"old.txt" in patch and b"new.txt" in patch
    assert b"asset.bin" in patch and b"GIT binary patch" in patch
    assert b"opencode.json" not in patch
    assert (workspace / ".git" / "index").read_bytes() == workspace_index
    assert (Path(snapshot.host_metadata.name) / "git" / "index").read_bytes() == host_index
    assert (source / "tracked.py").read_text(encoding="utf-8") == "value = 1\n"


def test_managed_session_prepares_and_exports_private_workspace(tmp_path, monkeypatch, request):
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "--quiet")
    (source / "tracked.py").write_text("value = 1\n", encoding="utf-8")
    _git(source, "add", "tracked.py")
    _git(source, "-c", "user.name=Snapshot", "-c", "user.email=snapshot@example.invalid", "commit", "--quiet", "-m", "initial")
    stage = tmp_path / "private-stage"
    stage.mkdir()
    session = object.__new__(ManagedAppContainerProcessSession)
    session.stage = stage
    session.state = "created"
    session.processes = []
    session.process_exit_codes = {}
    session.workspace_owner_pid = 11
    session.job_handle = 11
    session.workspace_snapshot = None
    session.workspace_finalized = False
    monkeypatch.setattr("local_ai_hub.opencode_appcontainer.wait_job_object_empty", lambda *_args, **_kwargs: True)

    workspace = session.prepare_workspace(source)
    request.addfinalizer(session.workspace_snapshot.close)
    tracked = workspace / "tracked.py"
    baseline_git = Path(session.workspace_snapshot.host_metadata.name) / "git"
    baseline_git_args = (f"--git-dir={baseline_git}", f"--work-tree={workspace}")
    baseline_mtime = 1_000_000_000
    os.utime(tracked, (baseline_mtime, baseline_mtime))
    _git(workspace, *baseline_git_args, "config", "core.trustctime", "false")
    _git(workspace, *baseline_git_args, "update-index", "--refresh")
    tracked.write_text("value = 2\n", encoding="utf-8")

    assert workspace == stage / "project"
    session.state = "running"
    session.processes = [object()]
    with pytest.raises(RuntimeError, match="child state is live or uncertain"):
        session.export_workspace_patch()
    session.processes = []
    session.state = "exited"
    session.process_exit_codes = {11: 0}

    def failed_save(patch):
        assert b"value = 2" in patch
        # A same-size edit can share the baseline stat metadata on retry.
        os.utime(tracked, (baseline_mtime, baseline_mtime))
        raise OSError("disk unavailable")

    with pytest.raises(OSError, match="disk unavailable"):
        session.export_workspace_patch(failed_save)
    assert not session.workspace_finalized

    saved = []
    assert b"value = 2" in session.export_workspace_patch(saved.append)
    assert len(saved) == 1 and b"value = 2" in saved[0]
    assert session.workspace_finalized


@pytest.mark.parametrize("release", [True, False])
def test_conflict_child_fixture_waits_for_host_release_with_bounded_exit(tmp_path, release):
    from tests.test_opencode_pipe_windows_e2e import _WORKSPACE_CONFLICT_SCRIPT

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the AppContainer child fixture")
    child = subprocess.Popen(
        [node, "-e", _WORKSPACE_CONFLICT_SCRIPT, "10000" if release else "100"],
        cwd=tmp_path, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        ready = tmp_path / "ready.txt"
        deadline = time.monotonic() + 5
        while child.poll() is None and time.monotonic() < deadline:
            try:
                if ready.read_text(encoding="utf-8") == "ready":
                    break
            except FileNotFoundError:
                pass
            time.sleep(0.01)
        assert ready.read_text(encoding="utf-8") == "ready"
        assert (tmp_path / "existing.txt").read_text(encoding="utf-8") == "opencode"
        if release:
            assert child.poll() is None, "child must remain alive until the host completes its edit"
            (tmp_path / "release.txt").write_text("source edit complete", encoding="utf-8")
        assert child.wait(timeout=5) == (0 if release else 124)
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
