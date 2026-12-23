from __future__ import annotations

from types import SimpleNamespace

import pytest

import local_ai_hub.opencode_workspace as workspace


def test_git_capture_uses_bounded_separate_streams(monkeypatch, tmp_path):
    calls = []

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout=b"complete output",
            stderr=b"",
            stdout_truncated=False,
            stderr_truncated=False,
        )

    monkeypatch.setattr(workspace, "run_hidden", run_hidden)

    result = workspace._git(tmp_path, "status", "--porcelain", env={"PATH": "git"})

    assert result == b"complete output"
    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert argv == ["git", "-C", str(tmp_path), "status", "--porcelain"]
    assert kwargs["stdout"] == workspace.subprocess.PIPE
    assert kwargs["stderr"] == workspace.subprocess.PIPE
    assert kwargs["max_output_bytes"] == 64_000_000
    assert kwargs["timeout"] == 300


@pytest.mark.parametrize("stream", ["stdout_truncated", "stderr_truncated"])
def test_git_capture_rejects_truncated_output(monkeypatch, tmp_path, stream):
    result = {
        "returncode": 0,
        "stdout": b"partial",
        "stderr": b"",
        "stdout_truncated": False,
        "stderr_truncated": False,
    }
    result[stream] = True
    monkeypatch.setattr(workspace, "run_hidden", lambda *_args, **_kwargs: SimpleNamespace(**result))

    with pytest.raises(workspace.WorkspaceSnapshotError, match="capture limit"):
        workspace._git(tmp_path, "diff", "--cached", env={"PATH": "git"})
