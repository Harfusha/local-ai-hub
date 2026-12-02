"""Accept confirmed headless shutdown without weakening process-stop checks."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tools.update_transaction import stop_existing_runtime


def stopped_without_manager(backend: str = "systemctl") -> dict:
    reason = {
        "systemctl": "managed_user_unit_not_installed",
        "launchctl": "managed_launch_agent_not_installed",
    }[backend]
    return {
        "success": False, "stopped": True,
        "service_manager": {
            "backend": backend, "reason": reason,
            "supported": False, "success": False, "timed_out": False,
        },
        "supervisor_stopped": True, "hub_stopped": True, "managed_ollama_stopped": True,
        "port_listener_pid": None, "errors": [reason],
    }


@pytest.fixture
def stop_fixture(tmp_path: Path):
    install = tmp_path / "headless installation"
    python = install / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    service = install / "tools/service.py"
    python.parent.mkdir(parents=True)
    service.parent.mkdir()
    python.write_text("test interpreter", encoding="utf-8")
    service.write_text("# installed service entrypoint", encoding="utf-8")
    (install / "config.toml").write_text("# installed config", encoding="utf-8")
    calls = []

    def invoke(stdout, *, returncode=1, stderr=""):
        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)

        return stop_existing_runtime(
            install, python, service, runner,
            env={"LOCAL_AI_CONFIG": "unrelated config", "TEST_PRESERVE": "keep"},
        )

    return invoke, calls, install


@pytest.mark.parametrize("backend", ["systemctl", "launchctl"])
@pytest.mark.parametrize("as_bytes", [False, True])
def test_headless_repair_accepts_complete_process_stop_without_service_registration(stop_fixture, backend, as_bytes):
    invoke, calls, install = stop_fixture
    output = json.dumps(stopped_without_manager(backend))

    accepted, detail = invoke(output.encode("utf-8") if as_bytes else output)

    assert accepted, detail
    assert "stop confirmed" in detail
    assert f"{backend} registration was not installed" in detail
    assert len(calls) == 1
    assert calls[0][0][-1] == "stop"
    assert calls[0][1]["capture"] is True
    assert calls[0][1]["check"] is False
    assert calls[0][1]["env"] == {"LOCAL_AI_CONFIG": str(install / "config.toml"), "TEST_PRESERVE": "keep"}


@pytest.mark.parametrize("key", ["stopped", "supervisor_stopped", "hub_stopped", "managed_ollama_stopped"])
@pytest.mark.parametrize("value", [False, None, 1, "true"])
def test_headless_repair_requires_each_stop_confirmation_to_be_boolean_true(stop_fixture, key, value):
    invoke, _calls, _install = stop_fixture
    report = stopped_without_manager()
    report[key] = value

    accepted, detail = invoke(json.dumps(report))

    assert accepted is False
    assert "not confirmed" in detail


@pytest.mark.parametrize("section, key", [
    (None, "success"), (None, "stopped"), (None, "supervisor_stopped"),
    (None, "hub_stopped"), (None, "managed_ollama_stopped"),
    (None, "port_listener_pid"), (None, "service_manager"), (None, "errors"),
    ("service_manager", "backend"), ("service_manager", "reason"),
    ("service_manager", "supported"), ("service_manager", "success"),
    ("service_manager", "timed_out"),
])
def test_partial_stop_reports_do_not_authorize_replacement(stop_fixture, section, key):
    invoke, _calls, _install = stop_fixture
    report = stopped_without_manager()
    del (report[section] if section else report)[key]
    assert invoke(json.dumps(report))[0] is False


@pytest.mark.parametrize("key, value", [
    ("backend", "unknown"), ("backend", ["systemctl"]),
    ("reason", "systemctl_stop_failed"), ("supported", True),
    ("success", True), ("timed_out", True), ("returncode", 124),
])
def test_manager_failures_and_inconsistent_absence_reports_remain_blocking(stop_fixture, key, value):
    invoke, _calls, _install = stop_fixture
    report = stopped_without_manager()
    report["service_manager"][key] = value
    assert invoke(json.dumps(report))[0] is False


@pytest.mark.parametrize("error", ["disable_marker_write_failed", "hub_stop_unverified", "managed_ollama_stop_unverified"])
def test_additional_stop_errors_remain_blocking_and_visible(stop_fixture, error):
    invoke, _calls, _install = stop_fixture
    report = stopped_without_manager()
    report["errors"].append(error)

    accepted, detail = invoke(json.dumps(report))

    assert accepted is False
    assert error in detail


@pytest.mark.parametrize("listener", [1234, 0, False])
def test_non_null_listener_blocks_payload_replacement(stop_fixture, listener):
    invoke, _calls, _install = stop_fixture
    report = stopped_without_manager()
    report["port_listener_pid"] = listener
    assert invoke(json.dumps(report))[0] is False


@pytest.mark.parametrize("output", [
    None, "", "stopped", "{", "[]", "null", '{"stopped":true}',
    "diagnostic output\n" + json.dumps(stopped_without_manager()),
    b"\xff", pytest.param(" " * (64 * 1024) + json.dumps(stopped_without_manager()), id="oversized"),
])
def test_unknown_malformed_or_oversized_stop_output_is_rejected(stop_fixture, output):
    invoke, _calls, _install = stop_fixture
    assert invoke(output)[0] is False


@pytest.mark.parametrize("returncode", [None, 2, 124, -9, True])
def test_unexpected_exit_code_cannot_be_overridden_by_an_old_stop_report(stop_fixture, returncode):
    invoke, _calls, _install = stop_fixture
    assert invoke(json.dumps(stopped_without_manager()), returncode=returncode)[0] is False


def test_regular_success_and_native_error_diagnostics_are_preserved(stop_fixture):
    invoke, _calls, _install = stop_fixture
    assert invoke("stopped\n", returncode=0)[0] is True
    accepted, detail = invoke("", returncode=2, stderr="cannot load installed config")
    assert accepted is False
    assert "exit=2" in detail
    assert "cannot load installed config" in detail
