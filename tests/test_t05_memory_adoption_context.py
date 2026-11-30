from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from local_ai_hub import trace_context
from local_ai_hub.agent_context import ContextCompiler
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_incidents import IncidentStore
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
from local_ai_hub.agent_tasks import GoalContract, TaskStatus, TaskStore
from local_ai_hub.token_accounting import json_tokens
from task_memory_support import repository_memory_id


def _memory_contract(goal: str) -> GoalContract:
    return GoalContract(
        goal=goal,
        acceptance_criteria=("memory context",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "memory context": {"evidence_type": "test"},
        }}},
    )


def test_task_memory_snapshot_preserves_freshness_provenance_and_evidence(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    memory = MemoryStore(state)
    root = tmp_path / "repo"
    root.mkdir()
    record = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        scope_id=repository_memory_id(root, state),
        key="verified-finding",
        value="keep the scoped lookup",
        status=MemoryStatus.CONFIRMED,
        source="user",
        evidence_ids=("ev-current-1",),
        repository_revision="rev-1",
        path_refs=("src/example.py",),
        provenance={"root": str(root), "repository_id": repository_memory_id(root, state)},
    )
    memory._save_record(record)
    compiler = ContextCompiler(state, task_store=tasks, memory_store=memory)
    tasks.set_memory_adoption(memory_store=memory, context_compiler=compiler, incident_store=IncidentStore(state))

    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    try:
        task = tasks.create(
            _memory_contract("use scoped memory"),
            ScopeContext(repository_id=repository_memory_id(root, state), task_id="memory-task"),
            task_id="memory-task",
            repo_root=str(root),
        )
    finally:
        trace_context.reset_context(token)

    snapshot = task.checkpoint.state_data["memory_context"]
    assert snapshot["schema_version"] == 2
    assert snapshot["context"]["root"] == str(root)
    assert snapshot["context"]["coordination_id"] == repository_memory_id(root, state)
    assert "tenant_key" not in snapshot
    item = snapshot["items"][0]
    assert item["id"] == record.record_id
    assert item["scope"] == "repository"
    assert item["scope_id"] == repository_memory_id(root, state)
    assert item["validity"]["updated_at"] == record.updated_at
    assert item["provenance"]["repository_revision"] == "rev-1"
    assert item["provenance"]["evidence_ids"] == ["ev-current-1"]


def test_task_memory_fallback_is_bounded_and_does_not_echo_error_or_secret(tmp_path: Path):
    class UnavailableCompiler:
        def compile(self, _request):
            raise RuntimeError("private identity api_key=should-not-escape")

    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    memory = MemoryStore(state)
    root = tmp_path / "repo"
    root.mkdir()
    tasks.set_memory_adoption(memory_store=memory, context_compiler=UnavailableCompiler())

    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    try:
        task = tasks.create(
            _memory_contract("continue without unavailable memory"),
            ScopeContext(repository_id=repository_memory_id(root, state), task_id="fallback-task"),
            task_id="fallback-task",
            repo_root=str(root),
        )
    finally:
        trace_context.reset_context(token)

    snapshot = task.checkpoint.state_data["memory_context"]
    assert snapshot["schema_version"] == 2
    assert snapshot["items"] == []
    assert snapshot["warnings"] == [{"code": "memory_context_unavailable"}]
    assert snapshot["estimated_tokens"] == json_tokens(snapshot)
    assert json_tokens(snapshot) <= 512
    assert "private identity" not in str(snapshot)
    assert "api_key" not in str(snapshot)


def test_task_resume_recompiles_context_after_memory_becomes_stale(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    memory = MemoryStore(state)
    root = tmp_path / "repo"
    root.mkdir()
    record = MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.REPOSITORY,
        scope_id=repository_memory_id(root, state),
        key="temporary-fact",
        value="valid before recheck",
        status=MemoryStatus.CONFIRMED,
        source="user",
        provenance={"root": str(root), "repository_id": repository_memory_id(root, state)},
    )
    memory._save_record(record)
    compiler = ContextCompiler(state, task_store=tasks, memory_store=memory)
    tasks.set_memory_adoption(memory_store=memory, context_compiler=compiler)

    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    try:
        task = tasks.create(
            _memory_contract("recheck memory on resume"),
            ScopeContext(repository_id=repository_memory_id(root, state), task_id="stale-task"),
            task_id="stale-task",
            repo_root=str(root),
        )
        assert [item["id"] for item in task.checkpoint.state_data["memory_context"]["items"]] == [record.record_id]
        memory._save_record(replace(record, status=MemoryStatus.STALE))
        tasks.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="test", idempotency_key="stale-start")
        tasks.transition(task.task_id, TaskStatus.BLOCKED, reason="wait", actor="test", idempotency_key="stale-block")
        resumed = tasks.resume(task.task_id, actor="test", idempotency_key="stale-resume")
    finally:
        trace_context.reset_context(token)

    snapshot = resumed.checkpoint.state_data["memory_context"]
    assert record.record_id not in {item["id"] for item in snapshot["items"]}


def test_task_creation_shares_repository_memory_across_worktrees_and_isolates_identity(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    memory = MemoryStore(state)
    root = tmp_path / "repo"
    root.mkdir()
    foreign_root = tmp_path / "foreign-repo"
    foreign_root.mkdir()
    records = {
        "repo": MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            scope_id=repository_memory_id(root, state),
            key="repository-guidance",
            value="shared across worktrees",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(root), "repository_id": repository_memory_id(root, state)},
        ),
        "worktree_a": MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope=AgentScope.WORKTREE,
            scope_id="worktree-a",
            key="local-guidance-a",
            value="only worktree a",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(root), "worktree_id": "worktree-a"},
        ),
        "worktree_b": MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope=AgentScope.WORKTREE,
            scope_id="worktree-b",
            key="local-guidance-b",
            value="only worktree b",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(root), "worktree_id": "worktree-b"},
        ),
        "foreign_repository": MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope=AgentScope.REPOSITORY,
            scope_id=repository_memory_id(foreign_root, state),
            key="foreign-guidance",
            value="must not cross repositories",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": str(foreign_root), "repository_id": repository_memory_id(foreign_root, state)},
        ),
    }
    for record in records.values():
        memory._save_record(record)
    compiler = ContextCompiler(state, task_store=tasks, memory_store=memory)
    tasks.set_memory_adoption(memory_store=memory, context_compiler=compiler)

    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    try:
        task_a = tasks.create(
            _memory_contract("inspect worktree a"),
            ScopeContext(repository_id=repository_memory_id(root, state), clone_id="clone-a", worktree_id="worktree-a", task_id="task-a"),
            task_id="task-a",
            repo_root=str(root),
        )
        task_b = tasks.create(
            _memory_contract("inspect worktree b"),
            ScopeContext(repository_id=repository_memory_id(root, state), clone_id="clone-b", worktree_id="worktree-b", task_id="task-b"),
            task_id="task-b",
            repo_root=str(root),
        )
    finally:
        trace_context.reset_context(token)

    snapshot_a = task_a.checkpoint.state_data["memory_context"]
    snapshot_b = task_b.checkpoint.state_data["memory_context"]
    ids_a = {item["id"] for item in snapshot_a["items"]}
    ids_b = {item["id"] for item in snapshot_b["items"]}
    assert ids_a == {records["repo"].record_id, records["worktree_a"].record_id}
    assert ids_b == {records["repo"].record_id, records["worktree_b"].record_id}
    assert records["foreign_repository"].record_id not in ids_a | ids_b
    assert {item["scope"] for item in snapshot_a["items"]} == {"repository", "worktree"}
    assert {item["scope"] for item in snapshot_b["items"]} == {"repository", "worktree"}
