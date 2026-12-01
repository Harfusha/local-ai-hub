"""Project command requirements compose with an explicitly typed task graph."""
from __future__ import annotations

import json
import os
import subprocess
import shlex
import sys

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_task_models import GoalContract, TaskStatus
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.verification_rules import evaluate_project_completion


@pytest.mark.parametrize("structured", [False, True], ids=["string-command", "argv-command"])
def test_additional_project_rule_uses_authentic_configured_command_receipt(tmp_path, structured):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (root / ".gitignore").write_text(".local-ai-hub/local/\n__pycache__/\n", encoding="utf-8")
    (root / "test_smoke.py").write_text(
        "import unittest\nclass ArithmeticTest(unittest.TestCase):\n"
        "    def test_addition(self):\n        self.assertEqual(1 + 1, 2)\n",
        encoding="utf-8",
    )
    commands = {"verify": [sys.executable, "-m", "unittest", "-q", "test_smoke.py"],
                "lint": [sys.executable, "-m", "pyflakes", "test_smoke.py"],
                "unrelated": [sys.executable, "-m", "pyflakes", "test_smoke.py"]}
    render_command = subprocess.list2cmdline if os.name == "nt" else shlex.join
    settings = "[commands]\n" + "".join(
        f"{name} = " + ("{ argv = " + json.dumps(argv) + " }" if structured else json.dumps(render_command(argv))) + "\n"
        for name, argv in commands.items()
    ) + '[verification_rules]\nverify = ["lint"]\n'
    (root / ".local-ai.toml").write_text(settings, encoding="utf-8")

    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True, stderr=subprocess.PIPE).strip()

    git("init")
    git("config", "user.name", "Verification fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-m", "project verification fixture")
    revision = git("rev-parse", "HEAD")

    state_dir = tmp_path / "state"
    tasks = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite"))
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(tasks.state_store, task_store=tasks, artifact_store=artifacts)
    task = tasks.create(
        GoalContract(goal="Verify behavior and project policy", acceptance_criteria=("verify",),
                     slo_profile={"verified_execution": {
                         "version": 1, "units": {"verify": {"evidence_type": "test"}},
                     }}),
        ScopeContext(repository_id=project_id, task_id="project-rules"), task_id="project-rules",
        repo_root=str(root), repository_revision=revision,
    )
    tasks.transition(task.task_id, TaskStatus.ACTIVE, actor="agent", reason="Run configured checks",
                     idempotency_key="start-project-verification")

    class GitRevision:
        def fingerprint(self, cwd, force=False):
            assert str(root) == cwd
            return {"fingerprint": git("rev-parse", "HEAD"), "root": str(root)}

    broker = CommandBroker({
        "server": {"state_dir": str(state_dir)},
        "commands": {"enabled": True, "allow_read": True, "allow_validation": True},
    }, artifacts, GitRevision())
    broker.set_task_store(tasks)
    broker.set_verification_store(verifier)
    verifier.set_command_execution_record_lookup(broker.get_command_execution_record)

    result = broker.run_project_command("verify", str(root), task_id=task.task_id,
                                        criterion="verify", timeout=30, bypass_cache=True)
    assert result.get("success") is True, result
    assert result["verification_receipt"]["evidence_type"] == "test"
    before_policy = evaluate_project_completion(verifier, task.task_id, root=root, state_dir=state_dir,
                                                current_revision=revision)
    assert before_policy.complete is False
    assert "lint" in before_policy.unsatisfied_criteria

    policy = broker.run_project_command("lint", str(root), task_id=task.task_id,
                                        criterion="lint", timeout=30, bypass_cache=True)
    assert policy.get("success") is True, policy
    assert isinstance(policy.get("verification_receipt"), dict), policy
    assert policy["verification_receipt"]["evidence_type"] == "source_review"
    completed = evaluate_project_completion(verifier, task.task_id, root=root, state_dir=state_dir,
                                             current_revision=revision)
    assert completed.complete is True, completed.to_dict()
    assert set(completed.satisfied_criteria) == {"verify", "lint"}
    assert completed.execution["coverage"]["verified"] == 2

    unrelated = broker.run_project_command("unrelated", str(root), task_id=task.task_id,
                                           criterion="unrelated", timeout=30, bypass_cache=True)
    assert unrelated.get("success") is True, unrelated
    assert "verification_receipt" not in unrelated
    assert "unrelated" not in tasks.get(task.task_id).verification_receipts

    # A configured command without its broker execution provenance is still
    # insufficient, even when its declared evidence kind was resolved.
    verifier.set_command_execution_record_lookup(lambda *_args, **_kwargs: None)
    missing_provenance = evaluate_project_completion(verifier, task.task_id, root=root, state_dir=state_dir,
                                                      current_revision=revision)
    assert missing_provenance.complete is False
