from __future__ import annotations

import json
import multiprocessing
import sys

import pytest

from tools import hubctl
from local_ai_hub.operational_mode import load_operational_mode


def _read_mode_in_fresh_process(state_dir, connection):
    try:
        snapshot = load_operational_mode(state_dir)
        connection.send((snapshot.mode, snapshot.revision, snapshot.degraded))
    finally:
        connection.close()


def test_preprocessing_mode_requires_live_hub(monkeypatch, tmp_path):
    class OfflineClient:
        def __init__(self, **kwargs):
            self.config = {"server": {"state_dir": str(tmp_path)}}
        def _online(self, timeout=None):
            return False
    monkeypatch.setattr(hubctl, "HubClient", OfflineClient)
    monkeypatch.setattr(hubctl, "load_config", lambda *_args, **_kwargs: pytest.fail("unexpected config reread"))
    assert "preprocessing" in hubctl.ACTIVITY_MODES
    result = hubctl._activity_mode_request("preprocessing", config_path="unused")
    assert result["success"] is False
    assert load_operational_mode(tmp_path).mode == "active"


def test_preprocessing_mode_reports_incomplete_start():
    result = {"preprocessing_start": {"success": False}, "job_cancellation": {"success": False}}
    assert hubctl._activity_mode_transition_failures(result, "preprocessing") == ["preprocessing start", "job cancellation"]


def test_pause_and_resume_persist_offline_when_hub_is_unavailable(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(hubctl, "load_config", lambda *_args, **_kwargs: pytest.fail("unexpected config reread"))
    class OfflineClient:
        def __init__(self, **_kwargs):
            self.config = {"server": {"state_dir": str(tmp_path)}}

        def _online(self, timeout=None):
            return False

    monkeypatch.setattr(hubctl, "HubClient", OfflineClient)

    monkeypatch.setattr(sys, "argv", ["hubctl", "pause", "--json"])
    assert hubctl.main() == 1
    paused = json.loads(capsys.readouterr().out)
    assert paused["success"] is True
    assert paused["complete"] is False
    assert paused["mode"] == "gaming"
    assert paused["server_status"] == "offline"
    assert paused["transition_failures"] == ["VRAM unload", "accelerator release"]
    assert load_operational_mode(tmp_path).mode == "gaming"

    monkeypatch.setattr(sys, "argv", ["hubctl", "resume", "--json"])
    assert hubctl.main() == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["success"] is True
    assert resumed["complete"] is True
    assert resumed["mode"] == "active"
    assert resumed["server_status"] == "offline"
    assert load_operational_mode(tmp_path).mode == "active"


@pytest.mark.parametrize("mode", ["active", "gaming", "maintenance"])
def test_mode_command_persists_any_mode_when_hub_is_offline(
    monkeypatch, tmp_path, capsys, mode
):
    monkeypatch.setattr(hubctl, "load_config", lambda *_args, **_kwargs: pytest.fail("unexpected config reread"))
    constructors = []

    class OfflineClient:
        def __init__(self, **_kwargs):
            constructors.append(_kwargs)
            self.config = {"server": {"state_dir": str(tmp_path)}}

        def _online(self, timeout=None):
            return False

        def post(self, *_args, **_kwargs):
            raise AssertionError("offline mode sent a mutation")

    monkeypatch.setattr(hubctl, "HubClient", OfflineClient)
    monkeypatch.setattr(sys, "argv", ["hubctl", "mode", mode, "--json"])

    exit_code = hubctl.main()

    result = json.loads(capsys.readouterr().out)
    assert result["success"] is True
    assert result["server_status"] == "offline"
    assert result["complete"] is (mode != "gaming")
    assert exit_code == (1 if mode == "gaming" else 0)
    assert result["mode"] == mode
    assert load_operational_mode(tmp_path).mode == mode
    assert constructors[0]["auto_start"] is False


def test_offline_hubctl_mode_survives_fresh_process_restart(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(hubctl, "load_config", lambda *_args, **_kwargs: pytest.fail("unexpected config reread"))

    class OfflineClient:
        def __init__(self, **_kwargs):
            self.config = {"server": {"state_dir": str(tmp_path)}}

        def _online(self, timeout=None):
            return False

    monkeypatch.setattr(hubctl, "HubClient", OfflineClient)
    monkeypatch.setattr(sys, "argv", ["hubctl", "mode", "gaming", "--json"])

    assert hubctl.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["success"] is True
    assert result["complete"] is False
    assert result["server_status"] == "offline"
    assert result["mode"] == "gaming"

    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    child = context.Process(
        target=_read_mode_in_fresh_process,
        args=(str(tmp_path), writer),
    )
    child.start()
    writer.close()
    try:
        assert reader.poll(10), "fresh process did not load persisted mode"
        snapshot = reader.recv()
    finally:
        reader.close()
        child.join(10)
        if child.is_alive():
            child.terminate()
            child.join(5)

    assert child.exitcode == 0
    assert snapshot == ("gaming", result["revision"], False)


@pytest.mark.parametrize("requested", [None, "active", "gaming", "maintenance", "preprocessing"])
def test_mode_uses_the_same_deferred_config_snapshot_as_actual_client(monkeypatch, tmp_path, requested):
    from pathlib import Path
    from local_ai_hub import client as client_module

    original = client_module.load_config
    state = tmp_path / "original-state"
    replacement = tmp_path / "replacement-state"
    config_path = tmp_path / "config.toml"

    def write_config(state_path):
        config_path.write_text(
            '[local_ai_hub]\nconfig_schema_version=1\n'
            '[hardware]\nprofile="high"\n'
            '[server]\nstate_dir=' + json.dumps(str(state_path)) + '\n',
            encoding="utf-8",
        )

    write_config(state)
    calls = []

    def config_read(path, **kwargs):
        calls.append((Path(path), kwargs))
        return original(path, **kwargs)

    monkeypatch.setattr(client_module, "load_config", config_read)
    # A config replacement after the already bound endpoint observation
    # must not silently retarget this offline request. The next invocation
    # can observe the replacement normally.
    def offline(self, timeout=None):
        assert self.auto_start is False
        write_config(replacement)
        return False

    monkeypatch.setattr(client_module.HubClient, "_online", offline)
    monkeypatch.setattr(hubctl, "load_config", lambda *_args, **_kwargs: pytest.fail("unexpected config reread"))
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda *_args, **_kwargs: pytest.fail("hardware probe"))
    monkeypatch.setattr("local_ai_hub.model_capability_matrix.load_capability_evidence",
                        lambda *_args, **_kwargs: pytest.fail("evidence read"))
    result = hubctl._activity_mode_request(requested, config_path=str(config_path))
    assert calls == [(config_path, {"probe_hardware": False, "include_capability_evidence": False})]
    assert not replacement.exists()
    if requested == "preprocessing":
        assert result["success"] is False
        assert not state.exists()
    else:
        assert result["success"] is True and result["server_status"] == "offline"
        assert result["mode"] == (requested or "active")
        assert load_operational_mode(state).mode == (requested or "active")
        if requested is None:
            assert not state.exists()  # a read did not create state


def test_mode_command_routes_live_transition_through_mode_api(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(
        hubctl,
        "load_config",
        lambda _path=None: {"server": {"state_dir": str(tmp_path)}},
    )
    calls = []

    constructors = []

    class OnlineClient:
        def __init__(self, **_kwargs):
            constructors.append(_kwargs)

        def _online(self, timeout=None):
            return True

        def post(self, path, payload, **kwargs):
            calls.append((path, payload, kwargs))
            return {
                "success": True,
                "mode": "gaming",
                "revision": 2,
                "runtime_unload": {"success": True},
                "accelerator_release": {"success": True},
            }

    monkeypatch.setattr(hubctl, "HubClient", OnlineClient)
    monkeypatch.setattr(sys, "argv", ["hubctl", "mode", "gaming", "--json"])

    assert hubctl.main() == 0

    result = json.loads(capsys.readouterr().out)
    assert result["success"] is True
    assert result["complete"] is True
    assert result.get("server_status") is None
    assert result["revision"] == 2
    assert calls[0][0:2] == ("/api/admin/mode", {"mode": "gaming"})
    assert constructors[0]["auto_start"] is False
    assert load_operational_mode(tmp_path).mode == "active"


def test_mode_command_does_not_fallback_after_uncertain_live_transition(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(
        hubctl,
        "load_config",
        lambda _path=None: {"server": {"state_dir": str(tmp_path)}},
    )

    class OnlineClient:
        def __init__(self, **_kwargs):
            pass

        def _online(self, timeout=None):
            return True

        def post(self, *_args, **_kwargs):
            return {
                "success": False,
                "error": "request delivery outcome is unknown",
                "outcome_unknown": True,
            }

    monkeypatch.setattr(hubctl, "HubClient", OnlineClient)
    monkeypatch.setattr(sys, "argv", ["hubctl", "mode", "gaming", "--json"])

    assert hubctl.main() == 1

    result = json.loads(capsys.readouterr().out)
    assert result.get("server_status") is None
    assert result["outcome_unknown"] is True
    assert load_operational_mode(tmp_path).mode == "active"
