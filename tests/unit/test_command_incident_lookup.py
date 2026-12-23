from __future__ import annotations

import os
import shlex
import subprocess
import sys

from local_ai_hub.command_broker import CommandBroker


def test_incident_lookup_only_runs_for_failed_commands(tmp_path, monkeypatch, caplog):
    root = tmp_path / "project"
    root.mkdir()
    (root / "test_ok.py").write_text("def test_ok(): assert True\n", encoding="utf8")
    (root / "test_bad.py").write_text("def test_bad(): assert False\n", encoding="utf8")
    lookups = []

    def lookup(*args, **kwargs):
        lookups.append((args, kwargs))
        return [{"id": "incident", "payload": {"root_cause": "known failure"}}]

    monkeypatch.setattr("local_ai_hub.repo_project_incidents.find_project_incidents", lookup)
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")},
                            "commands": {"enabled": True, "timeout_seconds": 30}})

    writes = []
    broker.set_incident_store(type("Store", (), {
        "capture": lambda self, outcome: writes.append(outcome),
        "find_negative_knowledge": lambda self, **kwargs: [],
    })())

    def run(name, **options):
        argv = [sys.executable, "-m", "pytest", "-q", name]
        command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
        return broker.run(command, str(root), bypass_cache=True, record_verification=False, **options)

    assert run("test_ok.py")["success"] is True
    assert not lookups
    assert "Canonical incident lookup unavailable" not in caplog.text
    ordinary = run("test_bad.py")
    assert ordinary["success"] is False
    assert not lookups and not writes
    assert ordinary.get("incident_recorded") is not True
    failed = run("test_bad.py", record_incident=True)
    assert len(writes) == 1
    assert failed["success"] is False
    assert len(lookups) == 1
    assert failed["known_pitfalls"][0]["incident_id"] == "incident"
