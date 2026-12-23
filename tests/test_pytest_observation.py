import os
import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.pytest_observation import pytest_observation_enabled


def test_observation_requires_explicit_pytest_plugin():
    plugin = ["-p", "local_ai_hub.pytest_observer"]
    assert pytest_observation_enabled(["python", "-m", "pytest", *plugin])
    assert pytest_observation_enabled(["pytest.exe", *plugin])
    assert not pytest_observation_enabled(["python", "script.py", *plugin])
    assert not pytest_observation_enabled(["pytest", "--collect-only"])


@pytest.mark.parametrize("workers", [0, 2])
def test_command_broker_observes_actual_pytest_outcomes(tmp_path, monkeypatch, workers):
    from local_ai_hub.artifacts import ArtifactStore

    if workers:
        pytest.importorskip("xdist")
    root = tmp_path / "project"
    root.mkdir()
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "test_orders.py").write_text(
        "import pytest\n"
        "def test_paid():\n    assert True\n"
        "@pytest.mark.skip\ndef test_skipped():\n    assert False\n"
        "@pytest.mark.xfail\ndef test_expected():\n    assert False\n"
        "def test_failed():\n    assert False\n", encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")}}, artifacts=artifacts, repo_state=None)
    args = [sys.executable, "-m", "pytest", "-p", "local_ai_hub.pytest_observer", "-q"]
    if workers:
        args.extend(["-n", str(workers)])
    args.append("test_orders.py")
    command = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
    result = broker.run(command, str(root), timeout=30, record_incident=False)
    assert result.get("exit_code") == 1, result
    observation = result.get("test_observations")
    assert observation, result
    counts = {row["symbol"]: row["counts"] for row in observation["tests"]}
    assert counts == {"test_paid": {"passed": 1}, "test_skipped": {"skipped": 1},
                      "test_expected": {"xfailed": 1}, "test_failed": {"failed": 1}}
    assert all(row["path"] == "test_orders.py" for row in observation["tests"])
    diagnostic = json.loads(artifacts.get(result["test_observation_artifact_id"])["text"])
    assert diagnostic["verification_receipt"] is False
    assert diagnostic["test_observations"] == observation


def test_observed_tests_are_bound_to_existing_verification_artifact(tmp_path, monkeypatch):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import TaskStore
    from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore, _receipt_evidence_matches
    from local_ai_hub.artifacts import ArtifactStore
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_management import manage_repository_knowledge
    import hashlib
    from tests.agent_fixture_support import bootstrap_project, task_contract

    root = tmp_path / "project"
    project_id = bootstrap_project(root)
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (root / "test_order.py").write_text("def test_paid():\n    assert True\n", encoding="utf-8")
    rule = {"schema_version": 1, "project_id": project_id, "kind": "business_rule", "id": "paid",
            "payload": {"title": "Paid orders", "statement": "Paid orders can ship", "layer": "intended",
                        "verification_targets": [{"path": "test_order.py", "symbol": "test_paid"}]},
            "provenance": {"origin_kind": "manual"}, "relations": [],
            "evidence": [{"schema_version": 1, "path": "test_order.py", "start_line": 1, "end_line": 2,
                          "content_digest": hashlib.sha256((root / "test_order.py").read_bytes()).hexdigest()}]}
    assert RepoKnowledgeStore(root).save(rule, expected_revision="", owner="operator",
                                         idempotency_key="rule", authorize_write=lambda: True)["success"]
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    state = AgentStateStore(tmp_path / "agent.sqlite3")
    tasks = TaskStore(state)
    task = tasks.create(task_contract("Check paid orders", acceptance_criteria=("tests",)),
                        ScopeContext(task_id="test-mapping"), task_id="test-mapping", repo_root=str(root))
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verification = VerificationStore(state, task_store=tasks, artifact_store=artifacts)
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "hub-state")}}, artifacts=artifacts)
    broker.set_verification_store(verification)
    args = [sys.executable, "-m", "pytest", "-p", "local_ai_hub.pytest_observer",
            "-p", "no:cacheprovider", "-q", "test_order.py"]
    command = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
    result = broker.run(command, str(root), timeout=30, task_id=task.task_id, criterion="tests",
                        record_verification=True, record_incident=False)
    assert result.get("success"), result
    receipt = result.get("verification_receipt")
    assert receipt, result
    artifact = artifacts.get(receipt["evidence_id"], max_chars=50000)
    proof = json.loads(artifact["text"])
    assert proof["test_observations"]["tests"][0]["counts"] == {"passed": 1}
    assert proof["test_observations"] == result["test_observations"]
    parsed = VerificationReceipt.from_dict(receipt)
    assert _receipt_evidence_matches(
        parsed, artifacts, expected_owner=parsed.owner, require_repository_revision=True,
        command_execution_record_lookup=broker.get_command_execution_record,
        trusted_repository_root=root, require_execution_provenance=True,
    )
    from local_ai_hub.pytest_observation import resolve_pytest_observation
    targets = [{"path": "test_order.py", "symbol": "test_paid"},
               {"path": "test_order.py", "symbol": "test_missing"}]
    mapped = resolve_pytest_observation(broker, root, task.task_id, parsed.command_id, targets)
    assert mapped["status"] == "current_receipt", (mapped, parsed.repository_revision,
        broker.repo_state.fingerprint(str(root), force=True).get("fingerprint"), parsed.mutation_generation,
        task.checkpoint.state_data)
    assert mapped["targets"][0]["counts"] == {"passed": 1}
    assert mapped["targets"][1]["status"] == "unknown"
    payload = {"action": "inspect_test_receipt", "root": str(root), "kind": "business_rule", "record_id": "paid",
               "task_id": task.task_id, "command_id": parsed.command_id}
    config = {"security": {"allowed_roots": [str(root)]}}
    assert manage_repository_knowledge(config, payload, authorize_operator_write=lambda: False,
                                       command_broker=broker)["status_code"] == 403
    response = manage_repository_knowledge(config, payload, authorize_operator_write=lambda: True, command_broker=broker)
    assert response["receipt"]["targets"][0]["counts"] == {"passed": 1}, response
    assert resolve_pytest_observation(broker, root, "other-task", parsed.command_id, targets)["status"] == "unavailable"
    (root / "test_order.py").write_text("def test_paid():\n    assert False\n", encoding="utf-8")
    assert resolve_pytest_observation(broker, root, task.task_id, parsed.command_id, targets)["status"] == "stale"
