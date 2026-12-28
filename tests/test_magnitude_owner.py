from types import SimpleNamespace
from pathlib import Path
import socket
import subprocess
import sys

import psutil
import pytest

from local_ai_hub.magnitude_owner import MagnitudeOwnerGuard
from local_ai_hub.process_utils import popen_managed, terminate_tree


@pytest.fixture
def owned(tmp_path, monkeypatch):
    executable = tmp_path / "bin" / "magnitude.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"fixture")
    process = SimpleNamespace(pid=123, poll=lambda: None)
    state = {"created": 10, "admitted": True, "pid": 123, "ip": "127.0.0.1"}

    class Native:
        pid = 123

        def create_time(self):
            return state["created"]

        def is_running(self):
            return True

        def exe(self):
            return str(executable)

        def cmdline(self):
            return [str(executable), "serve", "--installation", str(tmp_path),
                    "--instance-id", "owned-id", "--bind", "127.0.0.1:1234", "--exit-on-stdin-eof"]

    monkeypatch.setattr(psutil, "Process", lambda _pid: Native())
    monkeypatch.setattr(psutil, "net_connections", lambda **_: [
        SimpleNamespace(status=psutil.CONN_LISTEN, pid=state["pid"],
                        laddr=SimpleNamespace(ip=state["ip"], port=1234))
    ])
    guard = MagnitudeOwnerGuard(process, executable=executable, installation=tmp_path,
                                instance_id="owned-id", port=1234, admission_valid=lambda: state["admitted"])
    return guard, state


def test_guard_requires_live_exact_process_listener_and_admission(owned):
    guard, state = owned
    peer = ("127.0.0.1", 1234)
    assert guard(peer)
    for key, wrong in (("created", 11), ("pid", 999), ("ip", "0.0.0.0"),
                       ("admitted", False), ("admitted", {"state": "rejected"})):
        original = state[key]
        state[key] = wrong
        assert not guard(peer)
        state[key] = original
    assert not guard(("127.0.0.1", 4321))


def test_guard_checks_real_owned_listener(tmp_path):
    # Windows venv python.exe can launch a separate interpreter process. The
    # guard intentionally requires the retained process itself to own the port.
    executable = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    script = ("import socket,sys; s=socket.socket(); "
              "s.bind(('127.0.0.1',int(sys.argv[1]))); s.listen(); "
              "print('ready',flush=True); sys.stdin.read()")
    process = popen_managed(
        [str(executable), "-c", script, str(port), "serve", "--installation", str(tmp_path),
         "--instance-id", "fixture", "--bind", f"127.0.0.1:{port}", "--exit-on-stdin-eof"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert process.stdout.readline().strip() == "ready"
        admitted = True
        guard = MagnitudeOwnerGuard(process, executable=executable,
                                    installation=tmp_path, instance_id="fixture", port=port,
                                    admission_valid=lambda: admitted)
        assert guard(("127.0.0.1", port))
        admitted = False
        assert not guard(("127.0.0.1", port))
    finally:
        assert terminate_tree(process.pid, process_handle=process, grace_seconds=3)
        process.wait(timeout=3)
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()
