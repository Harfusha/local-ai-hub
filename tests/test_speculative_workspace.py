from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.service_delegation import ServiceDelegationMixin
from local_ai_hub.speculative_workspace import draft_workspace


@pytest.mark.parametrize("patch", [False, True])
def test_requested_tests_run_against_draft_without_changing_original(tmp_path, patch):
    root = tmp_path / "project"
    root.mkdir()
    original = root / "calc.py"
    original.write_text("def answer():\n    return 1\n", encoding="utf8")
    draft = ("--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def answer():\n-    return 1\n+    return 42\n"
             if patch else "def answer():\n    return 42\n")
    seen = []

    def run(command, cwd, **kwargs):
        seen.append(Path(cwd))
        assert command == "test-command" and kwargs["bypass_cache"] is True
        result = subprocess.run(
            [sys.executable, "-c", "from calc import answer; assert answer() == 42"],
            cwd=cwd, capture_output=True, check=False,
        )
        return {"success": result.returncode == 0, "summary": "synthetic test"}

    service = SimpleNamespace(
        config={}, _generate=lambda *_a, **_kw: {"success": True, "text": draft},
        affected_tests=lambda *_a, **_kw: {"suggested_command": "test-command"},
        commands=SimpleNamespace(run=run),
    )
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "fix answer", "model": "chosen", "root": str(root),
        "file": "calc.py", "verify_tests": True,
    })
    assert result["success"] is True, result
    assert result["verification"]["tests_passed"] is True
    assert result["verification"]["tests_scope"] == "temporary_draft_snapshot"
    assert result["verification"]["snapshot_application"] == ("unified_diff" if patch else "replace_file")
    assert result["verification"]["draft_applied"] is False
    assert original.read_text(encoding="utf8") == "def answer():\n    return 1\n"
    assert len(seen) == 1 and not seen[0].exists()


@pytest.mark.parametrize("path", ["../outside.py", "/absolute.py", "C:/outside.py", ".git/config"])
def test_snapshot_rejects_non_project_targets(tmp_path, path):
    with pytest.raises(ValueError):
        with draft_workspace(str(tmp_path), path, "x = 1"):
            pytest.fail("unsafe target")


def test_snapshot_rejects_patch_for_another_file(tmp_path):
    (tmp_path / "calc.py").write_text("x = 1\n", encoding="utf8")
    patch = "--- a/other.py\n+++ b/other.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    with pytest.raises(ValueError, match="only the requested file"):
        with draft_workspace(str(tmp_path), "calc.py", patch):
            pytest.fail("wrong target")


def test_draft_verification_uses_real_command_broker(tmp_path):
    import os
    import shlex
    from local_ai_hub.command_broker import CommandBroker

    root = tmp_path / "project"
    root.mkdir()
    original = root / "calc.py"
    original.write_text("def answer():\n    return 1\n", encoding="utf8")
    (root / "test_calc.py").write_text(
        "from calc import answer\ndef test_answer():\n    assert answer() == 42\n", encoding="utf8")
    argv = [sys.executable, "-m", "pytest", "-q", "test_calc.py"]
    command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")},
                            "commands": {"enabled": True, "timeout_seconds": 30}})
    service = SimpleNamespace(
        config={}, _generate=lambda *_a, **_kw: {"success": True, "text": "def answer():\n    return 42"},
        affected_tests=lambda *_a, **_kw: {"suggested_command": command}, commands=broker,
    )
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "fix answer", "model": "chosen", "root": str(root),
        "file": "calc.py", "verify_tests": True,
    })
    assert result["success"] is True, result
    assert result["verification"]["tests_passed"] is True, result["verification"]
    assert original.read_text(encoding="utf8") == "def answer():\n    return 1\n"


def test_cancelled_snapshot_never_dispatches_tests(tmp_path):
    import threading
    event = threading.Event()
    event.set()
    with pytest.raises(Exception) as caught:
        with draft_workspace(str(tmp_path), "calc.py", "x = 1", cancel_event=event):
            pytest.fail("cancelled snapshot")
    from local_ai_hub.speculative_workspace import DraftWorkspaceCancelled
    assert isinstance(caught.value, DraftWorkspaceCancelled)


def test_blocked_test_command_is_not_reported_as_completed(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    service = SimpleNamespace(
        config={}, _generate=lambda *_a, **_kw: {"success": True, "text": "x = 1"},
        affected_tests=lambda *_a, **_kw: {"suggested_command": "test-command"},
        commands=SimpleNamespace(run=lambda *_a, **_kw: {
            "success": False, "policy_blocked": True, "request_not_sent": True,
        }),
    )
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "make x", "model": "chosen", "root": str(root),
        "file": "calc.py", "verify_tests": True,
    })
    assert result["success"] is False
    assert result["verification"]["tests_status"] == "not_run"
    assert result["verification"]["tests_passed"] is None

def test_dispatch_exception_does_not_claim_tests_were_not_started(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    calls = []

    def fail_after_dispatch(*args, **kwargs):
        calls.append(args)
        raise OSError("connection lost")

    service = SimpleNamespace(
        config={}, _generate=lambda *_a, **_kw: {"success": True, "text": "x = 1"},
        affected_tests=lambda *_a, **_kw: {"suggested_command": "test-command"},
        commands=SimpleNamespace(run=fail_after_dispatch),
    )
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "make x", "model": "chosen", "root": str(root),
        "file": "calc.py", "verify_tests": True,
    })
    assert len(calls) == 1
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["validated"] is False

def test_python_verification_imports_snapshot_instead_of_original_source(tmp_path, monkeypatch):
    import os
    import shlex
    import subprocess
    import sys
    from local_ai_hub.command_broker import CommandBroker

    root = tmp_path / "project"
    package = root / "src" / "samplepkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf8")
    original = package / "calc.py"
    original.write_text("answer = 1\n", encoding="utf8")
    (root / "test_calc.py").write_text(
        "from samplepkg.calc import answer\ndef test_answer():\n    assert answer == 42\n",
        encoding="utf8",
    )
    monkeypatch.setenv("PYTHONPATH", str(root / "src"))
    argv = [sys.executable, "-m", "pytest", "-q", "test_calc.py"]
    command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")},
                            "commands": {"enabled": True, "timeout_seconds": 30}})
    service = SimpleNamespace(
        config={}, _generate=lambda *_a, **_kw: {"success": True, "text": "answer = 42"},
        affected_tests=lambda *_a, **_kw: {"suggested_command": command}, commands=broker,
    )
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "fix answer", "model": "chosen", "root": str(root),
        "file": "src/samplepkg/calc.py", "verify_tests": True,
    })
    assert result["verification"]["tests_passed"] is True, result
    assert original.read_text(encoding="utf8") == "answer = 1\n"

def test_discovered_pytest_command_works_without_activated_environment(tmp_path, monkeypatch):
    from local_ai_hub.command_broker import CommandBroker
    from local_ai_hub.deterministic import DeterministicEngine

    root = tmp_path / "project"
    (root / "tests").mkdir(parents=True)
    (root / "calc.py").write_text("answer = 1\n", encoding="utf8")
    (root / "tests" / "test_calc.py").write_text(
        "from calc import answer\ndef test_answer():\n    assert answer == 42\n", encoding="utf8"
    )
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "commands": {"enabled": True, "timeout_seconds": 30}}
    engine = DeterministicEngine(config, code_index=SimpleNamespace(impact=lambda *_a: {}))
    (root / "pytest.ini").write_text("[pytest]", encoding="utf8")
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    service = SimpleNamespace(
        config=config, _generate=lambda *_a, **_kw: {"success": True, "text": "answer = 42"},
        affected_tests=engine.affected_tests, commands=CommandBroker(config),
    )
    result = ServiceDelegationMixin.speculative_draft(service, {
        "task": "fix answer", "model": "chosen", "root": str(root),
        "file": "calc.py", "verify_tests": True,
    })
    assert result["verification"]["tests_passed"] is True, result


def test_snapshot_pytest_prefers_project_environment_and_preserves_other_commands(tmp_path):
    import os
    from local_ai_hub.speculative_workspace import snapshot_test_command

    exe = tmp_path / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    exe.parent.mkdir(parents=True)
    exe.touch()
    command = snapshot_test_command("pytest tests/test_calc.py", tmp_path, "pytest")
    assert str(exe) in command
    assert command.endswith(" -m pytest tests/test_calc.py")
    assert snapshot_test_command("npm test", tmp_path, "npm") == "npm test"
