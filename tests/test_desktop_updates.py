import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import desktop_updates, http_server, release_updates


VERSION = "6.1.2"
REVISION = "a" * 40


def _controller(tmp_path, monkeypatch, module, class_name):
    prefix = tmp_path / ".venv"
    prefix.mkdir()
    script = tmp_path / "tools" / "auto_update.py"
    script.parent.mkdir()
    script.touch()
    config = tmp_path / "config.toml"
    config.touch()
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "_base_executable", sys.executable)
    return getattr(module, class_name)(str(config)), script


def desktop_controller(tmp_path, monkeypatch):
    return _controller(tmp_path, monkeypatch, desktop_updates, "DesktopUpdates")


def release_controller(tmp_path, monkeypatch):
    return _controller(tmp_path, monkeypatch, release_updates, "ReleaseUpdates")


def test_desktop_release_check_bounds_capture_and_rejects_truncated_json(monkeypatch):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(
            stdout='{"success": true, "status": "up_to_date"}',
            stderr="", returncode=0, stdout_truncated=False,
        )

    monkeypatch.setattr(desktop_updates, "run_hidden", run)
    result = desktop_updates._check_release(["python", "auto_update.py"])
    assert result["status"] == "up_to_date"
    assert calls[0][1]["timeout"] == 70
    assert calls[0][1]["max_output_bytes"] == 1_000_000

    monkeypatch.setattr(desktop_updates, "run_hidden", lambda *_args, **_kwargs: SimpleNamespace(
        stdout='{"success": true', stderr="", returncode=0, stdout_truncated=True,
    ))
    with pytest.raises(ValueError, match="output limit"):
        desktop_updates._check_release(["python", "auto_update.py"])

    monkeypatch.setattr(desktop_updates, "run_hidden", lambda *_args, **_kwargs: SimpleNamespace(
        stdout='{"success": true, "status": "up_to_date"}', stderr="partial",
        returncode=0, stdout_truncated=False, stderr_truncated=True,
    ))
    with pytest.raises(ValueError, match="output limit"):
        desktop_updates._check_release(["python", "auto_update.py"])


def test_desktop_git_status_bounds_capture_and_rejects_truncated_status(tmp_path, monkeypatch):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(
            stdout="# branch.upstream origin/master\n# branch.ab +2 -4\n",
            stderr="", returncode=0, stdout_truncated=False,
        )

    monkeypatch.setattr(desktop_updates, "run_hidden", run)
    result = desktop_updates._check_checkout(tmp_path)
    assert (result["upstream"], result["ahead"], result["behind"]) == ("origin/master", 2, 4)
    assert calls[0][1]["timeout"] == 10
    assert calls[0][1]["max_output_bytes"] == 1_000_000

    monkeypatch.setattr(desktop_updates, "run_hidden", lambda *_args, **_kwargs: SimpleNamespace(
        stdout="# branch.upstream origin/master\n", stderr="", returncode=0,
        stdout_truncated=True,
    ))
    with pytest.raises(ValueError, match="output limit"):
        desktop_updates._check_checkout(tmp_path)


def _candidate(control, module, path, extra_args, monkeypatch):
    started = []
    monkeypatch.setattr(module, "_launch", lambda root, args, job: started.append(args))
    monkeypatch.setattr(module, "_check_release", lambda command: {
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
                        "--expect-version", VERSION, "--expect-revision", REVISION, *extra_args]]
    with pytest.raises(ValueError, match="already"):
        control.install(VERSION, REVISION)


def test_desktop_update_requires_fresh_candidate_and_pins_desktop_launcher(tmp_path, monkeypatch):
    control, path = desktop_controller(tmp_path, monkeypatch)
    _candidate(control, desktop_updates, path, ["--desktop"], monkeypatch)


def test_desktop_update_checks_git_checkout_without_installing_over_it(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    control, _ = desktop_controller(tmp_path, monkeypatch)
    calls = []

    def check(root):
        calls.append(root)
        return {"status": "checkout", "upstream": "origin/master", "ahead": 2, "behind": 4}

    monkeypatch.setattr(desktop_updates, "_check_checkout", check, raising=False)
    assert control.status()["git_checkout"] is True
    control._thread.join(timeout=2)
    result = control.status()
    assert result["eligible"] is False
    assert (result["check"]["ahead"], result["check"]["behind"]) == (2, 4)
    assert calls == [tmp_path]
    with pytest.raises(ValueError, match="managed"):
        control.install(VERSION, REVISION)


def test_release_update_requires_fresh_candidate_and_pins_managed_launcher(tmp_path, monkeypatch):
    control, path = release_controller(tmp_path, monkeypatch)
    _candidate(control, release_updates, path, [], monkeypatch)


def test_desktop_update_reads_completion_from_previous_process(tmp_path, monkeypatch):
    control, _ = desktop_controller(tmp_path, monkeypatch)
    monkeypatch.setattr(desktop_updates, "_check_release", lambda command: {"status": "up_to_date"})
    (tmp_path / "auto-update-desktop.json").write_text(json.dumps({
        "success": True, "status": "installed", "target_version": VERSION,
    }), encoding="utf-8")
    assert control.status()["report"]["target_version"] == VERSION
    assert control.status()["report"]["status"] == "installed"


def test_release_update_reads_completion_from_previous_process(tmp_path, monkeypatch):
    control, _ = release_controller(tmp_path, monkeypatch)
    monkeypatch.setattr(release_updates, "_check_release", lambda command: {"status": "up_to_date"})
    (tmp_path / "auto-update-report.json").write_text(json.dumps({
        "success": True, "status": "installed", "target_version": VERSION,
    }), encoding="utf-8")
    assert control.status()["report"]["target_version"] == VERSION
    assert control.status()["report"]["status"] == "installed"


def test_desktop_update_reads_unconfirmed_result(tmp_path, monkeypatch):
    control, _ = desktop_controller(tmp_path, monkeypatch)
    report = {"success": False, "status": "failed", "outcome_unknown": True,
              "attempt_directory": str(tmp_path.parent / ".install.auto-update-attempt")}
    (tmp_path / "auto-update-desktop.json").write_text(json.dumps(report), encoding="utf-8")
    assert control.status(check=False)["report"] == report


def test_desktop_update_report_replaces_the_obsolete_candidate(tmp_path, monkeypatch):
    control, _ = desktop_controller(tmp_path, monkeypatch)
    available = {"status": "update_available", "target_version": VERSION, "revision": REVISION}
    checks = iter((available, {"status": "up_to_date"}))
    check_calls = []

    def check_release(_command):
        check_calls.append(None)
        return next(checks)

    monkeypatch.setattr(desktop_updates.time, "time", lambda: 1_800_000_000.0)
    monkeypatch.setattr(desktop_updates, "_check_release", check_release)
    control.status()
    control._thread.join(timeout=2)
    assert control.status(check=False)["check"] == available

    report = {
        "status": "failed", "success": False, "outcome_unknown": True,
        "checked_at": datetime.fromtimestamp(1_800_000_000.0, timezone.utc).isoformat(),
    }
    (tmp_path / "auto-update-desktop.json").write_text(json.dumps(report), encoding="utf-8")
    assert control.status(check=False)["check"] == {"status": "not_checked"}
    with pytest.raises(ValueError, match="review"):
        control.install(VERSION, REVISION)
    assert control.status()["report"] == report
    control._thread.join(timeout=2)
    assert control.status()["check"] == {"status": "up_to_date"}
    assert len(check_calls) == 2


def test_release_update_reads_unconfirmed_result(tmp_path, monkeypatch):
    control, _ = release_controller(tmp_path, monkeypatch)
    report = {"success": False, "status": "failed", "outcome_unknown": True,
              "attempt_directory": str(tmp_path.parent / ".install.auto-update-attempt")}
    (tmp_path / "auto-update-report.json").write_text(json.dumps(report), encoding="utf-8")
    assert control.status(check=False)["report"] == report


def test_desktop_update_refuses_config_outside_running_environment(tmp_path, monkeypatch):
    control, _ = desktop_controller(tmp_path, monkeypatch)
    other = desktop_updates.DesktopUpdates(str(tmp_path / "other.toml"))
    assert control.status(check=False)["eligible"]
    assert not other.status()["eligible"]
    with pytest.raises(ValueError, match="managed"):
        other.install(VERSION, REVISION)


def test_release_update_refuses_config_outside_running_environment(tmp_path, monkeypatch):
    control, _ = release_controller(tmp_path, monkeypatch)
    other = release_updates.ReleaseUpdates(str(tmp_path / "other.toml"))
    assert control.status(check=False)["eligible"]
    assert not other.status()["eligible"]
    with pytest.raises(ValueError, match="managed"):
        other.install(VERSION, REVISION)


@pytest.mark.parametrize("peer", ["192.0.2.1", "127.0.0.1"])
def test_browser_identity_cannot_control_desktop_updates(monkeypatch, peer):
    launched = []
    desktop = SimpleNamespace(install=lambda version, revision: launched.append((version, revision)) or {"success": True})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"bind": "127.0.0.1", "port": 11435}},
        desktop_updates=desktop,
        telemetry=SimpleNamespace(record_system=lambda *args, **kwargs: True),
    ))
    handler = object.__new__(http_server.Handler)
    handler.path, handler.command, handler.client_address = "/api/updates", "POST", (peer, 10000)
    handler.server = SimpleNamespace()
    handler.headers = {
        "Host": "127.0.0.1:11435", "Origin": "http://127.0.0.1:11435",
        "X-LocalAI-Client": "dashboard", "Sec-Fetch-Site": "same-origin",
    }
    handler._require_authorized = lambda: True
    handler._read_json = lambda: {
        "action": "install", "version": VERSION, "revision": REVISION, "confirm_restart": True,
    }
    codes = []
    handler._send = lambda status, payload: codes.append(status)
    handler.do_POST()
    assert codes == [403]
    assert launched == []


def test_desktop_update_get_requires_native_marker_and_returns_status(monkeypatch):
    calls = []
    desktop = SimpleNamespace(status=lambda: calls.append("status") or {"eligible": False})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"bind": "127.0.0.1", "port": 11435}},
        desktop_updates=desktop,
        telemetry=SimpleNamespace(record_system=lambda *args, **kwargs: True),
    ))
    handler = object.__new__(http_server.Handler)
    handler.path, handler.command, handler.client_address = "/api/updates", "GET", ("127.0.0.1", 10000)
    handler.server = SimpleNamespace()
    handler.headers = {"Host": "127.0.0.1:11435", "X-LocalAI-Client": "desktop"}
    handler._require_authorized = lambda: True
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    handler.do_GET()

    assert calls == ["status"]
    assert responses == [(200, {"eligible": False})]


def test_managed_update_get_requires_canonical_local_authorization(monkeypatch):
    calls = []
    release = SimpleNamespace(status=lambda: calls.append("status") or {"eligible": True})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"bind": "127.0.0.1", "port": 11435}},
        release_updates=release,
        telemetry=SimpleNamespace(record_system=lambda *args, **kwargs: True),
    ))
    handler = object.__new__(http_server.Handler)
    handler.path, handler.command, handler.client_address = "/api/managed-updates", "GET", ("127.0.0.1", 10000)
    handler.server = SimpleNamespace()
    handler.headers = {"Host": "127.0.0.1:11435"}
    handler._authorization_actor = "local"
    handler._require_authorized = lambda: True
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    handler.do_GET()

    assert calls == ["status"]
    assert responses == [(200, {"eligible": True})]


@pytest.mark.parametrize(("peer", "origin", "confirmed", "expected"), [
    ("192.0.2.1", "http://127.0.0.1:11435", True, 403),
    ("127.0.0.1", "https://attacker.example", True, 403),
    ("127.0.0.1", "http://127.0.0.1:11435", False, 400),
    ("127.0.0.1", "http://127.0.0.1:11435", True, 202),
])
def test_managed_update_boundary(monkeypatch, peer, origin, confirmed, expected):
    launched = []
    release = SimpleNamespace(install=lambda version, revision: launched.append((version, revision)) or {"success": True})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"bind": "127.0.0.1", "port": 11435}},
        release_updates=release,
        telemetry=SimpleNamespace(record_system=lambda *args, **kwargs: True),
    ))
    handler = object.__new__(http_server.Handler)
    handler.path, handler.command, handler.client_address = "/api/managed-updates", "POST", (peer, 10000)
    handler.server = SimpleNamespace()
    handler.headers = {"Host": "127.0.0.1:11435", "Origin": origin}
    handler._read_json = lambda: {
        "action": "install", "version": VERSION, "revision": REVISION,
        "confirm_restart": confirmed,
    }
    codes = []
    handler._send = lambda status, payload: codes.append(status)
    handler.do_POST()
    assert codes == [expected]
    assert launched == ([(VERSION, REVISION)] if expected == 202 else [])
