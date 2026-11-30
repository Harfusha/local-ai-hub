"""Memory reads and mutations preserve declared scopes without tenancy."""

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStore
from local_ai_hub import http_server


@pytest.fixture
def store(tmp_path):
    return MemoryStore(AgentStateStore(tmp_path / "agent-state.sqlite3"))


@pytest.mark.parametrize("kind", ["fact", "decision", "convention", "gotcha", "playbook"])
@pytest.mark.parametrize(
    "scope,identity",
    [
        (AgentScope.REPOSITORY, {"scope_id": "repo-id", "repository_id": "repo-id"}),
        (AgentScope.TASK, {"scope_id": "task-id", "task_id": "task-id", "repository_id": "repo-id"}),
        (AgentScope.BRANCH, {"scope_id": "main", "branch": "main", "repository_id": "repo-id"}),
    ],
)
def test_missing_canonical_project_memory_never_falls_back_to_sqlite(store, tmp_path, kind, scope, identity):
    root = tmp_path / "repository"
    root.mkdir()
    record = MemoryRecord.create(
        kind=MemoryKind(kind),
        scope=scope,
        scope_id=identity["scope_id"],
        key="runtime legacy row",
        value="must not be returned after canonical cutover",
        provenance={"root": str(root), "repository_id": "repo-id"},
    )
    store._save_record(record)

    lookup = {
        "scope": scope,
        "scope_id": identity["scope_id"],
        "root": str(root),
        "repository_id": identity["repository_id"],
        **{key: value for key, value in identity.items() if key not in {"scope_id", "repository_id"}},
    }
    assert store.get(record.record_id, **lookup) is None
    assert all(candidate.record_id != record.record_id for candidate in store.find(
        **lookup, limit=50, semantic=False,
    ))


@pytest.mark.parametrize("name,args,kwargs", [
    ("get", ("record-one",), {}),
    ("find", (), {}),
    ("delete", ("record-one",), {"scope": AgentScope.GLOBAL}),
    ("promote", ("record-one", AgentScope.GLOBAL), {"approver": "user"}),
    ("quarantine", ("record-one", "review"), {"actor": "agent"}),
    ("find_for_context", (), {}),
    ("diagnostic_summary", (), {}),
    ("task_retrieval_scope", ("goal",), {"root": "", "task_id": "task-one"}),
])
@pytest.mark.parametrize("value", [None, "", False, "former-owner"])
def test_memory_api_rejects_retired_argument_before_state_access(name, args, kwargs, value):
    instance = MemoryStore.__new__(MemoryStore)
    with pytest.raises(TypeError, match="tenant"):
        getattr(instance, name)(*args, **kwargs, tenant=value)


<<<<<<< HEAD
def test_repository_candidate_requires_exact_coordination_id(store, tmp_path):
    root = str(tmp_path)
    record = store.record(MemoryRecord.create(
        MemoryKind.HYPOTHESIS, AgentScope.REPOSITORY, "repo-hypothesis", "keep",
=======
def test_repository_finding_requires_exact_coordination_id(store, tmp_path):
    root = str(tmp_path)
    record = store.record(MemoryRecord.create(
        MemoryKind.FINDING, AgentScope.REPOSITORY, "repo-fact", "keep",
>>>>>>> codex/pr9-v4-final-publish-20261130
        scope_id="repository-one", source="user",
        provenance={"root": root, "repository_id": "repository-one"},
    ), actor="user")
    assert store.get(record.record_id, scope=AgentScope.REPOSITORY, root=root, repository_id="other") is None
    assert store.get(record.record_id, scope=AgentScope.REPOSITORY, root=root) is None
    assert store.get(record.record_id, scope=AgentScope.REPOSITORY, root=root, repository_id="repository-one") is not None
    assert not store.delete(record.record_id, scope=AgentScope.REPOSITORY, root=root, repository_id="other")
    assert store.delete(record.record_id, scope=AgentScope.REPOSITORY, root=root, repository_id="repository-one")


def test_same_task_id_does_not_cross_repository_roots(store, tmp_path):
    paths = [tmp_path / "repo-one", tmp_path / "repo-two"]
    for path in paths:
        path.mkdir()
    roots = [str(path) for path in paths]
    records = [store.record(MemoryRecord.create(
<<<<<<< HEAD
        MemoryKind.HYPOTHESIS, AgentScope.TASK, "task-hypothesis", root,
        scope_id="task-one", source="model", provenance={"root": root, "task_id": "task-one"},
=======
        MemoryKind.FINDING, AgentScope.TASK, "task-fact", root,
        scope_id="task-one", source="user", provenance={"root": root, "task_id": "task-one"},
>>>>>>> codex/pr9-v4-final-publish-20261130
    ), actor="user") for root in roots]
    assert store.find(scope=AgentScope.TASK, task_id="task-one", semantic=False) == []
    assert not store.delete(records[0].record_id, scope=AgentScope.TASK, task_id="task-one")
    assert not store.delete(records[0].record_id, scope=AgentScope.TASK, root=roots[1], task_id="task-one")
    found = store.find(scope=AgentScope.TASK, root=roots[0], task_id="task-one", semantic=False)
    assert [record.record_id for record in found] == [records[0].record_id]


def test_owner_global_memory_has_no_transport_partition(store):
    record = store.record(MemoryRecord.create(
        MemoryKind.FACT, AgentScope.GLOBAL, "global-fact", "keep", source="user",
    ), actor="user")
    assert store.get(record.record_id) is not None
    assert store.find(scope=AgentScope.GLOBAL, semantic=False)
    assert store.delete(record.record_id, scope=AgentScope.GLOBAL)


def test_http_scope_resolver_does_not_invent_a_session():
    assert http_server._resolve_memory_scope(None) == (None, None, False)
    assert http_server._resolve_memory_scope(AgentScope.GLOBAL) == (AgentScope.GLOBAL, None, False)
    assert http_server._resolve_memory_scope(AgentScope.SESSION)[2] is True
    assert http_server._resolve_memory_scope(AgentScope.SESSION, session_id="chat-one") == (AgentScope.SESSION, "chat-one", False)
    with pytest.raises(TypeError, match="tenant"):
        http_server._resolve_memory_scope(None, tenant=None)


def test_repository_scope_keeps_task_attribution_without_becoming_task_scope():
    scope, _, ambiguous = http_server._resolve_memory_scope(
        AgentScope.REPOSITORY, repository_id="repository-one", task_id="task-one", session_id="chat-one",
    )
    assert scope is AgentScope.REPOSITORY
    assert ambiguous is False


def test_repository_provenance_requires_server_coordination_identity(tmp_path):
    from types import SimpleNamespace

    with pytest.raises(ValueError, match="coordination identity"):
        http_server._bind_repository_memory_provenance({}, root=str(tmp_path), project_context=None)
    result = http_server._bind_repository_memory_provenance(
        {"repository_id": "untrusted"}, root=str(tmp_path),
        project_context=SimpleNamespace(root=tmp_path, coordination_id="repository-one"),
    )
    assert result == {"root": str(tmp_path.resolve()), "repository_id": "repository-one"}
