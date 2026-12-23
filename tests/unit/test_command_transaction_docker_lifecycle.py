from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub import command_broker  # noqa: F401 - load the mixin's owning service first
from local_ai_hub import command_transaction_journal


def _result(returncode: int = 0, stdout: str = "", *, truncated: bool = False):
    return SimpleNamespace(
        returncode=returncode,
        stdout=stdout,
        stderr="",
        stdout_truncated=truncated,
        stderr_truncated=False,
    )


def test_docker_readiness_rejects_truncated_server_identity(monkeypatch):
    monkeypatch.setattr(command_transaction_journal.shutil, "which", lambda _name: "docker")
    monkeypatch.setattr(command_transaction_journal, "run_hidden", lambda *_args, **_kwargs: _result(stdout="partial", truncated=True))

    ready, reason = command_transaction_journal.CommandTransactionJournalMixin._transaction_docker_ready()

    assert ready is False
    assert "unavailable" in reason


def test_container_cleanup_requires_successful_complete_absence_probe(monkeypatch):
    monkeypatch.setattr(command_transaction_journal.shutil, "which", lambda _name: "docker")
    calls = []

    def fake_run_hidden(argv, **kwargs):
        calls.append((list(argv), kwargs["max_output_bytes"]))
        if argv[1] == "info":
            return _result(stdout="27.0")
        if argv[1] == "rm":
            return _result()
        if argv[1] == "ps":
            return _result(stdout="")
        raise AssertionError(f"unexpected docker command: {argv}")

    monkeypatch.setattr(command_transaction_journal, "run_hidden", fake_run_hidden)

    assert command_transaction_journal.CommandTransactionJournalMixin._transaction_stop_container("fixture-1") is True
    assert [call[0][1] for call in calls] == ["info", "rm", "ps"]
    assert all(cap == 8_000 for _, cap in calls)
    assert calls[2][0][1:] == [
        "ps", "--all", "--no-trunc", "--filter", "name=^/local-ai-fixture-1$", "--format", "{{.ID}}",
    ]


def test_container_cleanup_does_not_treat_docker_error_as_absence(monkeypatch):
    monkeypatch.setattr(command_transaction_journal.shutil, "which", lambda _name: "docker")

    def unavailable_ps(argv, **_kwargs):
        return _result(returncode=1) if argv[1] == "ps" else _result(stdout="27.0")

    monkeypatch.setattr(command_transaction_journal, "run_hidden", unavailable_ps)

    assert command_transaction_journal.CommandTransactionJournalMixin._transaction_stop_container("fixture-2") is False
