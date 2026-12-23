from unittest.mock import Mock

import pytest

from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.command_run import _routine_local_source_edit


@pytest.mark.parametrize("tokens,allowed", [
    (["black", "example.py"], True),
    (["black", "--check", "example.py"], True),
    (["isort", "example.py"], True),
    (["ruff", "format", "example.py"], True),
    (["ruff", "check", "--fix", "example.py"], True),
    (["python", "-m", "ruff", "check", "--fix", "example.py"], True),
    (["eslint", "--fix", "example.js"], True),
    (["biome", "check", "--write", "example.js"], True),
    (["biome", "migrate", "--write", "example.js"], False),
    (["oxlint", "--fix", "example.js"], True),
    (["ruff", "check", "--fix", "../outside.py"], False),
    (["eslint", "--fix-dry-run", "example.js"], False),
    (["python", "-m", "black", "example.py"], True),
    (["python3.13.exe", "-m", "isort", "--check-only", "example.py"], True),
    (["python", "-c", "anything"], False),
    (["python", "-m", "black", "../outside.py"], False),
    (["black", "../outside.py"], False),
    (["black", "example.py", "&&", "git", "add", "."], False),
    (["black", "--config", "example.py"], False),
    (["git", "restore", "example.py"], False),
    (["cargo", "fmt"], True),
    (["cargo", "fmt", "--manifest-path", "../Cargo.toml"], False),
])
def test_local_formatter_scope(tmp_path, tokens, allowed):
    (tmp_path / "Cargo.toml").write_text("", encoding="utf8")
    assert _routine_local_source_edit(tokens, str(tmp_path)) is allowed


@pytest.mark.parametrize("paths", [None, ["example.py"]])
@pytest.mark.parametrize("command", ["black example.py", "isort example.py", "python -m black example.py", "cargo fmt",
                                         "ruff format example.py", "ruff check --fix example.py",
                                         "python -m ruff check --fix example.py", "eslint --fix example.js"])
def test_local_format_runs_without_task_worktree_or_backup(tmp_path, monkeypatch, paths, command):
    (tmp_path / "example.py").write_text("x=1\n", encoding="utf8")
    (tmp_path / "Cargo.toml").write_text("", encoding="utf8")
    broker = CommandBroker(
        {"server": {"state_dir": str(tmp_path)}, "commands": {"allowed": True, "allow_mutating": True}},
        artifacts=None, repo_state=None,
    )
    monkeypatch.setattr(broker, "_unavailable_executable", lambda *a, **k: None)
    monkeypatch.setattr(broker, "_require_task_worktree", Mock(side_effect=AssertionError("unexpected worktree")))
    monkeypatch.setattr(broker, "_run_private_transaction", Mock(side_effect=AssertionError("unexpected transaction")))
    monkeypatch.setattr("local_ai_hub.command_run._snapshot_rollback_scope",
                        Mock(side_effect=AssertionError("unexpected backup")))
    execute = Mock(return_value={"success": True, "exit_code": 0, "stdout": "", "stderr": ""})
    monkeypatch.setattr(broker, "_execute", execute)
    result = broker.run(command, str(tmp_path), force=True, paths=paths)
    assert result["success"] is True
    execute.assert_called_once()
