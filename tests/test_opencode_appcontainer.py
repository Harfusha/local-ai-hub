from __future__ import annotations

import ctypes
import os
import stat
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.opencode_appcontainer import (
    AppContainerCleanupError,
    ManagedAppContainerProcessSession,
    build_environment_block,
    file_info_identity,
)
from local_ai_hub.opencode_workspace import GitWorkspaceSnapshot


@pytest.mark.skipif(os.name != "nt", reason="Windows read-only attribute")
@pytest.mark.parametrize("hardlinked", [False, True])
def test_stage_cleanup_handles_readonly_files_without_touching_hardlinks(tmp_path, monkeypatch, hardlinked):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    session = ManagedAppContainerProcessSession.__new__(ManagedAppContainerProcessSession)
    session.profile = SimpleNamespace(name="LAH-OC-" + "A" * 32)
    session.stage = (tmp_path / "Packages" / session.profile.name / "AC" / "Temp" / ("workspace-" + "b" * 32))
    blob = session.stage / "project" / ".git" / "objects" / "01" / "object"
    blob.parent.mkdir(parents=True)
    original = tmp_path / "outside-stage"
    if hardlinked:
        original.write_bytes(b"outside object")
        os.link(original, blob)
    else:
        blob.write_bytes(b"staged object")
    blob.chmod(stat.S_IREAD)

    try:
        if hardlinked:
            with pytest.raises(AppContainerCleanupError, match="stage cleanup could not be confirmed"):
                session._remove_session_stage(remove=True)
            assert original.read_bytes() == b"outside object"
            assert original.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
            assert blob.is_file()
        else:
            assert session._remove_session_stage(remove=True)
            assert not session.stage.exists()
    finally:
        if blob.is_file():
            blob.chmod(stat.S_IWRITE)


def test_explicit_environment_block_is_sorted_and_double_terminated():
    buffer, pointer = build_environment_block({"PATH": "C:\\Windows", "TEMP": "C:\\Temp"})
    assert "".join(buffer[:len(buffer)]) == "PATH=C:\\Windows\0TEMP=C:\\Temp\0\0"
    assert len(buffer) > 1


@pytest.mark.parametrize("environment", [
    {"PATH": "ok", "AWS_SECRET_ACCESS_KEY": "secret"},
    {"PATH": "bad\0value"},
    {"=C:": "drive-current-directory"},
])
def test_environment_block_rejects_secrets_and_malformed_entries(environment):
    with pytest.raises(ValueError):
        build_environment_block(environment)


def test_bridge_environment_is_separate_and_requires_session_secret(tmp_path):
    pipe_name = r"\\.\pipe\lah-opencode-0123456789abcdef0123456789abcdef"
    secret = "ab" * 32
    with pytest.raises(ValueError, match="not allowed"):
        build_environment_block({"LOCAL_AI_PIPE_SECRET": secret})
    with pytest.raises(ValueError, match="256-bit secret"):
        build_environment_block({"LOCAL_AI_PIPE_NAME": pipe_name}, bridge_client=True)
    buffer, _ = build_environment_block({
        "LOCAL_AI_PIPE_NAME": pipe_name,
        "LOCAL_AI_PIPE_SECRET": secret,
        "LOCAL_AI_PIPE_PORT_FILE": str(tmp_path / "bridge.port"),
    }, bridge_client=True)
    assert "".join(buffer[:len(buffer)]).count("LOCAL_AI_PIPE_SECRET=") == 1


def test_session_port_is_allowed_for_opencode_but_pipe_secret_is_not():
    buffer, _ = build_environment_block({"PATH": "C:\\Windows", "LOCAL_AI_PIPE_PORT": "43125"})
    assert "LOCAL_AI_PIPE_PORT=43125" in "".join(buffer[:len(buffer)])
    with pytest.raises(ValueError, match="not allowed"):
        build_environment_block({"LOCAL_AI_PIPE_SECRET": "ab" * 32})


def test_session_injects_verified_bridge_port_without_pipe_secret(monkeypatch):
    session = ManagedAppContainerProcessSession.__new__(ManagedAppContainerProcessSession)
    session.bridge_pid = 41
    monkeypatch.setattr(session, "wait_bridge_port", lambda: 43125)
    observed = {}

    def launch(application, arguments, environment, *, bridge_client):
        observed.update(application=application, arguments=arguments, environment=dict(environment), bridge_client=bridge_client)
        return 42

    monkeypatch.setattr(session, "_launch", launch)
    assert session.launch("opencode.exe", ["run"], {"PATH": r"C:\Windows"}) == 42
    assert observed == {
        "application": "opencode.exe", "arguments": ["run"],
        "environment": {"PATH": r"C:\Windows", "LOCAL_AI_PIPE_PORT": "43125"},
        "bridge_client": False,
    }
    with pytest.raises(ValueError, match="supplied by the session"):
        session.launch("opencode.exe", [], {"LOCAL_AI_PIPE_PORT": "43125"})

def test_appcontainer_primitives_fail_closed_off_windows():
    if os.name == "nt" and sys.platform.startswith("win"):
        pytest.skip("Windows-native behavior covered by the Windows integration test")
    from local_ai_hub.opencode_appcontainer import AppContainerProfile

    with pytest.raises(OSError, match="Windows-only"):
        AppContainerProfile.create()
def test_file_info_identity_uses_volume_and_file_index_fields():
    first = [0, None, None, None, 11, 0, 8, 2, 3, 4]
    replacement = [0, None, None, None, 11, 0, 8, 2, 3, 5]

    assert file_info_identity(first) == (11, 3, 4)
    assert file_info_identity(replacement) == (11, 3, 5)


@pytest.mark.parametrize("exit_codes,job_empty,error", [
    ({}, True, "successful child exits"),
    ({12: 0}, True, "successful child exits"),
    ({11: 1}, True, "successful child exits"),
    ({11: 0}, False, "Job is not empty"),
])
def test_workspace_export_fails_closed(monkeypatch, exit_codes, job_empty, error):
    import local_ai_hub.opencode_appcontainer as appcontainer

    session = object.__new__(ManagedAppContainerProcessSession)
    session.workspace_snapshot = Mock(spec=GitWorkspaceSnapshot)
    session.workspace_finalized = False
    session.workspace_owner_pid = 11
    session.process_exit_codes = exit_codes
    session.processes = []
    session.job_handle = 99
    session.state = "exited"
    export = Mock()
    monkeypatch.setattr(appcontainer, "export_workspace_patch", export)
    monkeypatch.setattr(appcontainer, "wait_job_object_empty", lambda *_args, **_kwargs: job_empty)

    with pytest.raises(RuntimeError, match=error):
        session.export_workspace_patch()

    assert not session.workspace_finalized
    export.assert_not_called()


def _cleanup_session(tmp_path, *, workspace_snapshot=None):
    profile_name = "LAH-OC-0123456789ABCDEF0123456789ABCDEF"
    stage = tmp_path / "Packages" / profile_name / "AC" / "Temp" / (
        "workspace-0123456789abcdef0123456789abcdef"
    )
    stage.mkdir(parents=True)
    session = object.__new__(ManagedAppContainerProcessSession)
    session.profile = type("Profile", (), {"name": profile_name, "close": lambda self: None})()
    session.stage = stage
    session.stage_handle = None
    session.job_handle = 0
    session.state = "exited"
    session.pipe_thread = None
    session.pipe_listener = None
    session.secret = b"s" * 32
    session.workspace_snapshot = workspace_snapshot
    session.workspace_owner_pid = 11 if workspace_snapshot is not None else None
    session.workspace_finalized = False
    session.bridge_port_path = stage / "bridge-0123456789abcdef0123456789abcdef.port"
    (stage / "opencode.json").write_text('{"secret":"temporary"}', encoding="utf-8")
    session.bridge_port_path.write_text("12345", encoding="ascii")
    return session


def test_session_close_deletes_clean_stage_and_session_secret_files(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    session = _cleanup_session(tmp_path)

    session.close()

    assert session.secret == b""
    assert session.state == "closed"
    assert not session.stage.exists()


def test_session_close_preserves_unfinalized_workspace_but_removes_secret_files(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    session = _cleanup_session(tmp_path, workspace_snapshot=object())
    recoverable = session.stage / "work.txt"
    recoverable.write_text("keep", encoding="utf-8")

    session.close()

    assert session.secret == b""
    assert session.state == "recovery_required"
    assert recoverable.read_text(encoding="utf-8") == "keep"
    assert list(session.stage.iterdir()) == [recoverable]


def test_timed_out_owner_cancels_all_children_and_preserves_unexportable_workspace(monkeypatch, tmp_path):
    import local_ai_hub.opencode_appcontainer as appcontainer

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    snapshot = Mock(spec=GitWorkspaceSnapshot)
    session = _cleanup_session(tmp_path, workspace_snapshot=snapshot)
    owner = Mock(pid=11)
    owner.wait.side_effect = TimeoutError("child deadline elapsed")
    relay = Mock(pid=12)
    session.state = "running"
    session.job_handle = 99
    session.processes = [owner, relay]
    session.process = owner
    session.process_exit_codes = {}
    recoverable = session.stage / "partial.txt"
    recoverable.write_text("unfinished work", encoding="utf-8")
    terminate = Mock(return_value=True)
    monkeypatch.setattr(appcontainer, "terminate_job_object", terminate)
    monkeypatch.setattr(appcontainer, "wait_job_object_empty", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(appcontainer, "close_job_object", lambda _job: True)

    with pytest.raises(TimeoutError, match="child deadline"):
        session.wait_child(11, 100)

    terminate.assert_called_once_with(99)
    owner.close.assert_called_once()
    relay.close.assert_called_once()
    assert session.state == "cancelled" and session.processes == []
    assert session.process_exit_codes == {}
    with pytest.raises(RuntimeError, match="successful child exits"):
        session.export_workspace_patch()
    assert not session.workspace_finalized

    session.close()

    assert session.state == "recovery_required"
    assert recoverable.read_text(encoding="utf-8") == "unfinished work"
    assert not session.secret and session.job_handle == 0
    assert not (session.stage / "opencode.json").exists()
    assert not session.bridge_port_path.exists()
