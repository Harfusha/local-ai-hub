from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shlex
import subprocess
from types import SimpleNamespace
from typing import Any

import pytest

from agent_fixture_support import bootstrap_project
from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStore


class _Artifacts:
    def __init__(self) -> None:
        self.records: list[tuple[dict[str, Any], str]] = []

    def put_json(self, value: dict[str, Any], *, kind: str) -> str:
        self.records.append((value, kind))
        return "artifact-server-stub"


class _VerificationStore:
    def __init__(self) -> None:
        self.receipts: list[Any] = []

    def record(self, receipt: Any) -> Any:
        self.receipts.append(receipt)
        return receipt


def test_cached_success_does_not_mint_command_verification_receipt(tmp_path: Path) -> None:
    artifacts = _Artifacts()
    verification = _VerificationStore()
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")}}, artifacts=artifacts)
    broker.set_verification_store(verification)

    broker._record_command_verification(
        {"success": True, "exit_code": 0},

        task_id="task-a",
        criterion="pytest",
        command="pytest -q",
        command_id="cache_fabricated-id",
        command_digest="a" * 64,
        repository_revision="revision-1",
        duration_ms=2.0,
        project_alias="pytest",
        project_config_digest="config-digest",
        project_environment_sha256="environment-digest",
        cached=True,
    )

    assert artifacts.records == []
    assert verification.receipts == []


def test_command_verification_records_server_run_by_command_id(tmp_path: Path) -> None:
    artifacts = _Artifacts()
    verification = _VerificationStore()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    repo_root = tmp_path / "repository"
    repo_root.mkdir()
    repository_root = str(repo_root.resolve())
    coordination_id = bootstrap_project(repo_root)
    task_store = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite"))
    task_store.create(
        GoalContract(
            goal="record command verification", acceptance_criteria=("pytest",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "pytest": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(
            repository_id=coordination_id,
            task_id="task-a",
            session_id="session-t06-server",
        ),
        task_id="task-a",
        actor="agent",
        repo_root=repository_root,
    )
    broker = CommandBroker({"server": {"state_dir": str(state_dir)}}, artifacts=artifacts)
    broker.set_verification_store(verification)
    broker.set_task_store(task_store)
    command_id = "1" * 32

    result = {"success": True, "exit_code": 0}
    broker._record_command_verification(
        result,

        task_id="task-a",
        criterion="pytest",
        command="pytest -q",
        command_id=command_id,
        command_digest="b" * 64,
        repository_revision="revision-2",
        duration_ms=3.0,
        project_alias="pytest",
        project_config_digest="config-digest",
        project_environment_sha256="environment-digest",
        configured_command_sha256="configured-command-digest",
        caller_arguments_sha256="caller-arguments-digest",
        cached=False,
        repository_root=repository_root,
    )

    assert "verification_receipt_warning" not in result, result
    assert len(artifacts.records) == 1
    assert len(verification.receipts) == 1
    scoped_record = broker.get_command_execution_record(
        command_id,  task_id="task-a", repository_root=str(repo_root)
    )
    assert scoped_record is not None
    assert scoped_record["repository_root"] == str(repo_root.resolve())
    assert broker.get_command_execution_record(
        command_id,  task_id="task-a", repository_root=str(repo_root)
    ) == scoped_record
    assert broker.get_command_execution_record(
        command_id,  task_id="other-task", repository_root=str(repo_root)
    ) is None
    record = broker._get_server_command_execution_record(command_id)
    assert record is not None
    assert record["command_id"] == command_id
    assert record["task_id"] == "task-a"
    assert record["schema"] == "command_execution_record.v2"
    assert "tenant_identity" not in record
    assert record["command_sha256"] == "b" * 64
    assert record["evidence_id"] == "artifact-server-stub"
    assert "issuer" not in record
    record["task_id"] = "forged-task"
    restarted = CommandBroker({"server": {"state_dir": str(tmp_path / "state")}}, artifacts=artifacts)
    persisted = restarted._get_server_command_execution_record(command_id)
    assert persisted is not None
    assert persisted["task_id"] == "task-a"
    assert persisted["schema"] == "command_execution_record.v2"
    assert "tenant_identity" not in persisted


@pytest.mark.parametrize("matches_target", [True, False])
def test_scoped_test_command_resolves_quoted_inventory_path(
    tmp_path: Path, matches_target: bool,
) -> None:
    resource = "tests/test receipt.py"
    test_file = tmp_path / resource
    test_file.parent.mkdir()
    test_file.write_text("def test_receipt():\n    assert True\n", encoding="utf-8")
    criterion = f"test: {resource}"
    profile = {"verified_execution": {"inventory": {
        "scope": "repository",
        "resources": [resource],
        "checks": [{"name": "test"}],
        "include_python_imports": True,
    }}}
    task = SimpleNamespace(contract=SimpleNamespace(slo_profile=profile))
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")}})
    broker.set_task_store(SimpleNamespace(get=lambda task_id: task))
    selected = resource if matches_target else "tests/test receipt other.py"
    argv = ["python", "-m", "pytest", f"{selected}::test_receipt"]
    command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)

    inputs = broker._command_criterion_input_sha256("task-scoped", criterion, command, str(tmp_path))

    expected = {resource: hashlib.sha256(test_file.read_bytes()).hexdigest()} if matches_target else None
    assert inputs == expected


def test_scoped_test_receipt_binds_exact_inventory_inputs(tmp_path: Path) -> None:
    artifacts = _Artifacts()
    verification = _VerificationStore()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    repo_root = tmp_path / "repository"
    repo_root.mkdir()
    repository_root = str(repo_root.resolve())
    tests_dir = repo_root / "tests"
    tests_dir.mkdir()
    test_file = tests_dir / "test_a.py"
    test_file.write_text("def test_a():\n    assert True\n", encoding="utf-8")
    for args in (
        ("init",), ("config", "user.email", "fixture@example.invalid"),
        ("config", "user.name", "Fixture"), ("add", "."),
        ("commit", "-m", "seed command inventory"),
    ):
        subprocess.run(["git", "-C", str(repo_root), *args], check=True, capture_output=True)
    coordination_id = bootstrap_project(repo_root)
    task_store = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite"))
    task_store.create(
        GoalContract(
            goal="verify one inventory test",
            acceptance_criteria=("test: tests/test_a.py",),
            slo_profile={"verified_execution": {
                "version": 1,
                "profile": "implementation",
                "units": {"test: tests/test_a.py": {"evidence_type": "test"}},
                "inventory": {
                    "scope": "repository",
                    "resources": ["tests/test_a.py"],
                    "checks": [{"name": "test", "evidence_type": "test"}],
                    "include_python_imports": True,
                },
            }},
        ),
        ScopeContext(repository_id=coordination_id, task_id="task-scoped"),
        task_id="task-scoped", actor="agent", repo_root=repository_root,
    )
    broker = CommandBroker({"server": {"state_dir": str(state_dir)}}, artifacts=artifacts)
    broker.set_verification_store(verification)
    broker.set_task_store(task_store)
    before = {"tests/test_a.py": hashlib.sha256(test_file.read_bytes()).hexdigest()}

    broker._record_command_verification(
        {"success": True, "exit_code": 0},
        task_id="task-scoped", criterion="test: tests/test_a.py",
        command="pytest tests/test_a.py", command_id="2" * 32,
        command_digest="c" * 64, repository_revision="revision-3",
        duration_ms=2.0, repository_root=repository_root,
        pre_execution_criterion_input_sha256=before,
    )

    assert len(artifacts.records) == 1
    proof = artifacts.records[0][0]
    assert proof["criterion_input_sha256"]["test: tests/test_a.py"]["tests/test_a.py"]
    test_file.write_text("def test_a():\n    assert False\n", encoding="utf-8")
    broker._record_command_verification(
        {"success": True, "exit_code": 0},
        task_id="task-scoped", criterion="test: tests/test_a.py",
        command="pytest tests/test_a.py", command_id="3" * 32,
        command_digest="d" * 64, repository_revision="revision-3",
        duration_ms=2.0, repository_root=repository_root,
        pre_execution_criterion_input_sha256=before,
    )
    assert len(artifacts.records) == 2
    assert "criterion_input_sha256" not in artifacts.records[1][0]
