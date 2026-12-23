from __future__ import annotations

import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub import deterministic_search
from local_ai_hub.deterministic_search import DeterministicSearchMixin


def _engine():
    engine = SimpleNamespace(_root=lambda root: root)
    engine.batch_replace = DeterministicSearchMixin.batch_replace.__get__(engine)
    return engine


def test_batch_replace_rejects_truncated_git_status_before_edit(tmp_path, monkeypatch):
    target = tmp_path / "file.py"
    target.write_text("value = 1\n", encoding="utf-8")
    result = subprocess.CompletedProcess(["git"], 0, stdout=b" M file.py\n", stderr=b"")
    result.stdout_truncated = True
    run = Mock(return_value=result)
    monkeypatch.setattr(deterministic_search, "run_hidden", run)

    response = _engine().batch_replace(
        str(tmp_path), [{"path": "file.py", "old": "value = 1", "new": "value = 2"}],
    )

    assert response["success"] is False and response["applied"] is False
    assert "Git status output was incomplete" in response["error"]
    assert target.read_text(encoding="utf-8") == "value = 1\n"
    assert run.call_args.kwargs["max_output_bytes"] == 8_000


def test_batch_replace_rejects_truncated_dirty_diff_before_edit(tmp_path, monkeypatch):
    target = tmp_path / "file.py"
    target.write_text("value = 1\n", encoding="utf-8")
    status = subprocess.CompletedProcess(["git"], 0, stdout=b" M file.py\n", stderr=b"")
    diff = subprocess.CompletedProcess(["git"], 0, stdout=b"@@ -1 +1 @@\n-value = 0\n+value = 1\n", stderr=b"")
    diff.stdout_truncated = True
    run = Mock(side_effect=[status, diff])
    monkeypatch.setattr(deterministic_search, "run_hidden", run)

    response = _engine().batch_replace(
        str(tmp_path), [{"path": "file.py", "old": "value = 1", "new": "value = 2"}],
    )

    assert response["success"] is False and response["applied"] is False
    assert "Git diff output was incomplete" in response["error"]
    assert target.read_text(encoding="utf-8") == "value = 1\n"
    assert [call.kwargs["max_output_bytes"] for call in run.call_args_list] == [8_000, 1_000_000]
