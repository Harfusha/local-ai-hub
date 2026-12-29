from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from local_ai_hub.agent_context import ContextCompiler, ContextRequest
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_incidents import IncidentStore
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
from local_ai_hub.agent_tasks import TaskStatus, TaskStore
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from tests.agent_fixture_support import task_contract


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


def test_branch_memory_initializes_fresh_project_after_branch_check(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory = MemoryStore(state)
    root = tmp_path / "fresh-branch-project"
    root.mkdir()
    (root / "README.md").write_text("Branch memory fixture\n", encoding="utf-8")
    subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "--quiet", str(root)],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "initial"],
                   check=True, capture_output=True)

    stale_branch = _record(scope=AgentScope.BRANCH, scope_id="elsewhere", root=root, key="wrong-branch")
    with pytest.raises(ValueError, match="current Git checkout"):
        memory.record(stale_branch, actor="user")
    assert not (root / ".local-ai-hub/project.json").exists()

    record = _record(scope=AgentScope.BRANCH, scope_id="main", root=root, key="branch-guidance")
    saved = memory.record(record, actor="user")

    manifest = json.loads((root / ".local-ai-hub/project.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "shared"
    canonical = RepoKnowledgeStore(root, read_only=True).get("memory", saved.record_id, verify_sources=False)
    assert canonical["record"]["project_id"] == manifest["project_id"]
    assert canonical["record"]["payload"]["scope"] == "branch"
    assert canonical["record"]["payload"]["scope_id"] == "main"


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



def test_context_compiler_excludes_retired_sqlite_project_memory(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    memory = MemoryStore(state)
    root = tmp_path / "repo"
    other_root = tmp_path / "other-repo"
    root.mkdir()
    other_root.mkdir()
    project_id = "d5f0fe7e-5184-4e1f-8e3c-a51089446715"
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": project_id,
        "mode": "shared",
    }), encoding="utf-8")
    records = {
        "repo_current": _record(scope=AgentScope.REPOSITORY, scope_id=str(root), root=root, repository_id=project_id, key="repo-current"),
        "repo_foreign": _record(scope=AgentScope.REPOSITORY, scope_id=str(other_root), root=other_root, repository_id="other-id", key="repo-foreign"),
        "task_current": _record(scope=AgentScope.TASK, scope_id="shared-task", root=root, repository_id=project_id, key="task-current"),
        "task_other": _record(scope=AgentScope.TASK, scope_id="different-task", root=root, repository_id=project_id, key="task-other"),
        "global": _record(scope=AgentScope.GLOBAL, key="global-owner-memory"),
    }
    # These rows model project memory left in the retired SQLite projection.
    _seed_memory_projections(memory, records.values())
    compiler = ContextCompiler(state, memory_store=memory)

    compiled = compiler.compile(ContextRequest(
        task_id="shared-task", root=str(root), coordination_id=project_id,
    ))
    memory_ids = {
        element.element_id
        for element in compiled.elements
        if element.source_kind == "memory_record"
    }
    assert memory_ids == {records["global"].record_id}


@pytest.mark.parametrize("marker", [".git", "HEAD"])
def test_memory_lookup_skips_only_provably_absent_git_metadata(tmp_path, monkeypatch, marker):
    from local_ai_hub import project_config

    root = tmp_path / "nested"
    root.mkdir()
    probes = []

    def probe(command, **kwargs):
        probes.append(kwargs["cwd"])
        return subprocess.CompletedProcess(command, 128, stdout="", stderr="")

    monkeypatch.setattr(project_config, "run_hidden", probe)
    with project_config.memory_project_lookup(str(root)):
        assert project_config._git_common_dir(root) is None
        assert probes == []
        # Another root and newly visible parent metadata both require Git.
        assert project_config._git_common_dir(tmp_path) is None
        (tmp_path / marker).touch()
        assert project_config._git_common_dir(root) is None
        assert probes == [str(tmp_path), str(root)]
    (tmp_path / marker).unlink()
    assert project_config._git_common_dir(root) is None
    assert probes[-2:] == [str(root), str(root)]


def test_task_create_bootstraps_identity_and_keeps_owner_global_memory(tmp_path: Path):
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
    globals_ = (
        _record(scope=AgentScope.GLOBAL, key="global-one"),
        _record(scope=AgentScope.GLOBAL, key="global-two"),
    )
    for record in globals_:
        memory.record(record, actor="user")
    stale_repo_memory = _record(
        scope=AgentScope.REPOSITORY, scope_id="repo-id", root=root,
        repository_id="repo-id", key="retired-repository-memory",
    )
    _seed_memory_projections(memory, [stale_repo_memory])

    task = tasks.create(
        task_contract("Use current repository and owner-global facts"),
        ScopeContext(repository_id="repo-id", branch="main", task_id="memory-task"),
        task_id="memory-task",
        repo_root=str(root),
    )

    manifest = json.loads((root / ".local-ai-hub/project.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "shared"
    assert task.checkpoint.state_data["_agent_task_scope"]["project_id"] == manifest["project_id"]
    memory_ids = {item["id"] for item in task.checkpoint.state_data["memory_context"]["items"]}
    assert memory_ids == {record.record_id for record in globals_}
    assert stale_repo_memory.record_id not in repr(task.checkpoint.state_data)
    assert _ids(memory.find_for_context()) == _ids(list(globals_))


def test_task_create_and_resume_keep_owner_global_memory_without_sqlite_project_memory(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    memory = MemoryStore(state)
    tasks.set_memory_adoption(
        memory_store=memory,
        context_compiler=ContextCompiler(state, task_store=tasks, memory_store=memory),
        incident_store=IncidentStore(state),
    )
    root = tmp_path / "repo"
    root.mkdir()
    project_id = "d5f0fe7e-5184-4e1f-8e3c-a51089446715"
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": project_id,
        "mode": "shared",
    }), encoding="utf-8")
    from local_ai_hub.project_config import resolve_project_context

    coordination_id = resolve_project_context(root, state.db_path.parent).coordination_id
    assert coordination_id
    globals_ = (
        _record(scope=AgentScope.GLOBAL, key="global-one"),
        _record(scope=AgentScope.GLOBAL, key="global-two"),
    )
    for record in globals_:
        memory.record(record, actor="user")
    stale_repo_memory = _record(
        scope=AgentScope.REPOSITORY, scope_id=str(root), root=root,
        repository_id=coordination_id, key="retired-repository-memory",
    )
    _seed_memory_projections(memory, [stale_repo_memory])

    task_id = "memory-task"
    task = tasks.create(
        task_contract("Use current repository and owner-global facts"),
        ScopeContext(repository_id=project_id, branch="main", task_id=task_id),
        task_id=task_id,
        repo_root=str(root),
    )
    expected = {record.record_id for record in globals_}
    created_ids = {item["id"] for item in task.checkpoint.state_data["memory_context"]["items"]}
    tasks.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="test", idempotency_key="scope-start")
    tasks.transition(task.task_id, TaskStatus.BLOCKED, reason="wait", actor="test", idempotency_key="scope-block")
    resumed = tasks.resume(task.task_id, actor="test", idempotency_key="scope-resume")
    resumed_ids = {item["id"] for item in resumed.checkpoint.state_data["memory_context"]["items"]}

    assert created_ids == expected
    assert resumed_ids == expected
    assert stale_repo_memory.record_id not in repr(task.checkpoint.state_data)
    assert stale_repo_memory.record_id not in repr(resumed.checkpoint.state_data)


def test_context_request_rejects_retired_tenant_argument():
    with pytest.raises(TypeError):
        ContextRequest(task_id="task", tenant="retired-label")


def test_task_create_fails_fast_on_concurrent_memory_lookup_and_keeps_seeded_records(tmp_path: Path):
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    memory = MemoryStore(state)
    tasks.set_memory_adoption(
        memory_store=memory,
        context_compiler=ContextCompiler(state, task_store=tasks, memory_store=memory),
        incident_store=IncidentStore(state),
    )
    root = tmp_path / "repo"
    root.mkdir()
    project_id = "d5f0fe7e-5184-4e1f-8e3c-a51089446715"
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    record = _record(scope=AgentScope.GLOBAL, key="shared-global")
    memory.record(record, actor="user")

    slot = tasks._memory_lookup_slots
    assert slot.acquire(blocking=False)
    try:
        task = tasks.create(
            task_contract("Use matching repository and global memory"),
            ScopeContext(repository_id=project_id, branch="main", task_id="contended-memory"),
            task_id="contended-memory", repo_root=str(root),
        )
    finally:
        slot.release()

    assert task.checkpoint.state_data["memory_context"]["warnings"] == [
        {"code": "memory_lookup_busy"}
    ]
    if task.status is TaskStatus.DRAFT:
        task = tasks.transition(
            task.task_id,
            TaskStatus.PLANNED,
            actor="test",
            reason="retry after memory lookup slot is available",
            idempotency_key="contended-memory-retry-planned",
        )
    elif task.status is TaskStatus.ACTIVE:
        task = tasks.transition(
            task.task_id,
            TaskStatus.BLOCKED,
            actor="test",
            reason="retry after memory lookup slot is available",
            idempotency_key="contended-memory-retry-blocked",
        )
    task = tasks.resume(
        task.task_id, actor="test", idempotency_key="contended-memory-resume"
    )
    ids = {item["id"] for item in task.checkpoint.state_data["memory_context"]["items"]}
    assert ids == {record.record_id}
