from __future__ import annotations

import pytest

from local_ai_hub.command_run import _routine_local_source_edit
from local_ai_hub.command_validation import classify_formatter_command, is_source_editing_linter


@pytest.mark.parametrize(("tool", "args"), [
    ("prettier", ["--write", "src/file.ts"]),
    ("gofmt", ["-w", "src/file.go"]),
    ("rustfmt", ["src/file.rs"]),
    ("clang-format", ["-i", "src/file.cpp"]),
    ("ruff", ["format", "src/file.py"]),
])
def test_local_formatter_needs_no_task_worktree(tmp_path, tool, args):
    (tmp_path / "src").mkdir()
    assert is_source_editing_linter(tool, args)
    classification = classify_formatter_command(tool, args, {"allow_mutating": True})
    assert classification["class"] == "mutating"
    assert classification["allowed"] is True
    assert _routine_local_source_edit([tool, *args], str(tmp_path))


@pytest.mark.parametrize(("tool", "args"), [
    ("prettier", ["--write", "../outside.ts"]),
    ("gofmt", ["-w", "src/*.go"]),
    ("rustfmt", ["--config-path", "../outside", "src/file.rs"]),
    ("clang-format", ["-i", "--assume-filename=outside", "src/file.cpp"]),
    ("prettier", ["--write", "src/file.ts", "&&"]),
])
def test_formatter_scope_does_not_accept_ambiguous_targets(tmp_path, tool, args):
    assert not _routine_local_source_edit([tool, *args], str(tmp_path))


@pytest.mark.parametrize(("tool", "args"), [
    ("prettier", ["--check", "src/file.ts"]),
    ("gofmt", ["-l", "src/file.go"]),
    ("rustfmt", ["--check", "src/file.rs"]),
    ("clang-format", ["src/file.cpp"]),
])
def test_formatter_read_modes_are_not_source_edits(tool, args):
    assert not is_source_editing_linter(tool, args)


@pytest.mark.parametrize(("tool", "args"), [
    ("prettier", ["--check", "src/file.ts"]),
    ("gofmt", ["-l", "src/file.go"]),
    ("rustfmt", ["--check", "src/file.rs"]),
    ("clang-format", ["--dry-run", "src/file.cpp"]),
])
def test_formatter_check_is_validation(tool, args):
    classification = classify_formatter_command(tool, args, {"allow_validation": True})
    assert classification["class"] == "validation"
    assert classification["allowed"] is True


def test_rustfmt_emit_files_is_mutating():
    assert is_source_editing_linter("rustfmt", ["--emit=files", "src/file.rs"])
    assert is_source_editing_linter("rustfmt", ["--emit", "files", "src/file.rs"])
    assert not is_source_editing_linter("rustfmt", ["--emit", "stdout", "src/file.rs"])


def test_local_formatter_runs_through_broker_without_task(tmp_path):
    import sys
    from local_ai_hub.agent_policy import PolicyEngine
    from local_ai_hub.command_broker import CommandBroker
    from local_ai_hub.command_models import CommandInvocation

    (tmp_path / "src").mkdir()
    target = tmp_path / "src" / "sample.py"
    target.write_text("before", encoding="utf8")
    (tmp_path / "black.py").write_text(
        "from pathlib import Path\nimport sys\nPath(sys.argv[1]).write_text('after', encoding='utf8')\n",
        encoding="utf8",
    )
    broker = CommandBroker({
        "server": {"state_dir": str(tmp_path / "state")},
        "commands": {"enabled": True, "allow_mutating": True},
        "agent_policy": {"enabled": True, "allow_developer_authorized_mutations": True},
    })
    broker.set_policy_engine(PolicyEngine())
    result = broker.run(
        CommandInvocation([sys.executable, "-m", "black", "src/sample.py"], cwd=str(tmp_path)),
        str(tmp_path),
    )
    assert result["success"] is True, result
    assert target.read_text(encoding="utf8") == "after"
