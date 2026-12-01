import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import release_updates as updates
from local_ai_hub import http_server

VERSION = "6.1.2"
REVISION = "a" * 40


def controller(tmp_path, monkeypatch):
    prefix = tmp_path / ".venv"
    prefix.mkdir()
    script = tmp_path / "tools/auto_update.py"
    script.parent.mkdir()
    script.touch()
    config = tmp_path / "config.toml"
    config.touch()
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "_base_executable", sys.executable)
    return updates.ReleaseUpdates(str(config)), script


def test_updates_require_fresh_exact_candidate_and_pin_launcher(tmp_path, monkeypatch):
    control, path = controller(tmp_path, monkeypatch)
    started = []
    monkeypatch.setattr(updates, "_launch", lambda root, args, job: started.append(args))
    monkeypatch.setattr(updates, "_check_release", lambda command: {
        "success": True, "status": "update_available", "target_version": VERSION,
        "revision": REVISION, "version_before": "6.1.1",
    })
    control.status()
    control._thread.join(timeout=2)
    assert control.status()["check"]["target_version"] == VERSION
    with pytest.raises(ValueError, match="review"):
        control.install(VERSION, "b" * 40)
    assert not started
    assert control.install(VERSION, REVISION)["status"] == "queued"
    assert started == [[str(Path(sys.executable)), "-I", "-B", str(path), "--apply",
                        "--expect-version", VERSION, "--expect-revision", REVISION]]
    with pytest.raises(ValueError, match="already"):
        control.install(VERSION, REVISION)


def test_updates_read_completion_from_previous_process(tmp_path, monkeypatch):
    control, _ = controller(tmp_path, monkeypatch)
    monkeypatch.setattr(updates, "_check_release", lambda command: {"status": "up_to_date"})
    (tmp_path / "auto-update-report.json").write_text(json.dumps({
        "success": True, "status": "installed", "target_version": VERSION,
    }), encoding="utf-8")
    assert control.status()["report"]["target_version"] == VERSION
    assert control.status()["report"]["status"] == "installed"


def test_updates_read_unconfirmed_update_result(tmp_path, monkeypatch):
    control, _ = controller(tmp_path, monkeypatch)
    report = {"success": False, "status": "failed", "outcome_unknown": True,
              "attempt_directory": str(tmp_path.parent / ".install.auto-update-attempt")}
    (tmp_path / "auto-update-report.json").write_text(json.dumps(report), encoding="utf-8")
    assert control.status(check=False)["report"] == report


def test_updates_refuse_config_outside_running_environment(tmp_path, monkeypatch):
    control, _ = controller(tmp_path, monkeypatch)
    other = updates.ReleaseUpdates(str(tmp_path / "other.toml"))
    assert control.status(check=False)["eligible"]
    assert not other.status()["eligible"]
    with pytest.raises(ValueError, match="managed"):
        other.install(VERSION, REVISION)


@pytest.mark.parametrize(("peer", "origin", "confirmed", "expected"), [
    ("192.0.2.1", "http://127.0.0.1:11435", True, 403),
    ("127.0.0.1", "https://example.invalid", True, 403),
    ("127.0.0.1", "http://127.0.0.1:11435", False, 400),
    ("127.0.0.1", "http://127.0.0.1:11435", True, 202),
])
def test_update_post_enforces_http_boundary(monkeypatch, peer, origin, confirmed, expected):
    launched = []
    controller = SimpleNamespace(install=lambda version, revision: launched.append((version, revision)) or {"success": True})
    telemetry = SimpleNamespace(record_system=lambda *args, **kwargs: True)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"bind": "127.0.0.1", "port": 11435}}, release_updates=controller, telemetry=telemetry,
    ))
    handler = object.__new__(http_server.Handler)
    handler.path, handler.command, handler.client_address = "/api/managed-updates", "POST", (peer, 10000)
    handler.server = SimpleNamespace()
    handler.headers = {"Host": "127.0.0.1:11435", "Origin": origin}
    handler._read_json = lambda: {"action": "install", "version": VERSION, "revision": REVISION, "confirm_restart": confirmed}
    codes = []
    handler._send = lambda status, payload: codes.append(status)
    handler.do_POST()
    assert codes == [expected]
    assert launched == ([(VERSION, REVISION)] if expected == 202 else [])


@pytest.mark.parametrize(("peer", "origin", "confirmed", "expected"), [
    ("192.0.2.1", "", True, 403),
    ("127.0.0.1", "https://attacker.example", True, 403),
    ("127.0.0.1", "", False, 400),
    ("127.0.0.1", "", True, 202),
])
def test_managed_update_boundary(monkeypatch, peer, origin, confirmed, expected):
    launched = []
    control = SimpleNamespace(install=lambda version, revision: launched.append((version, revision)) or {"success": True})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"bind": "127.0.0.1", "port": 11435}},
        release_updates=control, telemetry=SimpleNamespace(record_system=lambda *a, **k: True),
    ))
    handler = object.__new__(http_server.Handler)
    handler.path, handler.command, handler.client_address = "/api/managed-updates", "POST", (peer, 10000)
    handler.server = SimpleNamespace()
    handler.headers = {"Host": "127.0.0.1:11435", "Origin": origin}
    handler._authorization_actor = "local" if peer == "127.0.0.1" else "unrecognized"
    handler._read_json = lambda: {"action": "install", "version": VERSION, "revision": REVISION, "confirm_restart": confirmed}
    codes = []
    handler._send = lambda status, payload: codes.append(status)
    handler.do_POST()
    assert codes == [expected]
    assert launched == ([(VERSION, REVISION)] if expected == 202 else [])


@pytest.mark.parametrize("peer", ["127.0.0.1", "192.0.2.1"])
def test_retired_browser_marker_cannot_control_updates(monkeypatch, peer):
    launched = []
    controller = SimpleNamespace(install=lambda version, revision: launched.append((version, revision)) or {"success": True})
    telemetry = SimpleNamespace(record_system=lambda *args, **kwargs: True)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"bind": "127.0.0.1", "port": 11435}}, desktop_updates=controller, telemetry=telemetry,
    ))
    handler = object.__new__(http_server.Handler)
    handler.path, handler.command, handler.client_address = "/api/updates", "POST", (peer, 10000)
    handler.server = SimpleNamespace()
    handler.headers = {"Host": "127.0.0.1:11435", "Origin": "http://127.0.0.1:11435",
                       "X-LocalAI-Client": "dashboard", "Sec-Fetch-Site": "same-origin"}
    handler._read_json = lambda: {"action": "install", "version": VERSION, "revision": REVISION, "confirm_restart": True}
    codes = []
    handler._send = lambda status, payload: codes.append(status)
    handler.do_POST()
    assert codes == [403]
    assert launched == []
