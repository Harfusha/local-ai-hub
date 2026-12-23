from unittest.mock import Mock

import pytest

from local_ai_hub.command_broker import CommandBroker


@pytest.mark.parametrize("command", [
    "ruff format example.py", "ruff check --fix example.py",
    "python -m ruff format example.py", "python -m ruff check --fix-only example.py",
    "eslint --fix example.js", "oxlint --fix example.js", "biome check --write example.js",
    "ruff-0.9 check --fix example.py", "eslint-9 --fix example.js",
])
def test_lint_fixes_are_mutations_not_cached_validation(tmp_path, command):
    broker = CommandBroker(
        {"server": {"state_dir": str(tmp_path)}, "commands": {"allow_mutating": False}},
        artifacts=None, repo_state=None,
    )
    result = broker.classify(command)
    assert result["class"] == "mutating"
    assert result["cacheable"] is False
    assert result["allowed"] is False


@pytest.mark.parametrize("command", [
    "ruff format --check example.py", "ruff check example.py",
    "python -m ruff format --check example.py", "eslint --fix-dry-run example.js",
    "ruff format --help",
])
def test_lint_checks_remain_validation(tmp_path, command):
    broker = CommandBroker({"server": {"state_dir": str(tmp_path)}}, artifacts=None, repo_state=None)
    assert broker.classify(command)["class"] == "validation"


def test_local_lint_fix_runs_each_time_without_task_transaction(tmp_path, monkeypatch):
    (tmp_path / "example.py").write_text("x=1\n", encoding="utf8")
    broker = CommandBroker(
        {"server": {"state_dir": str(tmp_path)}, "commands": {"allow_mutating": True}},
        artifacts=None, repo_state=None,
    )
    monkeypatch.setattr(broker, "_unavailable_executable", lambda *a, **k: None)
    monkeypatch.setattr(broker, "_run_private_transaction", Mock(side_effect=AssertionError("unexpected transaction")))
    execute = Mock(return_value={"success": True, "exit_code": 0, "stdout": "", "stderr": ""})
    monkeypatch.setattr(broker, "_execute", execute)
    for _ in range(2):
        assert broker.run("ruff check --fix example.py", str(tmp_path))["success"]
    assert execute.call_count == 2
