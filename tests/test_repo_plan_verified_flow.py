"""Regressions for actual execution authority versus repository declarations."""

from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import multiprocessing
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest

from local_ai_hub import agent_tasks
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_tasks import GoalContract, ScopeContext, TaskCheckpoint, TaskStatus, TaskStore
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.repo_plan import agent_bridge
from local_ai_hub.repo_plan.storage import RepoPlanStorage
from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError
from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace


def test_agent_status_projection_accepts_only_canonical_completion_status():
    assert agent_bridge.map_agent_status_to_plan_status("completed") == "done"
    assert agent_bridge.map_agent_status_to_plan_status("done") == "planned"


def _bind_from_process(root, state_path, task_id, revision, start, outcomes):
    store = TaskStore(AgentStateStore(state_path))
    outcomes.put(("ready", task_id))
    if not start.wait(15):
        outcomes.put(("error", "start timeout"))
        return
    try:
        result = agent_bridge.bind_plan_execution(
            store, root=root, task_id=task_id, plan_id="plan_work",
            plan_task_id="task_work", expected_revision=revision,
        )
        outcomes.put(("success", result["success"]))
    except Exception as error:
        outcomes.put(("error", str(error)))


def _delayed_plan_sync_from_process(state_path, entered, release, outcomes):
    store = TaskStore(AgentStateStore(state_path))
    real_sync = agent_bridge.sync_checkpoint_to_plan

    def slow_sync(*args, **kwargs):
        entered.set()
        if not release.wait(30):
            raise TimeoutError("plan sync test timed out")
        return real_sync(*args, **kwargs)

    agent_bridge.sync_checkpoint_to_plan = slow_sync
    try:
        store._sync_project_plan_checkpoint(store.get("execution_a"))
        outcomes.put("success")
    except Exception as exc:
        outcomes.put(f"error: {exc}")


def _checkpoint_from_process(state_path, ready, entered, committed, outcomes):
    store = TaskStore(AgentStateStore(state_path))
    real_project = store._sync_project_plan_checkpoint

    def notify(state):
        committed.set()
        return real_project(state)

    store._sync_project_plan_checkpoint = notify
    ready.set()
    if not entered.wait(60):
        outcomes.put("error: first projection did not start")
        return


    try:
        store.checkpoint("execution_a", TaskCheckpoint(phase="implementation", next_action="process update"), actor="agent_a")
        outcomes.put("success")
    except Exception as exc:
        outcomes.put(f"error: {exc}")


def _verified_contract(goal: str, acceptance_criteria: list[str]) -> GoalContract:
    from local_ai_hub.verified_execution import normalize_execution

    graph = normalize_execution(acceptance_criteria, {
        "version": 1,
        "units": {
            criterion: {"dimension": "verification", "evidence_type": "test"}
            for criterion in acceptance_criteria
        },
    })
    return GoalContract(
        goal=goal, acceptance_criteria=acceptance_criteria,
        slo_profile={"verified_execution": graph},
    )


def _crash_during_checkpoint(state_path, point):
    """Terminate a real child at the selected durable-write boundary."""
    store = TaskStore(AgentStateStore(state_path))
    if point == "before_commit":
        store._run_ordered_task_write = lambda *args, **kwargs: os._exit(73)
    elif point == "after_commit":
        store._sync_project_plan_checkpoint = lambda *args, **kwargs: os._exit(73)
    elif point == "after_plan_write":
        real_sync = agent_bridge.sync_checkpoint_to_plan

        def write_then_crash(*args, **kwargs):
            real_sync(*args, **kwargs)
            os._exit(73)

        agent_bridge.sync_checkpoint_to_plan = write_then_crash
    store.checkpoint(
        "execution_a", TaskCheckpoint(phase="implementation", next_action="durable new checkpoint"),
        actor="agent_a",
    )
    os._exit(74)


@pytest.fixture
def environment(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    project_dir = root / ".local-ai-hub"
    project_dir.mkdir()
    (project_dir / ".gitignore").write_text("local/\n", encoding="utf-8")
    (project_dir / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    tasks = TaskStore(state)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verifier = VerificationStore(state, task_store=tasks, artifact_store=artifacts)
    tasks.verification_store = verifier
    criteria = ["tests pass"]
    contract = _verified_contract("Verify real work", criteria)
    task = tasks.create(
        contract,
        context=ScopeContext(repository_id=project_id, session_id="session_a"),
        actor="agent_a", repo_root=str(root), task_id="execution_a",
    )
    storage = RepoPlanStorage(root)
    rel = ".local-ai-hub/plans/plan_work.plan.json"
    data = {
        "schema_version": 1, "id": "plan_work", "title": "Work",
        "description": "", "lifecycle": "active", "spec_refs": [],
        "default_target_ref": "refs/heads/master",
        "tasks": {"task_work": {
            "title": "Work", "description": "", "kind": "code",
            "work_status": "planned", "depends_on": [], "clarifications": [],
            "acceptance_criteria": criteria, "next_action": "", "blocker": None,
            "verified_execution": contract.slo_profile["verified_execution"],
        }},
    }
    result = storage.save_plan_file(rel, data)
    manager = agent_bridge.TaskBindingManager(root)
    binding = manager.bind_task(task.task_id, "plan_work", "task_work", rel)
    return root, tasks, artifacts, verifier, storage, manager, binding, result["file_revision"]


def test_caller_success_cannot_mint_native_receipt(environment):
    root, tasks, artifacts, verifier, *_ = environment
    with pytest.raises(ValueError, match="command_id|trusted|producer"):
        agent_bridge.record_authentic_native_receipt(
            tasks, verifier, artifacts, "execution_a", "tests pass",
            command="python -m pytest never_executed.py", root=root,
            owner="agent_a",
        )


def test_plan_binding_reports_missing_persisted_session(environment):
    root, tasks, *_ = environment
    task = tasks.create(
        _verified_contract("Bind a plan", ["session is persisted"]),
        context=ScopeContext(repository_id=str(root), session_id=""),
        actor="agent_a", repo_root=str(root), task_id="execution_without_session",
    )

    assert task.context.session_id == ""
    with pytest.raises(
        ValueError,
        match="execution task has no persisted session; repair its session before plan binding",
    ):
        agent_bridge.bind_plan_execution(
            tasks, root=str(root),  task_id=task.task_id, plan_id="plan_work",
            plan_task_id="task_work",
        )


def test_plan_binding_rejects_another_existing_repository_root(environment, tmp_path: Path):
    root, tasks, _, _, storage, _, _, plan_revision = environment
    other_root = tmp_path / "other_repo"
    other_root.mkdir()
    plan_rel_path = ".local-ai-hub/plans/plan_work.plan.json"
    _, revision_before = storage.read_plan_file(plan_rel_path)
    assert revision_before == plan_revision

    with pytest.raises(ValueError, match="root does not match the server-managed task scope"):
        agent_bridge.bind_plan_execution(
            tasks, root=str(other_root), task_id="execution_a", plan_id="plan_work",
            plan_task_id="task_work",
        )

    _, revision_after = storage.read_plan_file(plan_rel_path)
    assert revision_after == revision_before


@pytest.mark.parametrize("change", [
    "unrelated_task", "changed_task", "recreated_task", "changed_source", "relocated_checkout",
])
def test_repaired_canonical_task_session_survives_only_unchanged_projection(tmp_path, change):
    from agent_fixture_support import bootstrap_project
    from local_ai_hub.command_broker import CommandBroker
    from local_ai_hub.repo_agent_state import rebuild_agent_state_projection
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_project_tasks import task_file_path

    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    project_id = bootstrap_project(root)
    criteria = ["session is persisted"]
    contract = _verified_contract("Bind a plan", criteria)
    plan = RepoPlanWorkspace(root).create_plan(
        "plan_work", "Work", lifecycle="active", tasks={"task_work": {
            "title": "Work",
            "acceptance_criteria": criteria,
            "verified_execution": contract.slo_profile["verified_execution"],
        }},
    )
    task_id = "execution_without_session"
    author = TaskStore(AgentStateStore(tmp_path / "author" / "agent_state.sqlite"))
    author.create(contract, ScopeContext(repository_id=project_id), repo_root=str(root), task_id=task_id)
    state_dir = tmp_path / "runtime"
    assert rebuild_agent_state_projection(root, state_dir)["success"]
    tasks = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite"))
    imported = tasks.get(task_id)
    assert imported.owner == "canonical-git"
    assert imported.context.session_id == ""
    broker = CommandBroker({"server": {"state_dir": str(state_dir)}})
    broker.set_task_store(tasks)
    repair = broker.repair_task_session(
        task_id, root=str(root), session_id="repaired-session", reason="operator repair",
        authorization_actor="local", authorization_permissions=frozenset(),
    )
    assert repair.context.session_id == "repaired-session"

    if change == "unrelated_task":
        author.create(contract, ScopeContext(repository_id=project_id), repo_root=str(root), task_id="other_task")
    elif change == "changed_task":
        knowledge = RepoKnowledgeStore(root)
        task = knowledge.get("task", task_id, verify_sources=False)
        task["record"]["payload"]["checkpoint"]["next_action"] = "Changed canonical task"
        assert knowledge.save(
            task["record"], expected_revision=task["revision"], owner="fixture",
            idempotency_key="change-repaired-task", authorize_write=lambda: True,
        )["success"]
    elif change == "recreated_task":
        path = task_file_path(root, task_id)
        original = path.replace(path.with_suffix(".previous"))
        path.write_bytes(original.read_bytes())
    elif change == "relocated_checkout":
        root = Path(shutil.copytree(root, tmp_path / "other-checkout"))
    else:
        (root / "source.txt").write_text("changed source", encoding="utf-8")

    assert rebuild_agent_state_projection(root, state_dir)["success"]

    if change != "unrelated_task":
        assert tasks.get(task_id).context.session_id == ""
        with pytest.raises(ValueError, match="execution task has no persisted session"):
            agent_bridge.bind_plan_execution(
                tasks, root=str(root), task_id=task_id, plan_id="plan_work", plan_task_id="task_work",
                expected_revision=plan["file_revision"], session_id="repaired-session",
            )
        return

    bound = agent_bridge.bind_plan_execution(
        tasks, root=str(root), task_id=task_id, plan_id="plan_work", plan_task_id="task_work",
        expected_revision=plan["file_revision"], session_id="repaired-session",
    )
    assert bound["binding"]["session_id"] == "repaired-session"
    events = tasks.state_store.events(f"task:{task_id}")
    repairs = [event for event in events if event.kind == "task.session_repaired"]
    assert len(repairs) == 1
    assert repairs[0].payload["session_id"] == "repaired-session"
    assert repairs[0].payload["reason"] == "operator repair"
    assert repairs[0].payload["authorization_actor"] == "local"
    with pytest.raises(ValueError, match="task already has a session"):
        broker.repair_task_session(
            task_id, root=str(root), session_id="other-session", reason="operator repair",
            authorization_actor="local", authorization_permissions=frozenset(),
        )


def test_bound_checkpoint_performs_filesystem_io_outside_write_transaction(environment, monkeypatch):
    _, tasks, *_ = environment
    transaction_active = False
    original_transaction = agent_tasks.write_transaction

    @contextmanager
    def _tracked_transaction(con, **kwargs):
        nonlocal transaction_active
        with original_transaction(con, **kwargs):
            transaction_active = True
            try:
                yield con
            finally:
                transaction_active = False

    monkeypatch.setattr(agent_tasks, "write_transaction", _tracked_transaction)
    for name in ("open", "read_text", "write_text", "unlink", "replace", "mkdir", "stat"):
        original = getattr(Path, name)

        def _guarded(path, *args, _original=original, _name=name, **kwargs):
            if transaction_active:
                raise AssertionError(f"filesystem operation {_name} ran inside a SQLite write transaction")
            return _original(path, *args, **kwargs)

        monkeypatch.setattr(Path, name, _guarded)

    tasks.checkpoint(
        "execution_a",
        TaskCheckpoint(phase="implementation", next_action="bound transaction probe"),
        actor="agent_a",
    )


def test_delayed_checkpoint_sync_uses_latest_persisted_state(environment):
    _, tasks, _, _, storage, _, binding, _ = environment
    stale = tasks.get("execution_a")
    tasks.checkpoint("execution_a", TaskCheckpoint(phase="implementation", next_action="new action"), actor="agent_a")
    tasks._sync_project_plan_checkpoint(stale)
    plan, _ = storage.read_plan_file(binding.plan_rel_path)
    assert plan["tasks"]["task_work"]["next_action"] == "new action"


def test_checkpoint_clearing_blockers_clears_plan_blocker(environment):
    _, tasks, _, _, storage, _, binding, _ = environment
    tasks.checkpoint("execution_a", TaskCheckpoint(phase="implementation", blockers=("waiting",)), actor="agent_a")
    tasks.checkpoint("execution_a", TaskCheckpoint(phase="implementation", next_action="continue"), actor="agent_a")
    plan, _ = storage.read_plan_file(binding.plan_rel_path)
    assert plan["tasks"]["task_work"]["blocker"] is None


def test_rebinding_repairs_a_missed_checkpoint_sync(environment, monkeypatch):
    root, tasks, _, _, storage, _, binding, _ = environment
    real_sync = agent_bridge.sync_checkpoint_to_plan
    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", lambda **kwargs: (_ for _ in ()).throw(OSError("failed")))
    with pytest.raises(RuntimeError, match="persisted"):
        tasks.checkpoint("execution_a", TaskCheckpoint(phase="implementation", next_action="continue work"), actor="agent_a")
    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", real_sync)
    tasks = TaskStore(AgentStateStore(tasks.state_store.db_path))
    stale_revision = storage.read_plan_file(binding.plan_rel_path)[1]
    result = agent_bridge.bind_plan_execution(
        tasks, root=str(root),  task_id="execution_a", plan_id="plan_work", plan_task_id="task_work",
        expected_revision=stale_revision, session_id="session_a",
    )
    repaired, current_revision = storage.read_plan_file(binding.plan_rel_path)
    assert repaired["tasks"]["task_work"]["next_action"] == "continue work"
    assert result["file_revision"] == current_revision
    assert result["checkpoint_sync"] == "reconciled"


@pytest.mark.parametrize("point,concurrent_edit", [
    ("before_commit", False),
    ("after_commit", False),
    ("after_commit", True),
    ("after_plan_write", False),
])
def test_rebinding_after_process_crash_preserves_checkpoint_and_plan(environment, point, concurrent_edit):
    root, tasks, _, _, storage, _, binding, _ = environment
    for args in (
        ("init", "-q"),
        ("add", binding.plan_rel_path),
        ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-qm", "fixture plan"),
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, timeout=15)
    agent_bridge.bind_plan_execution(
        tasks, root=str(root),  task_id="execution_a", plan_id="plan_work",
        plan_task_id="task_work", session_id="session_a",
    )
    baseline_task = tasks.get("execution_a").checkpoint.next_action
    baseline_plan, _ = storage.read_plan_file(binding.plan_rel_path)
    baseline_action = baseline_plan["tasks"]["task_work"]["next_action"]

    process = multiprocessing.get_context("spawn").Process(
        target=_crash_during_checkpoint, args=(str(tasks.state_store.db_path), point),
    )
    process.start()
    process.join(20)
    if process.is_alive():
        process.terminate()
        process.join(5)
        pytest.fail("checkpoint child did not reach the crash boundary")
    assert process.exitcode == 73

    restarted = TaskStore(AgentStateStore(tasks.state_store.db_path))
    persisted = restarted.get("execution_a")
    plan, revision = storage.read_plan_file(binding.plan_rel_path)
    if point == "before_commit":
        assert persisted.checkpoint.next_action == baseline_task
        assert plan["tasks"]["task_work"]["next_action"] == baseline_action
    else:
        assert persisted.checkpoint.next_action == "durable new checkpoint"
        expected_before_recovery = "durable new checkpoint" if point == "after_plan_write" else baseline_action
        assert plan["tasks"]["task_work"]["next_action"] == expected_before_recovery

    if concurrent_edit:
        plan["tasks"]["task_work"]["next_action"] = "new operator edit"
        revision = storage.save_plan_file(binding.plan_rel_path, plan, expected_revision=revision)["file_revision"]

    def rebind():
        return agent_bridge.bind_plan_execution(
            restarted, root=str(root),  task_id="execution_a", plan_id="plan_work",
            plan_task_id="task_work", session_id="session_a", expected_revision=revision,
        )

    if concurrent_edit:
        with pytest.raises(RepoPlanConflictError, match="conflict|changed"):
            rebind()
        assert storage.read_plan_file(binding.plan_rel_path)[0]["tasks"]["task_work"]["next_action"] == "new operator edit"
        assert restarted.get("execution_a").checkpoint.next_action == "durable new checkpoint"
    else:
        rebind()
        recovered, _ = storage.read_plan_file(binding.plan_rel_path)
        expected = baseline_action if point == "before_commit" else "durable new checkpoint"
        assert recovered["tasks"]["task_work"]["next_action"] == expected
        rebind_revision = storage.read_plan_file(binding.plan_rel_path)[1]
        agent_bridge.bind_plan_execution(
            restarted, root=str(root),  task_id="execution_a", plan_id="plan_work",
            plan_task_id="task_work", session_id="session_a", expected_revision=rebind_revision,
        )
        assert storage.read_plan_file(binding.plan_rel_path)[1] == rebind_revision


def test_rebinding_preserves_newer_operator_plan_edit(environment):
    root, tasks, _, _, storage, _, binding, _ = environment
    agent_bridge.bind_plan_execution(tasks, root=str(root),  task_id="execution_a", plan_id="plan_work",
                                     plan_task_id="task_work", session_id="session_a")
    tasks.checkpoint("execution_a", TaskCheckpoint(phase="implementation", next_action="agent action"), actor="agent_a")
    plan, revision = storage.read_plan_file(binding.plan_rel_path)
    plan["tasks"]["task_work"]["next_action"] = "new operator clarification"
    revision = storage.save_plan_file(binding.plan_rel_path, plan, expected_revision=revision)["file_revision"]
    result = agent_bridge.bind_plan_execution(tasks, root=str(root),  task_id="execution_a", plan_id="plan_work",
                                             plan_task_id="task_work", expected_revision=revision, session_id="session_a")
    assert result["success"]
    assert result["checkpoint_sync"] == "not_pending"
    assert storage.read_plan_file(binding.plan_rel_path)[0]["tasks"]["task_work"]["next_action"] == "new operator clarification"


def test_binding_sync_failure_is_explicit_and_rebinding_recovers(environment, monkeypatch):
    root, tasks, _, _, storage, _, binding, _ = environment
    ws = RepoPlanWorkspace(root)
    ws.edit_task("plan_work", "task_other", title="Other", acceptance_criteria=["tests pass"])
    other_contract = _verified_contract("Other", ["tests pass"])
    plan, revision = storage.read_plan_file(binding.plan_rel_path)
    plan["tasks"]["task_other"]["verified_execution"] = (
        other_contract.slo_profile["verified_execution"]
    )
    storage.save_plan_file(binding.plan_rel_path, plan, expected_revision=revision)
    tasks.create(other_contract,
                 context=ScopeContext(repository_id=str(root), session_id="session_b"),
                 actor="agent_b", repo_root=str(root), task_id="execution_b")
    real_sync = agent_bridge.sync_checkpoint_to_plan

    def fail(**_kwargs):
        raise OSError("simulated plan write failure")

    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", fail)
    with pytest.raises(RuntimeError, match="binding was persisted.*synchronization failed"):
        agent_bridge.bind_plan_execution(tasks, root=str(root),  task_id="execution_b",
                                         plan_id="plan_work", plan_task_id="task_other", session_id="session_b")
    assert agent_bridge.TaskBindingManager(root).get_binding("execution_b").task_id == "execution_b"
    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", real_sync)
    result = agent_bridge.bind_plan_execution(tasks, root=str(root),  task_id="execution_b",
                                             plan_id="plan_work", plan_task_id="task_other", session_id="session_b")
    assert result["success"] and result["file_revision"] == storage.read_plan_file(binding.plan_rel_path)[1]


def test_persisted_checkpoint_sync_failure_can_recover_without_repeating_update(environment, monkeypatch):
    root, tasks, _, _, storage, _, binding, _ = environment
    real_sync = agent_bridge.sync_checkpoint_to_plan

    def fail(**_kwargs):
        raise OSError("simulated plan write failure")

    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", fail)
    with pytest.raises(RuntimeError, match="persisted.*project-plan checkpoint sync failed"):
        tasks.checkpoint("execution_a", TaskCheckpoint(phase="implementation", next_action="persisted action"), actor="agent_a")
    assert tasks.get("execution_a").checkpoint.next_action == "persisted action"
    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", real_sync)
    result = agent_bridge.bind_plan_execution(tasks, root=str(root),  task_id="execution_a",
                                             plan_id="plan_work", plan_task_id="task_work", session_id="session_a")
    assert result["success"]
    assert storage.read_plan_file(binding.plan_rel_path)[0]["tasks"]["task_work"]["next_action"] == "persisted action"


def test_recovery_refuses_to_overwrite_operator_edit_after_sync_failure(environment, monkeypatch):
    root, tasks, _, _, storage, _, binding, _ = environment
    real_sync = agent_bridge.sync_checkpoint_to_plan
    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", lambda **kwargs: (_ for _ in ()).throw(OSError("failed")))
    with pytest.raises(RuntimeError, match="persisted"):
        tasks.checkpoint("execution_a", TaskCheckpoint(phase="implementation", next_action="agent action"), actor="agent_a")
    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", real_sync)
    plan, revision = storage.read_plan_file(binding.plan_rel_path)
    plan["tasks"]["task_work"]["next_action"] = "new operator clarification"
    storage.save_plan_file(binding.plan_rel_path, plan, expected_revision=revision)
    with pytest.raises(RepoPlanConflictError, match="conflict preserved newer plan edits") as error:
        agent_bridge.bind_plan_execution(tasks, root=str(root),  task_id="execution_a", plan_id="plan_work",
                                         plan_task_id="task_work", session_id="session_a")
    assert "plan changed" in str(error.value.__cause__)
    assert storage.read_plan_file(binding.plan_rel_path)[0]["tasks"]["task_work"]["next_action"] == "new operator clarification"
    from types import SimpleNamespace
    from local_ai_hub.http_post_repository_analysis import handle_post_plan
    responses = []
    handler = SimpleNamespace(_send=lambda code, body: responses.append((code, body)))
    services = SimpleNamespace(plan_bind_task=lambda **kwargs: agent_bridge.bind_plan_execution(tasks, **kwargs))
    assert handle_post_plan(handler, {"root": str(root), "task_id": "execution_a", "plan_id": "plan_work",
                                     "plan_task_id": "task_work", "session_id": "session_a"},
                            "/api/coord/plan_bind_task", SimpleNamespace(services=services))
    assert responses[0][0] == 409 and "conflict" in responses[0][1]["error"]


def test_recovery_allows_unrelated_plan_edits(environment, monkeypatch):
    root, tasks, _, _, storage, _, binding, _ = environment
    real_sync = agent_bridge.sync_checkpoint_to_plan
    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", lambda **kwargs: (_ for _ in ()).throw(OSError("failed")))
    with pytest.raises(RuntimeError, match="persisted"):
        tasks.checkpoint("execution_a", TaskCheckpoint(phase="implementation", next_action="continue"), actor="agent_a")
    monkeypatch.setattr(agent_bridge, "sync_checkpoint_to_plan", real_sync)
    plan, revision = storage.read_plan_file(binding.plan_rel_path)
    plan["description"] = "An unrelated operator edit"
    storage.save_plan_file(binding.plan_rel_path, plan, expected_revision=revision)
    result = agent_bridge.bind_plan_execution(tasks, root=str(root),  task_id="execution_a", plan_id="plan_work",
                                             plan_task_id="task_work", session_id="session_a")
    plan, _ = storage.read_plan_file(binding.plan_rel_path)
    assert result["checkpoint_sync"] == "reconciled"
    assert plan["description"] == "An unrelated operator edit"
    assert plan["tasks"]["task_work"]["next_action"] == "continue"


def test_concurrent_checkpoint_sync_does_not_overwrite_newer_update(environment):
    _, tasks, _, _, storage, _, binding, _ = environment
    stale = tasks.get("execution_a")
    entered, release = Event(), Event()

    def project_stale_checkpoint():
        # Pause before taking the lock so either hash-stripe assignment works.
        entered.set()
        assert release.wait(15)
        return tasks._sync_project_plan_checkpoint(stale)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(project_stale_checkpoint)
        try:
            assert entered.wait(10)
            second = pool.submit(tasks.checkpoint, "execution_a", TaskCheckpoint(
                phase="implementation", next_action="new action"), actor="agent_a")
            assert second.result(timeout=10).checkpoint.next_action == "new action"
        finally:
            release.set()
        first.result(timeout=10)
    plan, _ = storage.read_plan_file(binding.plan_rel_path)
    assert plan["tasks"]["task_work"]["next_action"] == "new action"


def test_cross_process_checkpoint_sync_retains_newer_update(environment):
    _, tasks, _, _, storage, _, binding, _ = environment
    ctx = multiprocessing.get_context("spawn")
    ready, entered, release, committed = ctx.Event(), ctx.Event(), ctx.Event(), ctx.Event()
    outcomes = ctx.Queue()
    state_path = str(tasks.state_store.db_path)
    first = ctx.Process(target=_delayed_plan_sync_from_process, args=(state_path, entered, release, outcomes))
    second = ctx.Process(target=_checkpoint_from_process, args=(state_path, ready, entered, committed, outcomes))
    try:
        second.start()
        # Startup can be slow on CI. Start the concurrency deadline after both workers are ready.
        assert ready.wait(45), "checkpoint worker did not initialize"
        first.start()
        assert entered.wait(45), "first projection did not pause"
        assert committed.wait(15), "newer checkpoint did not persist while the first projection was paused"
        assert tasks.get("execution_a").checkpoint.next_action == "process update"
        release.set()
        first.join(20)
        second.join(20)
        assert first.exitcode == second.exitcode == 0
        results = [outcomes.get(timeout=2), outcomes.get(timeout=2)]
        assert results == ["success", "success"], results
    finally:
        release.set()
        for process in (first, second):
            if process.is_alive():
                process.terminate()
                process.join(timeout=10)
        outcomes.close()
        outcomes.join_thread()
    plan, _ = storage.read_plan_file(binding.plan_rel_path)
    assert plan["tasks"]["task_work"]["next_action"] == "process update"


def test_actual_contract_changes_with_adopted_requirements(environment):
    root, tasks, _, _, storage, _, binding, _ = environment
    result, revision = agent_bridge.reconcile_contract_revision(
        storage, binding, ["tests pass", "new requirement"], "Operator changed scope",
        owner="agent_a", task_store=tasks,
        execution_patch={
            "add_criteria": ["new requirement"],
            "units": {"new requirement": {"dimension": "verification", "evidence_type": "test"}},
        },
    )
    assert result["success"] is True
    assert revision == 2
    assert tasks.get("execution_a").contract.acceptance_criteria == (
        "tests pass", "new requirement",
    )
    assert tasks.get("execution_a").checkpoint.state_data["contract_revision"] == 2


def test_done_file_does_not_verify_delivery(environment):
    root, _, _, _, storage, _, binding, _ = environment
    data, rev = storage.read_plan_file(binding.plan_rel_path)
    task = data["tasks"]["task_work"]
    task["work_status"] = "done"
    task["deliveries"] = {"delivery_target": {
        "target_ref": "refs/heads/master", "accountable_role": "integrator",
        "disposition": "declared_integrated", "reason": "Claim only", "results": [],
    }}
    storage.save_plan_file(binding.plan_rel_path, data, expected_revision=rev)
    card = RepoPlanWorkspace(root).get_board_view()["columns"]["done"][0]
    assert card["verified"] is False
    assert card["verification_status"] != "verified"


def test_session_binding_is_persisted_and_unambiguous(environment):
    root, tasks, _, _, _, _, _, revision = environment
    result = agent_bridge.bind_plan_execution(
        tasks, root=root, task_id="execution_a", plan_id="plan_work",
        plan_task_id="task_work", expected_revision=revision, session_id="session_a",
    )
    assert result["success"] is True
    manager = agent_bridge.TaskBindingManager(root)
    assert manager.get_session_binding("session_a").task_id == "execution_a"
    assert manager.get_session_binding("other_session") is None
    binding_path = root / ".local-ai-hub/local/task_bindings.json"
    before = binding_path.read_bytes()
    repeated = agent_bridge.bind_plan_execution(
        tasks, root=root, task_id="execution_a", plan_id="plan_work",
        plan_task_id="task_work", expected_revision=revision, session_id="session_a",
    )
    assert repeated["binding"]["bound_at"] == result["binding"]["bound_at"]
    assert binding_path.read_bytes() == before


def test_added_contract_obligation_starts_without_a_receipt(environment):
    _, tasks, _, _, storage, _, binding, _ = environment
    agent_bridge.reconcile_contract_revision(
        storage, binding, ["tests pass", "new requirement"], "New acceptance",
        owner="agent_a", task_store=tasks,
        execution_patch={
            "add_criteria": ["new requirement"],
            "units": {"new requirement": {"dimension": "verification", "evidence_type": "test"}},
        },
    )
    current = tasks.get("execution_a")
    assert current.contract.acceptance_criteria == ("tests pass", "new requirement")
    assert current.verification_receipts == {}
    history = current.checkpoint.state_data["contract_history"]
    assert history[-1]["contract"]["acceptance_criteria"] == ["tests pass"]


def test_rebinding_preserves_lineage_and_rejects_a_different_session(environment):
    root, tasks, _, _, _, manager, _, revision = environment
    manager.bind_task("execution_a", "plan_work", "task_work",
                      ".local-ai-hub/plans/plan_work.plan.json",
                      session_id="session_a", lineage=["previous_attempt"])
    rebound = agent_bridge.bind_plan_execution(
        tasks, root=root, task_id="execution_a", plan_id="plan_work",
        plan_task_id="task_work", expected_revision=revision, session_id="session_a",
    )
    assert rebound["binding"]["lineage"] == ["previous_attempt"]
    with pytest.raises(ValueError, match="session cannot be replaced"):
        manager.bind_task("execution_a", "plan_work", "task_work",
                          ".local-ai-hub/plans/plan_work.plan.json", session_id="other")


def test_stale_or_divergent_lineage_cannot_erase_history(environment):
    root, _, _, _, _, manager, _, _ = environment
    path = ".local-ai-hub/plans/plan_work.plan.json"
    manager.bind_task("execution_a", "plan_work", "task_work", path, lineage=["first", "second"])
    stale = agent_bridge.TaskBindingManager(root)
    result = stale.bind_task("execution_a", "plan_work", "task_work", path, lineage=["first"])
    assert result.lineage == ["first", "second"]
    with pytest.raises(ValueError, match="lineage"):
        stale.bind_task("execution_a", "plan_work", "task_work", path, lineage=["different"])
    assert agent_bridge.TaskBindingManager(root).get_binding("execution_a").lineage == ["first", "second"]


def test_terminal_history_does_not_hide_an_active_plan_binding(environment):
    root, tasks, _, _, _, _, _, revision = environment
    tasks.transition("execution_a", TaskStatus.CANCELLED, reason="superseded", actor="agent_a", idempotency_key="dispose-a")
    for name in ("b", "c"):
        tasks.create(
            _verified_contract("Verify real work", ["tests pass"]),
            context=ScopeContext(repository_id=str(root), session_id=f"session_{name}"),
            actor=f"agent_{name}", repo_root=str(root), task_id=f"execution_{name}",
        )
    revision = RepoPlanWorkspace(root).get_plan("plan_work")["file_revision"]
    result = agent_bridge.bind_plan_execution(
        tasks, root=root, task_id="execution_b", plan_id="plan_work",
        plan_task_id="task_work", expected_revision=revision,
    )
    assert result["success"] is True
    with pytest.raises(ValueError, match="active execution binding"):
        agent_bridge.bind_plan_execution(
            tasks, root=root, task_id="execution_c", plan_id="plan_work",
            plan_task_id="task_work", expected_revision=result["file_revision"],
        )


def test_unknown_prior_binding_requires_reconciliation(environment, monkeypatch):
    root, tasks, _, _, _, _, _, revision = environment
    tasks.create(
        _verified_contract("Verify real work", ["tests pass"]),
        context=ScopeContext(repository_id=str(root), session_id="session_b"),
        actor="agent_b", repo_root=str(root), task_id="execution_b",
    )
    original_get = tasks.get
    monkeypatch.setattr(tasks, "get", lambda task_id: None if task_id == "execution_a" else original_get(task_id))
    with pytest.raises(ValueError, match="unresolved prior binding"):
        agent_bridge.bind_plan_execution(
            tasks, root=root, task_id="execution_b", plan_id="plan_work",
            plan_task_id="task_work", expected_revision=revision,
        )


def test_failed_attempt_remains_reserved_because_it_can_resume(environment):
    root, tasks, _, _, _, _, _, _ = environment
    tasks.fail("execution_a", reason="retry possible", actor="agent_a")
    tasks.create(
        _verified_contract("Verify real work", ["tests pass"]),
        context=ScopeContext(repository_id=str(root), session_id="session_b"),
        actor="agent_b", repo_root=str(root), task_id="execution_b",
    )
    revision = RepoPlanWorkspace(root).get_plan("plan_work")["file_revision"]
    with pytest.raises(ValueError, match="failed execution binding"):
        agent_bridge.bind_plan_execution(
            tasks, root=root, task_id="execution_b", plan_id="plan_work",
            plan_task_id="task_work", expected_revision=revision,
        )


def test_stale_manager_does_not_overwrite_another_binding_update(environment):
    root, _, _, _, _, manager, _, _ = environment
    stale_manager = agent_bridge.TaskBindingManager(root)
    manager.bind_task("execution_a", "plan_work", "task_work",
                      ".local-ai-hub/plans/plan_work.plan.json", contract_revision=2)
    stale_manager.bind_task("execution_b", "plan_work", "other_task",
                            ".local-ai-hub/plans/plan_work.plan.json")
    fresh = agent_bridge.TaskBindingManager(root)
    assert fresh.get_binding("execution_a").contract_revision == 2
    assert fresh.get_binding("execution_b") is not None
    with pytest.raises(ValueError, match="contract revision"):
        stale_manager.bind_task("execution_a", "plan_work", "task_work",
                                ".local-ai-hub/plans/plan_work.plan.json", contract_revision=1)


def test_concurrent_plan_bindings_only_allow_one_active_execution(environment):
    root, tasks, _, _, _, _, _, _ = environment
    tasks.transition("execution_a", TaskStatus.CANCELLED, reason="superseded", actor="agent_a", idempotency_key="dispose-a")
    for name in ("b", "c"):
        tasks.create(
            _verified_contract("Verify real work", ["tests pass"]),
            context=ScopeContext(repository_id=str(root), session_id=f"session_{name}"),
            actor=f"agent_{name}", repo_root=str(root), task_id=f"execution_{name}",
        )
    revision = RepoPlanWorkspace(root).get_plan("plan_work")["file_revision"]
    barrier = Barrier(2)

    def attempt(name):
        barrier.wait(timeout=10)
        try:
            return agent_bridge.bind_plan_execution(
                tasks, root=root, task_id=f"execution_{name}", plan_id="plan_work",
                plan_task_id="task_work", expected_revision=revision,
            )["success"]
        except ValueError as error:
            message = str(error)
            assert (
                "active execution binding" in message
                or "expected_revision conflicts with the current plan revision" in message
            )
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ("b", "c")))
    assert sorted(results) == [False, True]


@pytest.mark.skipif(os.name != "nt", reason="Windows file-sharing semantics")
def test_task_binding_retries_transient_windows_replacement_failure(environment, monkeypatch):
    root, tasks, _, _, _, manager, binding, _ = environment
    target = root / ".local-ai-hub/local/task_bindings.json"
    replace = os.replace
    attempts = []

    def replace_with_contention(source, destination, **kwargs):
        if Path(destination) == target:
            attempts.append(destination)
            if len(attempts) == 1:
                raise PermissionError("task binding briefly held open by a reader")
        return replace(source, destination, **kwargs)

    monkeypatch.setattr(os, "replace", replace_with_contention)
    manager.bind_task(
        binding.task_id, binding.plan_id, binding.plan_task_id, binding.plan_rel_path,
        contract_revision=2, task_store=tasks,
    )

    assert len(attempts) == 2
    assert agent_bridge.TaskBindingManager(root).get_binding(binding.task_id).contract_revision == 2


def test_separate_processes_cannot_bind_two_active_attempts(environment):
    root, tasks, _, _, _, _, _, _ = environment
    tasks.transition("execution_a", TaskStatus.CANCELLED, reason="superseded", actor="agent_a", idempotency_key="dispose-a")
    for name in ("b", "c"):
        tasks.create(
            _verified_contract("Verify real work", ["tests pass"]),
            context=ScopeContext(repository_id=str(root), session_id=f"session_{name}"),
            actor=f"agent_{name}", repo_root=str(root), task_id=f"execution_{name}",
        )
    revision = RepoPlanWorkspace(root).get_plan("plan_work")["file_revision"]
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    outcomes = context.Queue()
    processes = [context.Process(target=_bind_from_process, args=(
        str(root), str(root.parent / "agent_state.sqlite"), f"execution_{name}", revision, start, outcomes,
    )) for name in ("b", "c")]
    try:
        for process in processes:
            process.start()
        assert [outcomes.get(timeout=30)[0] for _ in processes] == ["ready", "ready"]
        start.set()
        results = [outcomes.get(timeout=30) for _ in processes]
        for process in processes:
            process.join(timeout=10)
            assert process.exitcode == 0
        assert sum(kind == "success" and value is True for kind, value in results) == 1, results
        conflict_markers = (
            "active execution binding",
            "expected_revision conflicts with the current plan revision",
        )
        assert sum(
            kind == "error" and any(marker in value for marker in conflict_markers)
            for kind, value in results
        ) == 1, results
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=10)
        outcomes.close()
        outcomes.join_thread()


def test_pending_contract_retry_uses_hash_name_and_atomic_scoped_file(environment):
    root, _, _, _, storage, _, binding, _ = environment
    binding.task_id = "../../outside"
    target = agent_bridge._persist_pending_contract_reconciliation(
        storage, binding, {"task_id": binding.task_id, "contract_revision": 2},
    )
    expected_parent = (root / ".local-ai-hub/local/pending-contract-reconciliation").resolve()
    assert target.parent == expected_parent
    assert target.name == hashlib.sha256(binding.task_id.encode()).hexdigest() + ".json"
    assert json.loads(target.read_text(encoding="utf-8"))["task_id"] == binding.task_id
