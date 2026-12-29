from __future__ import annotations

import json
import runpy
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.mark.parametrize("case", ["ready", "degraded", "timeout", "late_refusal", "wrong_install", "wrong_version", "invalid", "refused"])
def test_session_start_requires_confirmed_absence(monkeypatch, tmp_path, case):
    module = runpy.run_path(str(Path(__file__).parents[1] / "tools" / "hubctl.py"))
    scope = module["start"].__globals__
    (tmp_path / scope["INSTALL_MANIFEST_NAME"]).touch()
    monkeypatch.setitem(scope, "ROOT", tmp_path)
    monkeypatch.setitem(scope, "read_install_identity", lambda root: SimpleNamespace(install_id="local"))
    probe = MagicMock(base_url="http://127.0.0.1:12345")
    factory = MagicMock(return_value=probe)
    monkeypatch.setitem(scope, "HubClient", factory)
    service = MagicMock(return_value=True)
    monkeypatch.setitem(scope, "_service", service)
    monkeypatch.setitem(scope, "_startup_wait_seconds", lambda: 5)
    http = MagicMock()
    connection = http.return_value
    response = connection.getresponse.return_value.__enter__.return_value
    response.status = 503 if case == "degraded" else 200
    response.read.return_value = b"bad" if case == "invalid" else json.dumps({
        "ready": True, "success": True,
        "version": "other" if case == "wrong_version" else scope["__version__"],
        "install_id": "foreign" if case == "wrong_install" else "local",
    }).encode()
    if case == "timeout":
        connection.request.side_effect = TimeoutError()
    elif case == "refused":
        connection.connect.side_effect = ConnectionRefusedError()
    elif case == "late_refusal":
        connection.request.side_effect = ConnectionRefusedError()
    monkeypatch.setitem(scope, "HTTPConnection", http)

    assert module["start"]() is (case in {"ready", "refused"})
    assert factory.call_args_list[0].kwargs["auto_start"] is False
    probe.close.assert_called_once()
    probe.ensure_server.assert_not_called()
    http.assert_called_once_with("127.0.0.1:12345", timeout=4.0 if sys.platform == "win32" else 2.0)
    connection.connect.assert_called_once_with()
    if case == "refused":
        connection.request.assert_not_called()
    else:
        connection.sock.settimeout.assert_called_once_with(2.0)
        connection.request.assert_called_once_with("GET", "/ready")
    connection.close.assert_called_once()
    if case == "refused":
        service.assert_called_once_with("start")
    else:
        service.assert_not_called()


def test_readiness_recognizes_closed_loopback_port(monkeypatch):
    module = runpy.run_path(str(Path(__file__).parents[1] / "tools" / "hubctl.py"))
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        probe = MagicMock(base_url=f"http://127.0.0.1:{reserved.getsockname()[1]}")
        monkeypatch.setitem(module["_running_hub_ready"].__globals__, "HubClient", lambda **kwargs: probe)
        assert module["_running_hub_ready"]() is None


def test_hubctl_startup_wait_includes_supervisor_grace_and_cold_start_margin(monkeypatch):
    module = runpy.run_path(str(Path(__file__).parents[1] / "tools" / "hubctl.py"))
    globals_ = module["_startup_wait_seconds"].__globals__

    monkeypatch.setitem(globals_, "_config_arg", lambda: None)
    monkeypatch.setitem(globals_, "load_config", lambda _path: {"headless": {"startup_grace_seconds": 180}})
    assert module["_startup_wait_seconds"]() == 210.0

    monkeypatch.setitem(globals_, "load_config", lambda _path: {"headless": {"startup_grace_seconds": 999}})
    assert module["_startup_wait_seconds"]() == 330.0


def test_managed_start_waits_for_cold_start_without_direct_spawn(monkeypatch):
    module = runpy.run_path(str(Path(__file__).parents[1] / "tools" / "hubctl.py"))
    globals_ = module["start"].__globals__
    calls = {"ensure": 0}
    clock = {"now": 0.0}

    class Client:
        def _online(self):
            return clock["now"] >= 45.0

        def ensure_server(self):
            calls["ensure"] += 1
            return False

    monkeypatch.setitem(globals_, "_service", lambda _action: True)
    monkeypatch.setitem(globals_, "_running_hub_ready", lambda: None)
    monkeypatch.setitem(globals_, "client", Client)
    monkeypatch.setitem(globals_, "_startup_wait_seconds", lambda: 60.0)
    monkeypatch.setitem(globals_["time"].__dict__, "time", lambda: clock["now"])
    monkeypatch.setitem(globals_["time"].__dict__, "sleep", lambda seconds: clock.__setitem__("now", clock["now"] + seconds))

    assert module["start"]() is True
    assert calls["ensure"] == 0


def test_service_start_command_timeout_covers_cold_start_window(monkeypatch):
    module = runpy.run_path(str(Path(__file__).parents[1] / "tools" / "hubctl.py"))
    globals_ = module["_service"].__globals__
    calls = []

    def run(*args, **kwargs):
        calls.append(kwargs["timeout"])
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setitem(globals_, "_startup_wait_seconds", lambda: 125.0)
    monkeypatch.setitem(globals_["subprocess"].__dict__, "run", run)

    assert module["_service"]("start") is True
    assert module["_service"]("stop") is True
    assert calls == [135.0, 35.0]
