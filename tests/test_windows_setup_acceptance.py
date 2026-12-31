"""Acceptance-gate contracts; native runtime evidence comes from Windows CI."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import windows_setup_acceptance as acceptance


def simulated_acceptance(tmp_path, monkeypatch, mutate=lambda *_args: None):
    attempts, probes = [], []

    def bridge(action, work, request, revision):
        install = Path(request["install_dir"])
        if action == "review":
            return {
                "existing": install.exists(), "extra_agent_files": request["extra_agent_files"],
                "review_id": "reviewed",
            }
        assert action == "install"
        assert request["desktop"] is False
        assert request["review_id"] == "reviewed"
        attempt = len(attempts)
        attempts.append(attempt)
        install.mkdir(exist_ok=True)
        Path(request["state_dir"]).mkdir(exist_ok=True)
        desktop_disabled = install / ".desktop-disabled"
        desktop_disabled.write_text("Headless installation requested.\n", encoding="utf-8")
        profile = Path(request["extra_agent_files"]["extra_vscode_mcp_paths"][0])
        entries = json.loads(profile.read_text(encoding="utf-8"))
        entries["servers"]["local-ai"] = {"command": "simulated-installed-client"}
        profile.write_text(json.dumps(entries), encoding="utf-8")
        report_path = install / "setup-report.json"
        report = {
            "status": "completed", "needs_repair": False,
            "installed": {"agent_config": "configured"}, "desktop": {"status": "not_selected"},
        }
        result = {
            "status": "completed", "exit_code": 0, "ready": True,
            "report": str(report_path), "needs_repair": False,
            "desktop": {"status": "not_selected"},
        }
        service = install / "tools" / "service.py"
        service.parent.mkdir(exist_ok=True)
        service.write_bytes((acceptance.ROOT / "tools" / "service.py").read_bytes())
        mutate(attempt, result, report, desktop_disabled)
        report_path.write_text(json.dumps(report), encoding="utf-8")
        return result

    def probe(command, **_kwargs):
        assert "--probe-agent" in command
        probes.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(acceptance, "bridge", bridge)
    monkeypatch.setattr(acceptance.subprocess, "run", probe)
    monkeypatch.setattr(acceptance.sys, "path", list(acceptance.sys.path))
    return SimpleNamespace(
        invoke=lambda: acceptance.exercise("a" * 40, tmp_path), attempts=attempts, probes=probes,
    )


@pytest.mark.parametrize("fresh", [True, False], ids=["fresh-report", "stale-report"])
def test_failed_bridge_reports_only_fresh_allowlisted_codes(tmp_path, monkeypatch, fresh):
    install = tmp_path / "Local AI Hub"
    install.mkdir()
    report_path = install / "setup-report.json"
    secret = "private path and credential"
    previous = {"status": "completed", "installed": {"service": "installed"}, "secret": secret}
    report_path.write_text(json.dumps(previous), encoding="utf-8")

    def run(_command, **_kwargs):
        if fresh:
            report_path.write_text(json.dumps({
                "status": "failed", "failure": {"stage": "core_runtime", "error": secret},
                "installed": {"service": "failed"}, "manual_actions": [secret],
            }), encoding="utf-8")
        (tmp_path / "response.json").write_text(json.dumps({
            "ready": False, "error": secret, "report": secret, "manual_actions": [secret],
        }), encoding="utf-8")
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(acceptance.subprocess, "run", run)
    with pytest.raises(RuntimeError, match=r"Setup install failed \(1\)") as error:
        acceptance.bridge("install", tmp_path, {}, "a" * 40)
    message = str(error.value)
    assert '"ready": false' in message
    assert secret not in message and str(tmp_path) not in message
    if fresh:
        assert '"failure_stage": "core_runtime"' in message
        assert '"service": "failed"' in message
    else:
        assert '"report": "no_fresh_report"' in message
        assert "installed" not in message


@pytest.mark.parametrize("attempt", [0, 1], ids=["fresh", "repair"])
def test_failed_readiness_reports_only_allowlisted_codes(tmp_path, monkeypatch, attempt):
    secret = r"C:\\Users\\private\\secret-token"
    def mutate(current, result, report, marker):
        if current == attempt:
            result.update(ready=False, secret=secret)
            report.update(status="failed", failure={"stage": "core_runtime", "error": secret},
                          installed={"service": "failed", "agent_config": secret, secret: "failed"},
                          manual_actions=[secret], install_dir=secret)
    simulation = simulated_acceptance(tmp_path, monkeypatch, mutate)
    with pytest.raises(RuntimeError, match="did not pass readiness") as error:
        simulation.invoke()
    message = str(error.value)
    assert '"status": "failed"' in message
    assert '"failure_stage": "core_runtime"' in message
    assert '"service": "failed"' in message
    assert secret not in message and "secret-token" not in message
    assert simulation.attempts == list(range(attempt + 1))
    assert len(simulation.probes) == attempt


def test_safe_report_summary_ignores_unknown_and_malformed_values(tmp_path):
    report = tmp_path / "report"
    assert acceptance.safe_setup_report_summary(report) == {"report": "unavailable"}
    report.write_text(json.dumps({"status": "private", "failure": {"stage": "private"},
                                  "installed": {"service": "private"}, "desktop": {"status": "private"}}))
    assert acceptance.safe_setup_report_summary(report) == {"report": "no_allowlisted_codes"}
    report.write_text("invalid json with secret")
    assert acceptance.safe_setup_report_summary(report) == {"report": "unavailable"}


def test_complete_headless_installation_and_repair_are_accepted(tmp_path, monkeypatch):
    simulation = simulated_acceptance(tmp_path, monkeypatch)

    receipt = simulation.invoke()

    assert receipt == {
        "format": 1, "revision": "a" * 40,
        "first_install": "passed", "repair": "passed", "agent_mcp": "passed",
    }
    assert simulation.attempts == [0, 1]
    assert len(simulation.probes) == 2
    assert (tmp_path / "State/operator-note.txt").read_text() == "preserve this state"


def test_installed_service_mismatch_fails_acceptance(tmp_path, monkeypatch):
    def mutate(attempt, result, report, marker):
        if attempt == 1:
            (marker.parent / "tools" / "service.py").write_bytes(b"stale service")

    simulation = simulated_acceptance(tmp_path, monkeypatch, mutate)
    with pytest.raises(RuntimeError, match="service source differs"):
        simulation.invoke()


def test_service_source_evidence_compares_installed_bytes_without_paths(tmp_path):
    checkout_service = tmp_path / "checkout-service.py"
    installed_service = tmp_path / "installed-service.py"
    checkout_service.write_bytes(b"verified service source")
    installed_service.write_bytes(b"stale service source")

    evidence = acceptance.service_source_evidence("a" * 40, checkout_service, installed_service)

    assert evidence == {
        "revision": "a" * 40,
        "checkout_service_sha256": "39b2a455ba6f3e682e5350f496388f7e39002ba1e5137f5107a652d102d24023",
        "installed_service_sha256": "dc4113f2520f62186ba5d49d21ea68a14750efd2aae7ac2de866c64dd64cd003",
        "same_content": False,
    }


@pytest.mark.parametrize("attempt", [0, 1], ids=["fresh", "repair"])
@pytest.mark.parametrize("failure, message", [
    ("response_repair", "components requiring repair"),
    ("report_repair", "persisted setup report requires repair"),
    ("response_desktop", "headless desktop selection"),
    ("report_desktop", "headless desktop selection"),
    ("missing_marker", "regular disabled marker"),
    ("directory_marker", "regular disabled marker"),
])
def test_incomplete_headless_installation_cannot_pass_acceptance(tmp_path, monkeypatch, attempt, failure, message):
    def mutate(current, result, report, desktop_disabled):
        if current != attempt:
            return
        if failure == "response_repair":
            result.update(status="completed_with_manual_steps", needs_repair=True)
        elif failure == "report_repair":
            report.update(status="completed_with_manual_steps", needs_repair=True)
        elif failure == "response_desktop":
            result["desktop"] = {"status": "failed", "error": "unexpected desktop download"}
        elif failure == "report_desktop":
            report["desktop"] = {"status": "installed", "path": "unexpected-desktop.exe"}
        else:
            desktop_disabled.unlink()
            if failure == "directory_marker":
                desktop_disabled.mkdir()

    simulation = simulated_acceptance(tmp_path, monkeypatch, mutate)

    with pytest.raises(RuntimeError, match=message):
        simulation.invoke()

    assert simulation.attempts == list(range(attempt + 1))
    assert len(simulation.probes) == attempt
