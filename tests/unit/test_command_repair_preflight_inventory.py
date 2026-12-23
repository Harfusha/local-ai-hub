from __future__ import annotations

import subprocess
from types import SimpleNamespace

from local_ai_hub import command_repair
from local_ai_hub.command_repair import CommandRepairMixin


def test_preflight_reports_complete_clean_inventory(tmp_path, monkeypatch):
    calls = []

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        result = subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        result.stdout_truncated = False
        return result

    monkeypatch.setattr(command_repair, "run_hidden", run_hidden)
    result = CommandRepairMixin.preflight(SimpleNamespace(), tmp_path)

    assert result["success"] is True
    assert result["clean"] is True
    assert calls[0][1]["timeout"] == 5
    assert calls[0][1]["max_output_bytes"] == 1_000_000


def test_preflight_does_not_treat_truncated_inventory_as_clean(tmp_path, monkeypatch):
    def run_hidden(argv, **_kwargs):
        result = subprocess.CompletedProcess(argv, 0, stdout="?? first.py\n", stderr="")
        result.stdout_truncated = True
        return result

    monkeypatch.setattr(command_repair, "run_hidden", run_hidden)
    result = CommandRepairMixin.preflight(SimpleNamespace(), tmp_path)

    assert result["success"] is False
    assert result["clean"] is False
    assert result["error_code"] == "git_inventory_incomplete"
    assert result["retryable"] is False
    assert "pass explicit paths" in result["error"]
