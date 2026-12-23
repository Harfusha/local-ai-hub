from __future__ import annotations

import os
import socket
import sys
from types import SimpleNamespace
import pytest

import local_ai_hub.process_utils as process_utils
from local_ai_hub.process_utils import find_listening_pid


def test_find_listening_pid_invalid_port():
    assert find_listening_pid(0) is None
    assert find_listening_pid(-1) is None


def test_find_listening_pid_ipv4():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        assert find_listening_pid(port) == os.getpid()
    finally:
        sock.close()

    # Once closed, should no longer find this PID
    # (or port is unused, so None)
    assert find_listening_pid(port) is None or find_listening_pid(port) != os.getpid()


def test_find_listening_pid_ipv6():
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    except OSError:
        pytest.skip("IPv6 not supported on this host")
    try:
        sock.bind(("::1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        assert find_listening_pid(port) == os.getpid()
    finally:
        sock.close()


def test_find_listening_pid_windows_no_subprocess(monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows only test")

    import subprocess

    def forbidden_run(*args, **kwargs):
        raise AssertionError(f"subprocess.run must not be called: {args} {kwargs}")

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        monkeypatch.setattr(subprocess, "run", forbidden_run)
        assert find_listening_pid(port) == os.getpid()
    finally:
        sock.close()


def _streaming_fake_run(output: str, calls: list[tuple[list[str], dict]]) -> object:
    def fake_run(argv, **kwargs):
        calls.append((list(argv), kwargs))
        consumer = kwargs["stdout_consumer"]
        for offset in range(0, len(output), 4096):
            consumer(output[offset:offset + 4096])
        return SimpleNamespace(
            returncode=0,
            stdout=output[:kwargs["max_output_bytes"]],
            stderr="",
            stdout_truncated=len(output.encode("utf-8")) > kwargs["max_output_bytes"],
        )

    return fake_run


def test_find_listening_pid_windows_streams_large_netstat_output_with_bounded_capture(monkeypatch):
    port = 31415
    output = "".join(
        f"TCP 127.0.0.1:{10000 + index} 0.0.0.0:0 LISTENING {5000 + index}\n"
        for index in range(5000)
    )
    output += f"TCP 127.0.0.1:{port} 0.0.0.0:0 LISTENING 4242\n"
    calls: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(process_utils, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(process_utils, "_find_listening_pid_win32", lambda _port: 0)
    monkeypatch.setattr(process_utils, "run_hidden", _streaming_fake_run(output, calls))

    assert find_listening_pid(port) == 4242
    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command == ["netstat", "-ano", "-p", "tcp"]
    assert kwargs["timeout"] == 3.0
    assert kwargs["max_output_bytes"] == 64_000
    assert kwargs["capture_output"] is True
    assert callable(kwargs["stdout_consumer"])


@pytest.mark.parametrize(
    ("tool", "output", "expected"),
    [
        ("lsof", "101\n4242\n", 101),
        ("ss", "LISTEN 0 128 127.0.0.1:31415 0.0.0.0:* users:((\"hub\",pid=4242,fd=7))\n", 4242),
    ],
)
def test_find_listening_pid_unix_probes_use_bounded_stream(
    monkeypatch, tool, output, expected,
):
    calls: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(process_utils, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(
        process_utils.shutil,
        "which",
        lambda name: f"/usr/bin/{name}" if name == tool else None,
    )
    monkeypatch.setattr(process_utils, "run_hidden", _streaming_fake_run(output, calls))

    assert find_listening_pid(31415) == expected
    assert len(calls) == 1
    command, kwargs = calls[0]
    assert command[0] == f"/usr/bin/{tool}"
    assert kwargs["timeout"] == 2.0
    assert kwargs["max_output_bytes"] == 64_000
    assert callable(kwargs["stdout_consumer"])
