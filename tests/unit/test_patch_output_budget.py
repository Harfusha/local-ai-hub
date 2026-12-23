from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from local_ai_hub import command_rollback
from local_ai_hub.command_rollback import _patch_write_paths, simulate_patch


def test_patch_write_set_rejects_truncated_numstat(tmp_path: Path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 0, stdout=b"1\t1\tpartial.py\0", stderr=b"")
    result.stdout_truncated = True
    run = Mock(return_value=result)
    monkeypatch.setattr(command_rollback, "run_hidden", run)

    with pytest.raises(ValueError, match="write-set output exceeded"):
        _patch_write_paths(tmp_path, b"patch", 5)

    assert run.call_args.kwargs["max_output_bytes"] == 1_000_000


def test_simulate_patch_does_not_parse_partial_numstat_as_complete(tmp_path: Path, monkeypatch):
    result = subprocess.CompletedProcess(["git"], 0, stdout=b"1\t1\tpartial.py\0", stderr=b"")
    result.stdout_truncated = True
    run = Mock(return_value=result)
    monkeypatch.setattr(command_rollback, "run_hidden", run)

    response = simulate_patch(tmp_path, "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-a\n+b\n")

    assert response["valid"] is False
    assert response["files"] == []
    assert response["error"] == "patch metadata output exceeded its capture limit"
    assert run.call_count == 1
