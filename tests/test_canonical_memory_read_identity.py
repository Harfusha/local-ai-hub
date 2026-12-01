"""Canonical knowledge remains readable without trusting local projections."""
from dataclasses import replace

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
from local_ai_hub.agent_tasks import TaskStore
from tests.agent_fixture_support import bootstrap_project, task_contract
from task_memory_support import publish_project_memory


@pytest.mark.parametrize("enabled", [False, True])
def test_project_memory_read_separates_project_identity_from_scoped_record_identity(tmp_path, enabled):
    root = tmp_path / "repo"
    record = MemoryRecord.create(kind=MemoryKind.FACT, scope=AgentScope.REPOSITORY,
                                 key="canonical fact", value="Git is authoritative", source="user")
    project_id = publish_project_memory(root, record)
    state = AgentStateStore(tmp_path / "runtime" / "agent_state.sqlite", enabled=enabled)
    store = MemoryStore(state)
    selectors = {"root": str(root), "scope": "repository", "scope_id": project_id,
                 "repository_id": project_id}

    assert store.get(record.record_id, **selectors).value == record.value
    assert store.get(record.record_id, root=str(root), repository_id=project_id).value == record.value
    assert store.get(record.record_id, root=str(root)).value == record.value
    assert [item.record_id for item in store.find(**selectors)] == [record.record_id]
    for field in ("repository_id", "scope_id"):
        foreign = {**selectors, field: "foreign-project"}
        assert store.get(record.record_id, **foreign) is None
        assert store.find(**foreign) == []
    for field in ("session_id", "clone_id", "worktree_id"):
        foreign = {**selectors, field: "unverified-owner"}
        assert store.get(record.record_id, **foreign) is None
        assert store.find(**foreign) == []
    other = tmp_path / "other"
    bootstrap_project(other)
    assert store.find(**{**selectors, "root": str(other)}) == []


def test_canonical_result_wins_over_duplicate_local_id(tmp_path):
    root = tmp_path / "repo"
    record = MemoryRecord.create(kind=MemoryKind.FACT, scope=AgentScope.REPOSITORY,
                                 key="authority", value="canonical", source="user")
    project_id = publish_project_memory(root, record)
    store = MemoryStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    store._save_record(replace(record, kind=MemoryKind.FINDING, value="stale projection",
                               scope_id=project_id,
                               provenance={"root": str(root), "repository_id": project_id}))

    result = store.find(root=str(root), scope=AgentScope.REPOSITORY,
                        scope_id=project_id, repository_id=project_id)

    assert len(result) == 1
    assert result[0].value == "canonical"


def test_task_memory_query_preserves_exact_task_scope_without_sqlite(tmp_path):
    root = tmp_path / "repo"
    project_id = bootstrap_project(root)
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    tasks = TaskStore(state)
    tasks.create(task_contract("read approved task facts"), ScopeContext(repository_id=project_id),
                 task_id="task-a", repo_root=str(root))
    writer = MemoryStore(state)
    saved = writer.record(MemoryRecord.create(
        kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id="task-a", key="approved fact",
        value="only task a", source="user", provenance={"root": str(root), "task_id": "task-a"},
    ))
    reader = MemoryStore(AgentStateStore(tmp_path / "disabled.sqlite", enabled=False))
    selectors = {"root": str(root), "scope": AgentScope.TASK, "scope_id": "task-a", "task_id": "task-a"}

    assert [record.record_id for record in reader.find(**selectors)] == [saved.record_id]
    assert reader.find(**{**selectors, "task_id": "task-b"}) == []
    assert reader.find(**{**selectors, "scope_id": "task-b"}) == []
    assert reader.find(**{**selectors, "root": None}) == []


@pytest.fixture
def local_task_memory(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    store = MemoryStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    record = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.TASK, scope_id="task-source",
        key="observed finding", value={"retained": False},
        provenance={"root": str(root), "task_id": "task-source"},
    ))
    selectors = {"scope": AgentScope.TASK, "task_id": "task-source", "root": str(root)}
    return store, record, selectors


def test_promotion_rebinds_stored_memory_to_explicit_destination(local_task_memory):
    store, record, source = local_task_memory
    promoted = store.promote(record.record_id, AgentScope.SESSION, approver="agent",
                             target_scope_id="session-target", **source)
    target = {"scope": AgentScope.SESSION, "session_id": "session-target", "root": source["root"]}

    assert promoted.scope_id == "session-target"
    assert promoted.value == {"retained": False}
    assert promoted.status is MemoryStatus.CONFIRMED
    assert "task_id" not in promoted.provenance
    assert promoted.provenance["session_id"] == "session-target"
    assert promoted.provenance["promoted_from"]["task_id"] == "task-source"
    assert store.get(record.record_id, **target) == promoted
    assert [item.record_id for item in store.find(**target)] == [record.record_id]
    assert store.get(record.record_id, **source) is None
    assert store.get(record.record_id, **{**target, "session_id": "session-foreign"}) is None


@pytest.mark.parametrize("target_id", [None, "", " padded", "nul\x00id", 12])
def test_invalid_promotion_destination_does_not_mutate_record(local_task_memory, target_id):
    store, record, source = local_task_memory
    with pytest.raises(ValueError, match="target_scope_id"):
        store.promote(record.record_id, AgentScope.SESSION, approver="agent",
                      target_scope_id=target_id, **source)
    assert store.get(record.record_id, **source) == record


def test_same_scope_confirmation_cannot_reassign_memory(local_task_memory):
    store, record, source = local_task_memory
    with pytest.raises(ValueError, match="cannot change scope identity"):
        store.promote(record.record_id, AgentScope.TASK, approver="agent",
                      target_scope_id="foreign-task", **source)
    assert store.get(record.record_id, **source) == record
    promoted = store.promote(record.record_id, AgentScope.TASK, approver="agent", **source)
    assert promoted.scope_id == "task-source"
    assert store.get(record.record_id, **source).status is MemoryStatus.CONFIRMED


def test_approved_global_promotion_clears_source_scope_identity(local_task_memory):
    store, record, source = local_task_memory
    with pytest.raises(ValueError, match="global promotion"):
        store.promote(record.record_id, AgentScope.GLOBAL, approver="user",
                      target_scope_id="misleading-id", **source)
    promoted = store.promote(record.record_id, "global", approver="user", **source)
    assert promoted.scope_id == ""
    assert not {"root", "repository_id", "task_id", "session_id"}.intersection(promoted.provenance)
    assert store.get(record.record_id, scope=AgentScope.GLOBAL) == promoted
    assert store.get(record.record_id, **source) is None


def test_global_source_binds_a_named_destination_without_fabricating_source_ownership(tmp_path):
    root = tmp_path / "destination"
    project_id = bootstrap_project(root)
    store = MemoryStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    record = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.GLOBAL, key="shared finding", value="exact value",
    ))
    promoted = store.promote(
        record.record_id, AgentScope.SESSION, approver="agent", scope=AgentScope.GLOBAL,
        root=str(root), repository_id=project_id, target_scope_id="destination-session",
    )
    assert promoted.provenance["root"] == str(root)
    assert promoted.provenance["repository_id"] == project_id
    assert store.get(record.record_id, root=str(root), scope=AgentScope.SESSION,
                     session_id="destination-session") == promoted
    assert store.get(record.record_id, scope=AgentScope.GLOBAL) is None


def test_task_destination_requires_a_real_task_in_the_bound_project(tmp_path):
    root = tmp_path / "destination"
    project_id = bootstrap_project(root)
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    store = MemoryStore(state)
    record = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.GLOBAL, key="shared finding", value="exact value",
    ))
    identity = {"root": str(root), "repository_id": project_id, "scope": AgentScope.GLOBAL}
    with pytest.raises(ValueError, match="destination task is unavailable"):
        store.promote(record.record_id, AgentScope.TASK, approver="agent",
                      target_scope_id="absent-task", **identity)
    assert store.get(record.record_id, scope=AgentScope.GLOBAL) == record
    tasks = TaskStore(state)
    tasks.create(task_contract("accept an explicit finding"), ScopeContext(repository_id=project_id),
                 task_id="destination-task", repo_root=str(root))
    promoted = store.promote(record.record_id, AgentScope.TASK, approver="agent",
                             target_scope_id="destination-task", **identity)
    assert store.get(record.record_id, root=str(root), scope=AgentScope.TASK,
                     task_id="destination-task") == promoted


def test_global_lookup_fallback_does_not_bypass_existing_repository_ownership(tmp_path):
    root = tmp_path / "owner"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    store = MemoryStore(AgentStateStore(tmp_path / "agent_state.sqlite"))
    record = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.GLOBAL, key="owned global", value="private",
        provenance={"root": str(root), "repository_id": "owner"},
    ))
    with pytest.raises(KeyError, match="not found"):
        store.promote(record.record_id, AgentScope.SESSION, approver="agent",
                      scope=AgentScope.GLOBAL, root=str(other), repository_id="other",
                      target_scope_id="foreign-session")
    assert store.get(record.record_id, scope=AgentScope.GLOBAL,
                     root=str(root), repository_id="owner") == record


def test_repeated_destination_in_promotion_cycle_records_every_new_transition(local_task_memory):
    store, record, source = local_task_memory
    transitions = [
        (AgentScope.SESSION, "session-a", "session_id"),
        (AgentScope.BRANCH, "review", "branch"),
        (AgentScope.SESSION, "session-a", "session_id"),
        (AgentScope.BRANCH, "review", "branch"),
    ]
    for target_scope, target_id, identity_name in transitions:
        store.promote(record.record_id, target_scope, approver="agent",
                      target_scope_id=target_id, **source)
        source = {"root": source["root"], "scope": target_scope, identity_name: target_id}
    events = [event for scope in (AgentScope.SESSION, AgentScope.BRANCH)
              for event in store.state_store.events(f"memory:{scope.value}:{record.key}")
              if event.kind == "memory.promoted"]
    assert len(events) == len(transitions)
    assert len({event.event_id for event in events}) == len(transitions)
    assert len({event.idempotency_key for event in events}) == len(transitions)
    assert store.get(record.record_id, **source).scope_id == "review"
