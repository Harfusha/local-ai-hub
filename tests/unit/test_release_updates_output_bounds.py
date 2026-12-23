from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import release_updates


def test_release_check_rejects_truncated_json_result(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def fake_run_hidden(argv, **kwargs):
        calls.append((argv, kwargs["max_output_bytes"], kwargs["timeout"]))
        return SimpleNamespace(
            returncode=0, stdout='{"success": true}', stderr="", stdout_truncated=True, stderr_truncated=False,
        )

    monkeypatch.setattr(release_updates, "run_hidden", fake_run_hidden)

    with pytest.raises(ValueError, match="exceeded its output limit"):
        release_updates._check_release(["update-check"])

    assert calls == [(["update-check", "--json"], 1_000_000, 70)]


def test_update_handoff_keeps_exit_code_as_result_with_capped_diagnostics(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = []

    def fake_run_hidden(argv, **kwargs):
        calls.append((argv, kwargs["max_output_bytes"], kwargs["timeout"]))
        return SimpleNamespace(
            returncode=0, stdout="", stderr="diagnostic capped", stdout_truncated=False, stderr_truncated=True,
        )

    monkeypatch.setattr(release_updates, "run_hidden", fake_run_hidden)

    release_updates._launch(tmp_path, ["approved-updater", "--apply"], "local-ai-hub-update")

    assert len(calls) == 1
    assert calls[0][1:] == (64_000, 20)
    assert calls[0][0][0] in {"powershell.exe", "launchctl", "systemd-run"}
