from __future__ import annotations

import json
from pathlib import Path

import pytest

from local_ai_hub.agent_context import ContextCompiler, ContextRequest
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_incidents import IncidentStore
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
from local_ai_hub.agent_tasks import GoalContract, TaskStore


def _record(
    *,
    scope: AgentScope,
    scope_id: str = "",
    root: Path | None = None,
    repository_id: str = "",
    key: str,
) -> MemoryRecord:
    provenance = {}
    if root is not None:
        provenance["root"] = str(root)
    if repository_id:
        provenance["repository_id"] = repository_id
    return MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=scope,
        scope_id=scope_id,
        key=key,
        value=key,
        status=MemoryStatus.CONFIRMED,
        source="user",
        provenance=provenance,
    )


def _ids(records: list[MemoryRecord]) -> set[str]:
    return {record.record_id for record in records}


def _seed_memory_projections(memory: MemoryStore, records) -> None:
    """Seed lookup projections directly; event publication is outside these tests."""
    for record in records:
        memory._save_record(record)


def test_repository_memory_cannot_fall_back_to_sqlite_before_project_bootstrap(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory = MemoryStore(state)
    root = tmp_path / "repo"
    root.mkdir()
    record = _record(
        scope=AgentScope.REPOSITORY, scope_id=str(root), root=root,
        repository_id="repo-id", key="repository-fact",
    )

    with pytest.raises(ValueError, match="canonical Git knowledge"):
        memory.record(record, actor="user")

    assert memory.get(
        record.record_id, scope=AgentScope.REPOSITORY,
        repository_id="repo-id", root=str(root),
    ) is None


def test_durable_memory_cannot_be_promoted_to_sqlite_repository_scope(tmp_path: Path):
    memory = MemoryStore(AgentStateStore(tmp_path / "agent_state.sqlite3"))
    record = _record(scope=AgentScope.GLOBAL, key="global-fact")
    memory.record(record, actor="user")

    with pytest.raises(ValueError, match="canonical Git knowledge"):
        memory.promote(
            record.record_id, AgentScope.REPOSITORY, approver="user",
            scope=AgentScope.GLOBAL,
        )


def test_durable_project_scopes_are_never_read_from_sqlite_projection(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    memory = MemoryStore(AgentStateStore(tmp_path / "agent_state.sqlite3"))
    durable = [
        _record(scope=AgentScope.REPOSITORY, root=root, repository_id="repo-id", key="repository-fact"),
        _record(scope=AgentScope.TASK, scope_id="task-one", root=root, repository_id="repo-id", key="task-fact"),
        _record(scope=AgentScope.BRANCH, scope_id="main", root=root, repository_id="repo-id", key="branch-fact"),
    ]
    for record in durable:
        memory._save_record(record)
    finding = MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.TASK, scope_id="task-one",
        key="local-finding", value="ephemeral", provenance={"root": str(root)},
    )
    memory._save_record(finding)

    assert memory.find(scope=AgentScope.REPOSITORY, root=str(root), repository_id="repo-id", semantic=False) == []
    assert memory.find(scope=AgentScope.TASK, scope_id="task-one", task_id="task-one", root=str(root), semantic=False) == [finding]
    assert _ids(memory.find_for_context(root=str(root), task_id="task-one", branch="main")) == {finding.record_id}


def test_unpublished_task_memory_candidates_remain_management_readable(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    memory = MemoryStore(AgentStateStore(tmp_path / "agent_state.sqlite3"))
    candidate = MemoryRecord.create(
        kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id="task-one",
        key="candidate-rule", value="needs human review", status=MemoryStatus.CANDIDATE,
        provenance={"root": str(root)},
    )
    memory._save_record(candidate)

    assert memory.find(
        scope=AgentScope.TASK, scope_id="task-one", task_id="task-one", root=str(root),
        status=MemoryStatus.CANDIDATE, semantic=False,
    ) == [candidate]


def test_context_memory_rejects_unbootstrapped_project_and_task_writes(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory = MemoryStore(state)
    root = tmp_path / "repo"
    foreign_root = tmp_path / "other-repo"
    root.mkdir()
    foreign_root.mkdir()
    for record in (
        _record(scope=AgentScope.REPOSITORY, scope_id=str(root), root=root, repository_id="repo-id", key="repo-current"),
        _record(scope=AgentScope.REPOSITORY, scope_id=str(foreign_root), root=foreign_root, repository_id="other-repo-id", key="repo-other-root"),
        _record(scope=AgentScope.TASK, scope_id="task-current", root=root, key="task-current"),
    ):
        with pytest.raises(ValueError):
            memory.record(record, actor="user")

    globals_ = (
        _record(scope=AgentScope.GLOBAL, key="global-one"),
        _record(scope=AgentScope.GLOBAL, key="global-two"),
    )
    for record in globals_:
        memory.record(record, actor="user")

    assert _ids(memory.find_for_context(root=str(root), task_id="task-current")) == _ids(list(globals_))


def test_owner_global_memory_is_available_without_repository_context(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory = MemoryStore(state)
    records = (
        _record(scope=AgentScope.GLOBAL, key="global-one"),
        _record(scope=AgentScope.GLOBAL, key="global-two"),
    )
    for record in records:
        memory.record(record, actor="user")

    assert _ids(memory.find_for_context()) == {
        records[0].record_id,
        records[1].record_id,
    }


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
@pytest.mark.parametrize("seed_projections", [False, True])
def test_context_compiler_excludes_sqlite_repository_memory(tmp_path: Path, seed_projections):
<<<<<<< HEAD
=======
def test_context_compiler_excludes_retired_sqlite_project_memory(tmp_path: Path):
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
def test_context_compiler_excludes_retired_sqlite_project_memory(tmp_path: Path):
>>>>>>> codex/pr9-v4-completion
=======
def test_context_compiler_excludes_retired_sqlite_project_memory(tmp_path: Path):
>>>>>>> codex/pr9-v4-final-publish-20261130
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory = MemoryStore(state)
    root = tmp_path / "repo"
    other_root = tmp_path / "other-repo"
    root.mkdir()
    other_root.mkdir()
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "d5f0fe7e-5184-4e1f-8e3c-a51089446715",
        "mode": "shared",
    }), encoding="utf-8")
    records = {
        "repo_current": _record(scope=AgentScope.REPOSITORY, scope_id=str(root), root=root, repository_id="repo-id", key="repo-current"),
        "repo_foreign": _record(scope=AgentScope.REPOSITORY, scope_id=str(other_root), root=other_root, repository_id="other-id", key="repo-foreign"),
        "global": _record(scope=AgentScope.GLOBAL, key="global-owner-memory"),
    }
    _seed_memory_projections(memory, records.values())
    compiler = ContextCompiler(state, memory_store=memory)

    compiled = compiler.compile(ContextRequest(
        task_id="shared-task", root=str(root), coordination_id="d5f0fe7e-5184-4e1f-8e3c-a51089446715"
    ))
    memory_ids = {
        element.element_id
        for element in compiled.elements
        if element.source_kind == "memory_record"
    }
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    assert memory_ids == {
        records["task_current"].record_id,
        records["global"].record_id,
    }


@pytest.mark.parametrize("seed_projections", [False, True])
def test_task_create_and_resume_keep_global_without_sqlite_repository_memory(tmp_path: Path, seed_projections):
<<<<<<< HEAD
=======
    assert memory_ids == {records["global"].record_id}


def test_task_create_requires_bootstrap_and_context_keeps_owner_global_memory(tmp_path: Path):
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
    assert memory_ids == {records["global"].record_id}


def test_task_create_requires_bootstrap_and_context_keeps_owner_global_memory(tmp_path: Path):
>>>>>>> codex/pr9-v4-completion
=======
    assert memory_ids == {records["global"].record_id}


def test_task_create_requires_bootstrap_and_context_keeps_owner_global_memory(tmp_path: Path):
>>>>>>> codex/pr9-v4-final-publish-20261130
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    memory = MemoryStore(state)
    incidents = IncidentStore(state)
    tasks.set_memory_adoption(
        memory_store=memory,
        context_compiler=ContextCompiler(state, task_store=tasks, memory_store=memory),
        incident_store=incidents,
    )
    root = tmp_path / "repo"
    root.mkdir()
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    foreign_root.mkdir()
    from local_ai_hub.project_config import resolve_project_context

    coordination_id = resolve_project_context(root, state.db_path.parent).coordination_id
    records = {
        "repo_current": _record(scope=AgentScope.REPOSITORY, scope_id=coordination_id, root=root, repository_id=coordination_id, key="repo-current"),
        "repo_foreign": _record(scope=AgentScope.REPOSITORY, scope_id="other-repo", root=foreign_root, repository_id="other-repo", key="repo-foreign"),
        "global_one": _record(scope=AgentScope.GLOBAL, key="global-one"),
        "global_two": _record(scope=AgentScope.GLOBAL, key="global-two"),
    }
    if seed_projections:
        _seed_memory_projections(memory, records.values())
    else:
        for record in records.values():
            memory.record(record, actor="user")
    expected = {
        records["global_one"].record_id,
        records["global_two"].record_id,
    }

    task = tasks.create(
        GoalContract(
            goal="Use current repository and owner-global facts",
            acceptance_criteria=("memory isolation",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "memory isolation": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(repository_id=coordination_id, branch="main", task_id="memory-task"),
        task_id="memory-task",
        repo_root=str(root),
=======
    globals_ = (
        _record(scope=AgentScope.GLOBAL, key="global-one"),
        _record(scope=AgentScope.GLOBAL, key="global-two"),
>>>>>>> codex/pr9-v4-snapshot
=======
    globals_ = (
        _record(scope=AgentScope.GLOBAL, key="global-one"),
        _record(scope=AgentScope.GLOBAL, key="global-two"),
>>>>>>> codex/pr9-v4-completion
=======
    globals_ = (
        _record(scope=AgentScope.GLOBAL, key="global-one"),
        _record(scope=AgentScope.GLOBAL, key="global-two"),
>>>>>>> codex/pr9-v4-final-publish-20261130
    )
    for record in globals_:
        memory.record(record, actor="user")
    stale_repo_memory = _record(
        scope=AgentScope.REPOSITORY, scope_id="repo-id", root=root,
        repository_id="repo-id", key="retired-repository-memory",
    )
    _seed_memory_projections(memory, [stale_repo_memory])

    with pytest.raises(ValueError, match="stable project identity"):
        tasks.create(
            GoalContract(goal="Use current repository and owner-global facts"),
            ScopeContext(repository_id="repo-id", branch="main", task_id="memory-task"),
            task_id="memory-task",
            repo_root=str(root),
        )

    assert _ids(memory.find_for_context()) == _ids(list(globals_))


def test_context_request_rejects_retired_tenant_argument():
    with pytest.raises(TypeError):
        ContextRequest(task_id="task", tenant="retired-label")
