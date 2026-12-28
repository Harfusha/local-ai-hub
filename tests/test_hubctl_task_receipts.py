import json
import sys
from types import SimpleNamespace

import pytest

import tools.hubctl as hubctl


@pytest.mark.parametrize("action", ["--complete", "--fail"])
@pytest.mark.parametrize("raw", [False, True])
@pytest.mark.parametrize("receipt,confirmed", [
    ({"success": True}, True),
    ({"success": False, "error": "denied"}, False),
    ({}, False),
    ({"success": True, "outcome_unknown": True}, False),
    ({"success": True, "in_progress": True}, False),
    ({"success": True, "operation_not_started": True}, False),
    ({"success": True, "request_not_sent": True}, False),
])
def test_task_mutation_requires_confirmed_receipt(monkeypatch, capsys, action, raw, receipt, confirmed):
    calls = []

    def update(task_id, **kwargs):
        calls.append((task_id, kwargs))
        return receipt

    monkeypatch.setattr(hubctl, "client", lambda: SimpleNamespace(complete_task=update, fail_task=update))
    argv = ["hubctl", "tasks", "--task-id", "task-1", action]
    if raw:
        argv.append("--json")
    monkeypatch.setattr(sys, "argv", argv)

    assert hubctl.main() == (0 if confirmed else 1)
    assert len(calls) == 1
    output = capsys.readouterr()
    if raw:
        assert json.loads(output.out) == receipt
    elif not confirmed:
        assert "Failed to update task" in output.err


def test_status_labels_scheduler_selection_without_claiming_residency(monkeypatch, capsys):
    monkeypatch.setattr(hubctl, "status", lambda *_args: {
        "running": True, "ollama_online": True, "scheduler": {"active_model": "selected-model"},
    })
    monkeypatch.setattr(hubctl, "load_config", lambda *_args: {})
    monkeypatch.setattr(hubctl, "_activity_mode_request", lambda **_kwargs: {"success": True, "mode": "active"})
    monkeypatch.setattr(hubctl, "llama_cpp_backend_selection", lambda _config: "ollama")
    monkeypatch.setattr(sys, "argv", ["hubctl", "status"])

    assert hubctl.main() == 0
    output = capsys.readouterr().out
    assert "Scheduler selection: selected-model" in output
    assert "Active: selected-model" not in output
