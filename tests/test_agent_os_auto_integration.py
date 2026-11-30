from __future__ import annotations

import json
from pathlib import Path
import subprocess
import threading
import urllib.request
import pytest
import time

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskState, TaskStatus, TaskStore
from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.agent_incidents import IncidentStore
from local_ai_hub.app import LocalAIApp
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub import http_server


def _bootstrap_shared_project(root: Path, project_id: str) -> None:
    control = root / ".local-ai-hub"
    control.mkdir(parents=True, exist_ok=True)
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Hub test"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "hub-test@example.invalid"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "add", ".local-ai-hub/.gitignore"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "initialize shared project"], cwd=root, check=True, capture_output=True)
    RepoKnowledgeStore(root).bootstrap(
        project_id, mode="shared", owner="test", idempotency_key="bootstrap",
        authorize_write=lambda: True,
    )
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "bootstrap canonical project"], cwd=root, check=True, capture_output=True)


def _init_test_repo(root: Path) -> str:
    (root / ".test-marker").write_text("single-owner fixture\n", encoding="utf-8")
    (root / ".local-ai.toml").write_text(
        '[commands.test]\nargv = ["python", "-B", "-c", "print(1)"]\n', encoding="utf-8"
    )
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "e56f2b8e-4f49-4ddd-bf51-a604f2c5ab01",
        "mode": "shared",
    }), encoding="utf-8")
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Hub test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "hub-test@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "add", ".test-marker", ".local-ai.toml", ".local-ai-hub"], cwd=root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "initialize fixture repository"], cwd=root, check=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, text=True, capture_output=True
    ).stdout.strip()


def test_task_store_get_active_task_filtering(tmp_path: Path):
    db_path = tmp_path / "state.db"
    state_store = AgentStateStore(str(db_path))
    task_store = TaskStore(state_store)

    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    repo_a.mkdir()
    repo_b.mkdir()
    project_a = "58b9aa48-8f5c-4b57-bda1-5ab613cf1e65"
    _bootstrap_shared_project(repo_a, project_a)
    _bootstrap_shared_project(repo_b, "b2b5f8b2-a7dc-46bf-bf97-3ef492c7c21e")

    # Empty initially
    assert task_store.get_active_task(repo_root=str(repo_a)) is None

    # Create task 1 for repo_a (status = PLANNED by default)
<<<<<<< HEAD
    contract1 = GoalContract(
        goal="Task 1", acceptance_criteria=("pytest test_a.py passes",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "pytest test_a.py passes": {"evidence_type": "test"},
        }}},
    )
    context1 = ScopeContext(repository_id="coordination-repo-a")
=======
    contract1 = GoalContract(goal="Task 1", acceptance_criteria=("pytest test_a.py passes",))
    context1 = ScopeContext(repository_id=project_a)
>>>>>>> codex/pr9-v4-snapshot
    task1 = task_store.create(contract1, context1, repo_root=str(repo_a))

    # Should find task1 for repo_a, but not repo_b
    active_a = task_store.get_active_task(repo_root=str(repo_a))
    assert active_a is not None
    assert active_a.task_id == task1.task_id
    assert task_store.get_active_task(repo_root=str(repo_b)) is None

    # Transition task1 to ACTIVE
    task1_active = task_store.transition(task1.task_id, TaskStatus.ACTIVE, reason="starting", actor="agent", idempotency_key="t1")
    assert task_store.get_active_task(repo_root=str(repo_a)).task_id == task1.task_id

    # Create task 2 for repo_a (PLANNED)
    contract2 = GoalContract(
        goal="Task 2", acceptance_criteria=("pytest test_a2.py passes",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "pytest test_a2.py passes": {"evidence_type": "test"},
        }}},
    )
    task2 = task_store.create(contract2, context1, repo_root=str(repo_a))

    # task1 is ACTIVE while task2 is PLANNED -> ACTIVE task1 has priority!
    active_priority = task_store.get_active_task(repo_root=str(repo_a))
    assert active_priority.task_id == task1.task_id

    # Complete task1
    task_store.transition(task1.task_id, TaskStatus.CANCELLED, reason="cancelled", actor="agent", idempotency_key="t1_c")

    # Now task2 (PLANNED) is the only active candidate
    active_after = task_store.get_active_task(repo_root=str(repo_a))
    assert active_after.task_id == task2.task_id


def test_command_broker_requires_explicit_task_binding_and_captures_incident(tmp_path: Path):
    db_path = tmp_path / "state.db"
    state_store = AgentStateStore(str(db_path))
    task_store = TaskStore(state_store)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verification_store = VerificationStore(
        state_store, task_store=task_store, artifact_store=artifacts
    )
    task_store.set_verification_store(verification_store)

    incident_store = IncidentStore(state_store)

    class _RepoState:
        def fingerprint(self, cwd):
            revision = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=cwd, check=True, text=True, capture_output=True
            ).stdout.strip()
            return {"fingerprint": revision, "root": str(cwd)}

    state_dir = tmp_path / "broker_state"
    state_dir.mkdir(parents=True, exist_ok=True)

    broker = CommandBroker(
        {
            "server": {"state_dir": str(state_dir)},
            "commands": {"enabled": True, "allow_read": True, "allow_validation": True},
        },
        artifacts,
        _RepoState(),
    )
    broker.set_task_store(task_store)
    broker.set_verification_store(verification_store)
    verification_store.set_command_execution_record_lookup(broker.get_command_execution_record)
    broker.set_incident_store(incident_store)

    repo_dir = tmp_path / "my_project"
    repo_dir.mkdir()
    repo_revision = _init_test_repo(repo_dir)

    contract = GoalContract(
        goal="Run tests",
        acceptance_criteria=("pytest unit tests pass",),
        slo_profile={
            "verified_execution": {
                "version": 1,
                "units": {"pytest unit tests pass": {"evidence_type": "test"}}
            }
        },
    )
    task = task_store.create(
        contract,
        ScopeContext(repository_id="coordination-my-project"),
        repo_root=str(repo_dir),
        repository_revision=repo_revision,
    )
    task_store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="start_key")

    # A root-scoped task can belong to another chat; never adopt it implicitly.
    unbound = broker.run("git status --short", cwd=str(repo_dir), timeout=30)
    assert unbound.get("success") is True
    assert not unbound.get("task_id")
    assert "verification_receipt" not in unbound

    # Explicit binding retains real receipt creation.
    (repo_dir / "test_smoke.py").write_text("def test_smoke():\n    assert True\n", encoding="utf-8")
    res = broker.run("pytest -q test_smoke.py", cwd=str(repo_dir), timeout=60,
                     task_id=task.task_id, criterion="pytest unit tests pass")
    assert res.get("success") is True
    assert res.get("task_id") == task.task_id
    assert res.get("criterion") == "pytest unit tests pass"
    assert isinstance(res.get("verification_receipt"), dict)

    # 2. Failing validation command -> auto captures incident into IncidentStore
    fail_res = broker.run("pytest non_existent_test_file.py", cwd=str(repo_dir), timeout=60,
                          task_id=task.task_id, criterion="pytest unit tests pass")
    assert fail_res.get("success") is False
    assert fail_res.get("incident_id")
    assert fail_res.get("incident_recorded") is True

    from local_ai_hub.agent_policy import Budget, BudgetUnavailableError, PolicyDecision
    def unavailable(*args, **kwargs):
        raise BudgetUnavailableError("budget state unavailable")
    broker.policy_engine = type("Policy", (), {
        "authorize": staticmethod(lambda *args, **kwargs: PolicyDecision(allowed=True)),
        "get_budget": staticmethod(lambda task_id: Budget(task_id=task_id)),
        "consume": staticmethod(unavailable),
    })()
    accounting_failure = broker.run("git status --short", cwd=str(repo_dir), timeout=30,
        task_id=task.task_id, criterion="pytest unit tests pass", bypass_cache=True)
    assert accounting_failure.get("success") is False
    assert accounting_failure.get("budget_accounting_unavailable") is True
    assert not accounting_failure.get("verification_receipt", {}).get("passed")


def test_http_memory_defaults_to_repository_scope_without_implicit_task_context(tmp_path: Path):
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    root = tmp_path / "repo"
    root.mkdir()
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-clean-publish
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "b8075df8-9f84-4a87-95d3-387a074be146",
        "mode": "shared",
    }), encoding="utf-8")
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Hub test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "hub-test@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "add", ".local-ai-hub"], cwd=root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "initialize project identity"], cwd=root, check=True)
<<<<<<< HEAD
=======
    _bootstrap_shared_project(root, "b8075df8-9f84-4a87-95d3-387a074be146")
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
    cfg_path = tmp_path / "config.toml"
    # This scope contract does not need installed code-intelligence tools or models.
    # Keep its Hub instance independent of optional tools in the user's setup.
    cfg_path.write_text(f"""
[local_ai_hub]
config_schema_version = 1

[server]
bind = "127.0.0.1"
port = 11497
state_dir = "{state_dir.as_posix()}"
auto_start_ollama = false

[code_intelligence]
enabled = false
serena_enabled = false
preprocess_serena = false

[setup]
install_dir = "{(tmp_path / 'optional-tools').as_posix()}"
install_optional_tools = false

[prewarm]
enabled = false

[models]
allow_hf_downloads = false

[agent_state]
enabled = true

[security]
allowed_roots = ["{tmp_path.as_posix()}"]
""", encoding="utf-8")

    app = LocalAIApp(str(cfg_path))
    old_app = http_server.APP
    http_server.APP = app

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post_json(endpoint: str, data: dict) -> dict:
        data = {"root": str(root), **data}
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{endpoint}",
            data=json.dumps(data).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AssertionError(exc.read().decode("utf-8", errors="replace")) from exc

    try:
        # Project memory has no runtime SQLite write path.
        with pytest.raises(AssertionError) as retired_write:
            post_json(
                "/api/agent-state/memory",
                {
                    "action": "record",
                    "record": {
                        "kind": "fact",
                        "key": "framework_choice",
                        "value": "FastAPI v2",
                    },
                },
            )
        assert json.loads(str(retired_write.value))["status_code"] == 409

        # Create active task in the migrated Git-identified checkout.
        task_res = post_json(
            "/api/agent-state/tasks",
            {
                "action": "create",
                "task_id": "auto-pack-task-1",
                "contract": {
                    "goal": "Verify context pack auto injection",
                    "acceptance_criteria": ["All tests pass"],
                    "slo_profile": {"verified_execution": {
                        "version": 1,
                        "units": {"All tests pass": {"evidence_type": "test"}},
                    }},
                },
            },
        )
        assert task_res["success"] is True

        # Transition task to active
        post_json(
            "/api/agent-state/tasks",
            {
                "action": "transition",
                "task_id": "auto-pack-task-1",
                "status": "active",
                "reason": "starting",
            },
        )

        # 3. Call /api/context/pack WITHOUT task_id
        pack_res = post_json(
            "/api/context/pack",
            {
                "query": "architecture overview",
                "mode": "adaptive",
            },
        )
        assert pack_res["success"] is True
        assert not pack_res.get("task_id")
        assert "task_context" not in pack_res

    finally:
        server.shutdown()
        server.server_close()
        http_server.APP = old_app
