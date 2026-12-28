"""Isolated update HTTP contracts. No service manager or installer is launched."""

import sys
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import desktop_updates, http_server, release_updates

VERSION = "6.1.2"
REVISION = "a" * 40


@pytest.fixture
def update_surface(tmp_path, monkeypatch):
    prefix = tmp_path / ".venv"
    prefix.mkdir()
    script = tmp_path / "tools" / "auto_update.py"
    script.parent.mkdir()
    script.touch()
    config = tmp_path / "config.toml"
    config.touch()
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "_base_executable", sys.executable)
    launched = []
    for module in (desktop_updates, release_updates):
        monkeypatch.setattr(module, "_check_release", lambda _command: {
            "success": True, "status": "update_available", "target_version": VERSION,
            "revision": REVISION,
        })
        monkeypatch.setattr(module, "_launch", lambda root, command, job: launched.append(command))
    desktop = desktop_updates.DesktopUpdates(str(config))
    release = release_updates.ReleaseUpdates(str(config))
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={"server": {"bind": "127.0.0.1", "port": 11435}},
        desktop_updates=desktop, release_updates=release,
        telemetry=SimpleNamespace(record_system=lambda *args, **kwargs: True),
    ))

    def request(method, route, payload=None):
        handler = object.__new__(http_server.Handler)
        handler.path, handler.command = route, method
        handler.client_address = ("127.0.0.1", 10000)
        handler.server = SimpleNamespace()
        handler.headers = {"Host": "127.0.0.1:11435", "X-LocalAI-Client": "desktop"}
        handler._authorization_actor = "local"
        handler._require_authorized = lambda *_args, **_kwargs: True
        handler._validate_host_and_origin = lambda: True
        handler._begin_trace = lambda *_args: None
        handler._read_json = lambda: payload
        responses = []
        handler._send = lambda status, result, **_kwargs: responses.append((status, result))
        getattr(handler, "do_" + method)()
        assert len(responses) == 1
        return responses[0]

    yield request, desktop, release, launched
    for control in (desktop, release):
        if control._thread:
            control._thread.join(timeout=5)


def _checked(control):
    control.status()
    assert control._thread is not None
    control._thread.join(timeout=5)
    assert not control._thread.is_alive()


def test_http_get_desktop_update_reports_reviewed_candidate(update_surface):
    request, desktop, _, launched = update_surface
    _checked(desktop)
    status, result = request("GET", "/api/updates")
    assert status == 200 and result["check"]["target_version"] == VERSION
    assert result["check"]["revision"] == REVISION and not launched


def test_http_post_desktop_update_requires_exact_candidate(update_surface):
    request, desktop, _, launched = update_surface
    _checked(desktop)
    payload = {"action": "install", "version": VERSION, "revision": "b" * 40, "confirm_restart": True}
    status, _ = request("POST", "/api/updates", payload)
    assert status == 409 and not launched
    payload["revision"] = REVISION
    status, result = request("POST", "/api/updates", payload)
    assert status == 202 and result["status"] == "queued"
    assert launched[0][-5:] == ["--expect-version", VERSION, "--expect-revision", REVISION, "--desktop"]


def test_http_get_managed_update_reports_reviewed_candidate(update_surface):
    request, _, release, launched = update_surface
    _checked(release)
    status, result = request("GET", "/api/managed-updates")
    assert status == 200 and result["check"]["target_version"] == VERSION
    assert result["check"]["revision"] == REVISION and not launched


def test_http_post_managed_update_requires_exact_candidate(update_surface):
    request, _, release, launched = update_surface
    _checked(release)
    payload = {"action": "install", "version": VERSION, "revision": "b" * 40, "confirm_restart": True}
    status, _ = request("POST", "/api/managed-updates", payload)
    assert status == 409 and not launched
    payload["revision"] = REVISION
    status, result = request("POST", "/api/managed-updates", payload)
    assert status == 202 and result["status"] == "queued"
    assert launched[0][-4:] == ["--expect-version", VERSION, "--expect-revision", REVISION]


@pytest.mark.parametrize("outcome", ["installed", "failed"])
@pytest.mark.parametrize("started_seconds_ago", [0, 60])
def test_managed_update_rejects_candidate_superseded_by_external_report(
    update_surface, outcome, started_seconds_ago,
):
    request, _, release, launched = update_surface
    _checked(release)
    (release.root / "auto-update-report.json").write_text(json.dumps({
        "status": outcome,
        "checked_at": (datetime.now(timezone.utc) - timedelta(seconds=started_seconds_ago)).isoformat(),
    }), encoding="utf-8")
    assert release.status(check=False)["check"]["status"] == "not_checked"
    status, _ = request("POST", "/api/managed-updates", {
        "action": "install", "version": VERSION, "revision": REVISION, "confirm_restart": True,
    })
    assert status == 409 and not launched


def test_desktop_update_rejects_late_report_with_earlier_start(update_surface):
    request, desktop, _, launched = update_surface
    _checked(desktop)
    (desktop.root / "auto-update-desktop.json").write_text(json.dumps({
        "status": "installed",
        "checked_at": (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat(),
    }), encoding="utf-8")
    assert desktop.status(check=False)["check"]["status"] == "not_checked"
    status, _ = request("POST", "/api/updates", {
        "action": "install", "version": VERSION, "revision": REVISION, "confirm_restart": True,
    })
    assert status == 409 and not launched
