from __future__ import annotations

import ctypes
import os
import sys

import pytest

from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession, build_environment_block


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


def test_bridge_environment_is_separate_and_requires_session_secret():
    pipe_name = r"\\.\pipe\lah-opencode-0123456789abcdef0123456789abcdef"
    secret = "ab" * 32
    with pytest.raises(ValueError, match="not allowed"):
        build_environment_block({"LOCAL_AI_PIPE_SECRET": secret})
    with pytest.raises(ValueError, match="256-bit secret"):
        build_environment_block({"LOCAL_AI_PIPE_NAME": pipe_name}, bridge_client=True)
    buffer, _ = build_environment_block({
        "LOCAL_AI_PIPE_NAME": pipe_name,
        "LOCAL_AI_PIPE_SECRET": secret,
        "LOCAL_AI_PIPE_PORT_FILE": r"C:\Users\test\bridge.port",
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
