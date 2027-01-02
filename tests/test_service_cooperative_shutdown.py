from __future__ import annotations

import subprocess
import sys
import threading
from types import SimpleNamespace

from local_ai_hub import http_server
from tools import service
from local_ai_hub.process_utils import process_owner_record
from local_ai_hub.http_server import _watch_service_disabled


def test_watcher_stops_after_verified_owner_exits(tmp_path):
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        owner = process_owner_record(child.pid, tmp_path, "supervisor")
        assert owner
        assert http_server.process_owner_state(owner, tmp_path, "supervisor") == "owned"
    finally:
        child.communicate(timeout=5)

    shutdown = threading.Event()
    stopped = threading.Event()
    server = SimpleNamespace(shutdown=shutdown.set)
    # A replacement supervisor must not become the original child's owner.
    (tmp_path / "supervisor.owner.json").write_text("{}")
    watcher = threading.Thread(target=_watch_service_disabled, args=(server, tmp_path, stopped, owner, False))
    watcher.start()
    try:
        assert shutdown.wait(4)
    finally:
        stopped.set()
        watcher.join(2)
    assert not watcher.is_alive()


def test_watcher_ignores_uncertain_or_transient_owner_loss(tmp_path, monkeypatch):
    states = iter(["stale", "unknown", "owned", "stale"])
    stopped = threading.Event()

    def owner_state(*args):
        state = next(states, None)
        if state is None:
            stopped.set()
        return state

    monkeypatch.setattr(http_server, "process_owner_state", owner_state)
    monkeypatch.setattr("psutil.pid_exists", lambda pid: False)
    monkeypatch.setattr(stopped, "wait", lambda seconds: stopped.is_set())
    (tmp_path / "service.disabled").touch()
    _watch_service_disabled(object(), tmp_path, stopped, {"pid": 42}, False)


def test_live_pid_requires_proof_of_reuse(tmp_path, monkeypatch):
    owner = {"pid": 42, "creation_identity_type": "ticks", "creation_identity": "1"}
    monkeypatch.setattr(http_server, "process_owner_state", lambda *args: "stale")
    monkeypatch.setattr("psutil.pid_exists", lambda pid: True)
    for current in (None, owner, dict(owner, creation_identity_type="other", creation_identity="2")):
        monkeypatch.setattr(http_server, "process_identity", lambda pid: current)
        assert not http_server._supervisor_gone(owner, tmp_path)
    monkeypatch.setattr(http_server, "process_identity", lambda pid: dict(owner, creation_identity="2"))
    assert http_server._supervisor_gone(owner, tmp_path)


def test_disabled_marker_requests_cooperative_shutdown(tmp_path):
    stopped = threading.Event()
    shutdown = threading.Event()

    class Server:
        def shutdown(self):
            shutdown.set()

    (tmp_path / "service.disabled").write_text("disabled", encoding="utf-8")
    watcher = threading.Thread(target=_watch_service_disabled, args=(Server(), tmp_path, stopped))
    watcher.start()
    assert shutdown.wait(2)
    watcher.join(2)
    assert not watcher.is_alive()


def test_stop_event_cancels_watcher_without_shutting_down(tmp_path):
    stopped = threading.Event()
    stopped.set()

    class Server:
        def shutdown(self):
            raise AssertionError("cancelled watcher must not shut down the server")

    _watch_service_disabled(Server(), tmp_path, stopped)


def test_stop_can_leave_external_ollama_process_running(monkeypatch):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        monkeypatch.setitem(service.CFG, "headless", {"respect_disabled_marker": False})
        monkeypatch.setattr(service, "mark_disabled", lambda disabled: None)
        monkeypatch.setattr(service, "_windows_service_manager", lambda: ("detached", 0))
        monkeypatch.setattr(service, "kill_supervisor", lambda: True)
        monkeypatch.setattr(service, "kill_hub", lambda: True)
        monkeypatch.setattr(service, "_role_stopped", lambda role: True)
        monkeypatch.setattr(service, "find_listening_pid", lambda port: None)
        identity = {
            "scope": "loopback",
            "listener_state": "present",
            "listener_pid": child.pid,
            "identity": {
                "pid": child.pid,
                "creation_identity": "test-process-start",
                "creation_identity_type": "test",
                "executable": sys.executable,
            },
        }
        monkeypatch.setattr(service, "_ollama_listener_snapshot", lambda: identity)

        def unexpected_ollama_stop(**kwargs):
            raise AssertionError("Ollama stop must be skipped")

        monkeypatch.setattr(service, "stop_managed_ollama", unexpected_ollama_stop)
        result = service.native_stop(leave_managed_ollama_running=True)

        assert result["success"] is True
        assert result["managed_ollama_stopped"] is False
        assert result["ollama_left_running"] is True
        assert result["ollama_left_running_verified"] is True
        assert result["ollama_preservation"]["status"] == "same_process"
        assert child.poll() is None
    finally:
        child.terminate()
        child.wait(timeout=5)


def test_leave_ollama_running_still_refuses_unresolved_hub(monkeypatch):
    monkeypatch.setitem(service.CFG, "headless", {"respect_disabled_marker": False})
    monkeypatch.setattr(service, "mark_disabled", lambda disabled: None)
    monkeypatch.setattr(service, "_windows_service_manager", lambda: ("detached", 0))
    monkeypatch.setattr(service, "kill_supervisor", lambda: True)
    monkeypatch.setattr(service, "kill_hub", lambda: False)
    monkeypatch.setattr(service, "_role_stopped", lambda role: role == "supervisor")
    monkeypatch.setattr(service, "find_listening_pid", lambda port: None)
    listener = {
        "scope": "loopback", "listener_state": "present", "listener_pid": 987,
        "identity": {
            "pid": 987, "creation_identity": "stable", "creation_identity_type": "test",
            "executable": sys.executable,
        },
    }
    monkeypatch.setattr(service, "_ollama_listener_snapshot", lambda: listener)
    monkeypatch.setattr(service, "stop_managed_ollama", lambda **kwargs: (_ for _ in ()).throw(AssertionError("Ollama stop must be skipped")))

    result = service.native_stop(leave_managed_ollama_running=True)

    assert result["success"] is False
    assert result["hub_stopped"] is False
    assert "hub_stop_unverified" in result["errors"]


def test_ollama_preservation_preflight_fails_before_service_stop_when_identity_unknown(monkeypatch):
    monkeypatch.setattr(service, "_ollama_listener_snapshot", lambda: {
        "scope": "loopback", "listener_state": "present", "listener_pid": 321, "identity": None,
    })
    monkeypatch.setattr(service, "find_listening_pid", lambda port: None)
    monkeypatch.setattr(service, "mark_disabled", lambda disabled: (_ for _ in ()).throw(AssertionError("must not disable service")))
    monkeypatch.setattr(service, "kill_supervisor", lambda: (_ for _ in ()).throw(AssertionError("must not stop supervisor")))
    monkeypatch.setattr(service, "kill_hub", lambda: (_ for _ in ()).throw(AssertionError("must not stop Hub")))

    result = service.native_stop(leave_managed_ollama_running=True)

    assert result["success"] is False
    assert result["stopped"] is False
    assert result["ollama_preservation"]["status"] == "unverified"
    assert "managed_ollama_preservation_preflight_unverified" in result["errors"]
