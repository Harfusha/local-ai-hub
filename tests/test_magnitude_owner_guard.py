from types import SimpleNamespace

import psutil
import pytest

from local_ai_hub.magnitude_owner import MagnitudeOwnerGuard


@pytest.fixture
def owned_guard(tmp_path, monkeypatch):
    installation = tmp_path / "installation"
    installation.mkdir()
    executable = installation / "magnitude.exe"
    executable.write_bytes(b"fixture")
    state = {
        "created": 123.0,
        "running": True,
        "admitted": True,
        "pid": 42,
        "args": [
            str(executable), "serve", "--installation", str(installation),
            "--instance-id", "owned-1", "--bind", "127.0.0.1:23456",
            "--exit-on-stdin-eof",
        ],
        "listeners": [SimpleNamespace(
            status=psutil.CONN_LISTEN, pid=42,
            laddr=SimpleNamespace(ip="127.0.0.1", port=23456),
        )],
    }

    class Native:
        pid = 42

        def create_time(self):
            return state["created"]

        def is_running(self):
            return state["running"]

        def exe(self):
            return str(executable)

        def cmdline(self):
            return state["args"]

    monkeypatch.setattr(psutil, "Process", lambda _pid: Native())
    monkeypatch.setattr(psutil, "net_connections", lambda **_kwargs: state["listeners"])
    process = SimpleNamespace(pid=42, poll=lambda: None)
    guard = MagnitudeOwnerGuard(
        process, executable=executable, installation=installation,
        instance_id="owned-1", port=23456, admission_valid=lambda: state["admitted"],
    )
    return guard, state


def test_owned_listener_requires_matching_peer_and_live_admission(owned_guard):
    guard, state = owned_guard
    assert guard(("127.0.0.1", 23456))
    assert not guard(("127.0.0.1", 23457))
    state["admitted"] = False
    assert not guard(("127.0.0.1", 23456))


@pytest.mark.parametrize("change", ["pid", "created", "running", "arguments", "address", "missing"])
def test_owned_listener_rejects_identity_changes(owned_guard, change):
    guard, state = owned_guard
    if change == "pid":
        state["listeners"][0].pid = 43
    elif change == "created":
        state["created"] += 1
    elif change == "running":
        state["running"] = False
    elif change == "arguments":
        state["args"] = state["args"][:-1]
    elif change == "address":
        state["listeners"][0].laddr.ip = "0.0.0.0"
    else:
        state["listeners"] = []
    assert not guard(("127.0.0.1", 23456))


def test_admission_is_rechecked_after_listener_inspection(owned_guard, monkeypatch):
    guard, state = owned_guard

    def listeners(**_kwargs):
        state["admitted"] = False
        return state["listeners"]

    monkeypatch.setattr(psutil, "net_connections", listeners)
    assert not guard(("127.0.0.1", 23456))
