from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import command_transactions


def test_index_object_validation_batches_requests(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[str] = []

    def fake_run_hidden(argv, **kwargs):
        request = kwargs["input"]
        calls.append(request)
        object_ids = request.splitlines()
        output = "".join(f"{object_id} blob\n" for object_id in object_ids)
        return SimpleNamespace(returncode=0, stdout=output, stderr="", stdout_truncated=False, stderr_truncated=False)

    monkeypatch.setattr(command_transactions, "run_hidden", fake_run_hidden)
    ids = {f"{index:040x}" for index in range(300)}

    command_transactions._validate_index_objects(tmp_path, ids)

    assert [len(call.splitlines()) for call in calls] == [128, 128, 44]


def test_index_object_validation_rejects_truncated_result(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        command_transactions,
        "run_hidden",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout="", stderr="", stdout_truncated=True, stderr_truncated=False
        ),
    )

    with pytest.raises(OSError, match="cannot validate staged Git index objects"):
        command_transactions._validate_index_objects(tmp_path, {"a" * 40})


def test_stash_guard_confirms_truncated_save_output_by_stash_identity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    guard = command_transactions.TransactionStashHook(root, message="bounded test")
    monkeypatch.setattr(guard, "_is_dirty", lambda: True)
    calls: list[list[str]] = []

    def fake_run_hidden(argv, **kwargs):
        calls.append(list(argv))
        if "rev-parse" in argv:
            return SimpleNamespace(
                returncode=0,
                stdout="a" * 40,
                stderr="",
                stdout_truncated=False,
                stderr_truncated=False,
            )
        assert kwargs["max_output_bytes"] == 1_000_000
        return SimpleNamespace(
            returncode=0, stdout="", stderr="output capped", stdout_truncated=True, stderr_truncated=False
        )

    monkeypatch.setattr(command_transactions, "run_hidden", fake_run_hidden)

    assert guard.save() is True

    assert len(calls) == 2
    assert "stash" in calls[0]
    assert guard.is_stashed is True


@pytest.mark.parametrize("operation", ["restore", "drop"])
def test_stash_mutation_uses_exit_status_when_diagnostics_are_truncated(
    operation: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    hook = command_transactions.TransactionStashHook(root)
    hook._stashed = True
    hook._stash_sha = "b" * 40
    monkeypatch.setattr(hook, "_verified_stash_ref", lambda: "stash@{0}")
    commands: list[list[str]] = []

    def fake_run_hidden(argv, **kwargs):
        commands.append(list(argv))
        assert kwargs["max_output_bytes"] == 1_000_000
        return SimpleNamespace(
            returncode=0, stdout="", stderr="diagnostic capped", stdout_truncated=False, stderr_truncated=True
        )

    monkeypatch.setattr(command_transactions, "run_hidden", fake_run_hidden)

    assert getattr(hook, operation)() is True

    assert len(commands) == 1
    assert "stash" in commands[0]
    assert hook.is_stashed is False
