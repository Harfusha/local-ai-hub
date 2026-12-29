"""Native update requests through the real loopback handler and update controller."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from local_ai_hub import desktop_updates
from local_ai_hub.client import HubClient
from tests.test_http_route_operation_acceptance import running_http_hub  # noqa: F401
from tools import desktop


def test_desktop_update_bridge_loopback(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    version, revision = "6.1.2", "a" * 40
    candidate = {"success": True, "status": "update_available",
                 "target_version": version, "revision": revision}
    checks, launches = [], []

    def check(command):
        checks.append(list(command))
        return {"success": True, "status": "up_to_date"} if launches else dict(candidate)

    def client():
        hub = HubClient(config_path=str(config), auto_start=False)
        assert hub._http_port == urlsplit(base_url).port
        return hub

    def request(op, **args):
        return desktop.dispatch(SimpleNamespace(_client=client), {"op": op, "args": args})

    monkeypatch.setattr(desktop_updates, "_check_release", check)
    monkeypatch.setattr(desktop_updates, "_launch",
                        lambda root, command, job: launches.append((root, command, job)))

    # Keep the managed install outside the fixture's Git project.
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        prefix = root / ".venv"
        prefix.mkdir()
        script = root / "tools" / "auto_update.py"
        script.parent.mkdir()
        script.touch()
        config = root / "config.toml"
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n[server]\nbind = "127.0.0.1"\n'
            f'port = {urlsplit(base_url).port}\nstate_dir = "{(root / "state").as_posix()}"\n',
            encoding="utf-8",
        )

        def controller():
            with monkeypatch.context() as patch:
                patch.setattr(sys, "prefix", str(prefix))
                patch.setattr(sys, "_base_executable", sys.executable)
                return desktop_updates.DesktopUpdates(str(config))

        updates = controller()
        monkeypatch.setattr(app, "desktop_updates", updates)
        pin = {"version": version, "revision": revision}
        with pytest.raises(ValueError, match="Explicit confirmation"):
            request("update_check")
        assert not checks
        assert request("update_check", confirmed=True)["eligible"]
        updates._thread.join(timeout=5)
        assert request("update_status")["check"] == candidate
        command = [str(Path(sys.executable)), "-I", "-B", str(script)]
        assert checks == [command]
        with pytest.raises(ValueError, match="Explicit confirmation"):
            request("update_install", **pin)
        with pytest.raises(RuntimeError, match="review"):
            request("update_install", confirmed=True, version=version, revision="b" * 40)
        assert not launches
        assert request("update_install", confirmed=True, **pin)["status"] == "queued"
        assert request("update_status")["busy"] is True
        assert len(launches) == 1
        assert launches[0][:2] == (root, [*command, "--apply", "--expect-version", version,
                                          "--expect-revision", revision, "--desktop"])

        report = {**candidate, "status": "installed", "message": "Runtime committed",
                  "desktop": {"success": False, "error": "binary unavailable"},
                  "provider_generation": {"status": "pending", "error": "refresh failed"}}
        (root / "auto-update-desktop.json").write_text(json.dumps(report), encoding="utf-8")
        restarted = controller()
        monkeypatch.setattr(app, "desktop_updates", restarted)
        status = request("update_status")
        restarted._thread.join(timeout=5)
        assert status["report"] == report
        assert status["busy"] is False
        assert request("update_status")["check"]["status"] == "up_to_date"
        assert len(launches) == 1
