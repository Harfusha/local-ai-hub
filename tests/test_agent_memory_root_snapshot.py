"""Local finding projection, isolation, privacy, and lifecycle contracts.

Durable project facts and rules use canonical Git knowledge; these fixtures
exercise the local observation store.
"""

from __future__ import annotations

from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import pytest

from local_ai_hub.agent_events import AgentEvent, AgentStateStore
from local_ai_hub.agent_identity import AgentScope
from local_ai_hub.agent_memory import (
    ApprovalRequiredError,
    MemoryKind,
    MemoryRecord,
    MemoryStatus,
    MemoryStore,
)
from local_ai_hub.sqlite_support import connect_sqlite


def memory_event_stream_id(scope: AgentScope, scope_id: str | None, key: str) -> str:
    return "memory:" + "".join(
        f"{len(part)}:{part}" for part in (scope.value, scope_id or "", key)
    )


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite")
    return MemoryStore(state_store)


def _repository_identity(record: MemoryRecord) -> dict[str, object]:
    return {
        "scope": AgentScope.REPOSITORY,
        "scope_id": record.scope_id or "",
        "root": record.provenance["root"],
        "repository_id": record.provenance.get("repository_id"),
    }


def model_conclusion(scope: AgentScope = AgentScope.TASK) -> MemoryRecord:
    return MemoryRecord.create(
        kind=MemoryKind.HYPOTHESIS,
        scope=scope,
        key="parser_behavior",
        value={"issue": "unexpected token"},
        confidence=0.75,
        source="model",
    )


def confirmed_repository_record(store: MemoryStore) -> MemoryRecord:
    rec = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="style",
        value="black",
        confidence=0.95,
        source="user",
        status=MemoryStatus.CONFIRMED,
        provenance={"root": "C:/repository", "repository_id": "repository-id"},
    )
    return store.record(rec, actor="user", idempotency_key="rec-repo-1")


def test_find_filters_repository_rows_by_root_and_keeps_owner_global_rows(store: MemoryStore, tmp_path: Path):
    repo_a = str(tmp_path / "repo-a")
    repo_b = str(tmp_path / "repo-b")
    records = (
        MemoryRecord.create(kind=MemoryKind.FINDING, scope=AgentScope.GLOBAL, key="global-a", value="a"),
        MemoryRecord.create(kind=MemoryKind.FINDING, scope=AgentScope.GLOBAL, key="global-b", value="b"),
        MemoryRecord.create(kind=MemoryKind.FINDING, scope=AgentScope.GLOBAL, key="global-shared", value="shared"),
        MemoryRecord.create(kind=MemoryKind.FINDING, scope=AgentScope.REPOSITORY, key="repo-a", value="a", provenance={"root": repo_a, "repository_id": "repo-a"}),
        MemoryRecord.create(kind=MemoryKind.FINDING, scope=AgentScope.REPOSITORY, key="repo-b", value="b", provenance={"root": repo_a, "repository_id": "repo-a"}),
        MemoryRecord.create(kind=MemoryKind.FINDING, scope=AgentScope.REPOSITORY, key="repo-shared", value="shared", provenance={"root": repo_a}),
        MemoryRecord.create(kind=MemoryKind.FINDING, scope=AgentScope.REPOSITORY, key="repo-other-root", value="other", provenance={"root": repo_b, "repository_id": "repo-b"}),
        MemoryRecord.create(kind=MemoryKind.FINDING, scope=AgentScope.REPOSITORY, key="repo-rootless", value="legacy"),
    )
    for record in records:
        store.record(record, actor="user")

    global_rows = store.find(scope=AgentScope.GLOBAL, semantic=False)
    assert {record.key for record in global_rows} == {"global-a", "global-b", "global-shared"}

    repo_rows = store.find(scope=AgentScope.REPOSITORY, root=repo_a, repository_id="repo-a", semantic=False)
    assert {record.key for record in repo_rows} == {"repo-a", "repo-b"}
    repo_without_root = store.find(scope=AgentScope.REPOSITORY, semantic=False)
    assert {record.key for record in repo_without_root} == set()


def test_find_skips_corrupt_rows_without_aborting_scoped_read(store: MemoryStore, tmp_path: Path):
    repo = str(tmp_path / "repo")
    records = {
        "good": MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            key="good",
            value="safe",
            provenance={"root": repo, "repository_id": "repo-id"},
        ),
        "bad_value": MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            key="bad-value",
            value="replace with invalid JSON",
            provenance={"root": repo, "repository_id": "repo-id"},
        ),
        "bad_evidence": MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            key="bad-evidence",
            value="safe value",
            evidence_ids=("evidence-1",),
            provenance={"root": repo, "repository_id": "repo-id"},
        ),
    }
    for record in records.values():
        store.record(record, actor="user")
    with closing(connect_sqlite(store.state_store.db_path, isolation_level=None)) as con:
        con.execute("UPDATE agent_memory_records SET value = ? WHERE record_id = ?", ("not-json", records["bad_value"].record_id))
        con.execute("UPDATE agent_memory_records SET evidence_ids = ? WHERE record_id = ?", ("not-json", records["bad_evidence"].record_id))

    found = store.find(scope=AgentScope.REPOSITORY, root=repo, repository_id="repo-id", semantic=False)
    assert [record.record_id for record in found] == [records["good"].record_id]

def test_memory_write_redacts_private_fields_and_blocks_sensitive_records(store: MemoryStore, tmp_path: Path):
    repo = str(tmp_path / "repo")
    prompt = "private prompt payload unique-prompt-7c3a"
    source_text = "private source payload unique-source-9d2b"
    credential_value = "tok" + "en=unique-secret-4e1f"
    record = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="safe-key",
        value={
            "safe": "keep this",
            "prompt": prompt,
            "source": source_text,
            "api_key": "unique-api-secret-2f91",
            "nested": {"text": source_text, "stable": credential_value},
        },
        source="user",
        provenance={"root": repo, "repository_id": "repo-id", "prompt": prompt, "source": source_text},
    )
    stored = store.record(record, actor="user", idempotency_key="privacy-record")
    assert stored.value == {"safe": "keep this", "nested": {"stable": "token=[redacted]"}}
    assert stored.provenance == {"root": repo, "repository_id": "repo-id"}

    sensitive = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="sensitive-key",
        value="unique-sensitive-payload-f01a",
        sensitivity="secret",
        provenance={"root": repo},
    )
    with pytest.raises(ValueError, match="sensitive memory"):
        store.record(sensitive, actor="user", idempotency_key="sensitive-record")

    clean = store.get(stored.record_id, scope=AgentScope.REPOSITORY, root=repo, repository_id="repo-id")
    assert clean is not None
    assert clean.value == stored.value
    assert store.find(scope=AgentScope.REPOSITORY, root=repo, repository_id="repo-id", semantic=False) == [clean]
    assert store.find_for_context(root=repo, coordination_id="repo-id") == [clean]

    with closing(connect_sqlite(store.state_store.db_path, isolation_level=None)) as con:
        con.execute("UPDATE agent_memory_records SET sensitivity = ? WHERE record_id = ?", ("secret", stored.record_id))
        row = con.execute(
            "SELECT value, provenance FROM agent_memory_records WHERE record_id = ?",
            (stored.record_id,),
        ).fetchone()
        event = con.execute("SELECT payload FROM agent_events WHERE idempotency_key = ?", ("privacy-record",)).fetchone()
        fts = con.execute("SELECT key, value FROM agent_memory_fts WHERE record_id = ?", (stored.record_id,)).fetchone()
        sensitive_rows = con.execute(
            "SELECT record_id, key, value, sensitivity, provenance FROM agent_memory_records "
            "WHERE record_id = ? OR key = ? OR value LIKE ?",
            (sensitive.record_id, sensitive.key, "%unique-sensitive-payload-f01a%"),
        ).fetchall()
        sensitive_fts = con.execute(
            "SELECT record_id, key, value FROM agent_memory_fts WHERE key = ? OR value LIKE ?",
            (sensitive.key, "%unique-sensitive-payload-f01a%"),
        ).fetchall()
        sensitive_event_rows = con.execute(
            "SELECT payload FROM agent_events WHERE idempotency_key = ?",
            ("sensitive-record",),
        ).fetchall()
        sensitive_events = con.execute("SELECT COUNT(*) FROM agent_events WHERE idempotency_key = ?", ("sensitive-record",)).fetchone()[0]
    durable_text = json.dumps([row, event, fts, sensitive_rows, sensitive_fts, sensitive_event_rows], sort_keys=True)
    assert prompt not in durable_text
    assert source_text not in durable_text
    assert "unique-api-secret-2f91" not in durable_text
    assert "unique-secret-4e1f" not in durable_text
    assert "unique-sensitive-payload-f01a" not in durable_text
    assert sensitive_rows == []
    assert sensitive_fts == []
    assert sensitive_event_rows == []
    assert sensitive_events == 0
    assert store.get(stored.record_id, scope=AgentScope.REPOSITORY, root=repo) is None
    assert store.find(scope=AgentScope.REPOSITORY, root=repo, semantic=False) == []
    assert store.find_for_context(root=repo) == []

def test_memory_correction_lineage_and_delete_survive_reopen(store: MemoryStore, tmp_path: Path):
    repo = str(tmp_path / "repo")
    previous = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            key="old-value",
            value="old",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": repo, "repository_id": "repo-id", "repository_revision": "rev-old"},
        ),
        actor="user",
        idempotency_key="previous-record",
    )
    corrected = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            key="corrected-value",
            value="new",
            status=MemoryStatus.CONFIRMED,
            source="user",
            provenance={"root": repo, "repository_id": "repo-id", "repository_revision": "rev-new"},
            expires_at=4102444800.0,
        ),
        actor="user",
        idempotency_key="corrected-record",
    )
    store._save_record(previous.with_superseded_by(corrected.record_id))
    store.record_relation(previous.record_id, "superseded_by", corrected.record_id, root=repo, repository_id="repo-id")

    reopened = MemoryStore(AgentStateStore(store.state_store.db_path))
    restored_previous = reopened.get(previous.record_id, include_expired=True, **_repository_identity(previous))
    restored_corrected = reopened.get(
        corrected.record_id,
        scope=AgentScope.REPOSITORY,
        scope_id="",
        root=repo,
        repository_id="repo-id",
    )
    assert restored_previous is not None
    assert restored_previous.status is MemoryStatus.SUPERSEDED
    assert restored_previous.supersedes_record_id == corrected.record_id
    assert restored_corrected is not None
    serialized = restored_corrected.to_dict()
    assert serialized["scope"] == AgentScope.REPOSITORY.value
    assert serialized["source"] == "user"
    assert serialized["expires_at"] == 4102444800.0
    assert serialized["provenance"]["repository_revision"] == "rev-new"
    assert reopened.find_for_context(root=repo, coordination_id="repo-id") == [restored_corrected]
    assert reopened.find_relations(entity=previous.record_id, relation="superseded_by", root=repo, repository_id="repo-id")

    assert reopened.delete(
        corrected.record_id,
        scope=AgentScope.REPOSITORY,
        root=repo,
        repository_id="repo-id",
    )
    assert reopened.get(corrected.record_id, include_expired=True) is None
    assert reopened.find_relations(entity=previous.record_id, relation="superseded_by", root=repo, repository_id="repo-id") == []
    with closing(connect_sqlite(reopened.state_store.db_path)) as con:
        event_count = con.execute(
            "SELECT COUNT(*) FROM agent_events WHERE idempotency_key = ?",
            ("corrected-record",),
        ).fetchone()[0]
    assert event_count == 1

def test_model_conclusion_is_candidate_not_repository_memory(store: MemoryStore):
    record = store.record(model_conclusion(scope=AgentScope.TASK), actor="agent", idempotency_key="m1")
    assert record.status is MemoryStatus.CANDIDATE


def test_scoped_lookup_requires_actual_task_and_session_ids(store: MemoryStore):
    legacy_task = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.TASK,
        key="legacy-task",
        value="must not leak",
    )
    scoped_task = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.TASK,
        scope_id="task-1",
        key="scoped-task",
        value="task value",
        provenance={"root": "C:/repo"},
    )
    legacy_session = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.SESSION,
        key="legacy-session",
        value="must not leak",
    )
    scoped_session = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.SESSION,
        scope_id="session-1",
        key="scoped-session",
        value="session value",
        provenance={},
    )
    for record in (legacy_task, scoped_task, legacy_session, scoped_session):
        store.record(record, actor="user")

    assert store.find(scope=AgentScope.TASK) == []
    assert store.find(scope=AgentScope.SESSION) == []
    assert [record.value for record in store.find(task_id="task-1", root="C:/repo")] == ["task value"]
    assert [record.value for record in store.find(session_id="session-1")] == ["session value"]
    assert store.find(scope=AgentScope.TASK, root="C:/repo") == []
    assert store.find(scope=AgentScope.SESSION) == []
    assert store.get(legacy_task.record_id, task_id="task-1") is None
    assert store.get(scoped_task.record_id, task_id="task-1") is None
    assert store.get(scoped_task.record_id, task_id="task-1", root="C:/repo").value == "task value"


def test_owner_global_memory_delete_uses_global_scope(store: MemoryStore):
    global_record = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.GLOBAL,
        key="global-delete-owner-scope",
        value="global value",
    ), actor="user")

    assert store.get(global_record.record_id, scope=AgentScope.GLOBAL) == global_record
    assert store.delete(global_record.record_id, scope=AgentScope.GLOBAL) is True
    assert store.get(global_record.record_id, scope=AgentScope.GLOBAL) is None


def test_repository_memory_requires_coordination_identity_not_physical_root_fallback(store: MemoryStore):
    record = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="legacy-repository-identity",
        value="same repository root",
        provenance={"root": "C:/repo-a"},
    ), actor="user")

    assert store.delete(
        record.record_id,
        scope=AgentScope.REPOSITORY,
        root="C:/repo-a",
        repository_id="coordination-repo-a",
    ) is False
    assert store.get(
        record.record_id,
        scope=AgentScope.REPOSITORY,
        root="C:/repo-a",
        repository_id="coordination-repo-a",
    ) is None
    assert store.get(record.record_id, scope=AgentScope.REPOSITORY) is None
    summary = store.diagnostic_summary(root="C:/repo-a", coordination_id="coordination-repo-a")
    assert "legacy_unscoped" not in summary
    assert all(data["count"] == 0 for data in summary.values())
    with closing(connect_sqlite(store.state_store.db_path)) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM agent_memory_records WHERE record_id = ?",
            (record.record_id,),
        ).fetchone()[0] == 1

    conflicting = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="conflicting-repository-identity",
        value="different repository identity",
        provenance={
            "root": "C:/repo-a",
            "repository_id": "different-repository",
        },
    ), actor="user")
    assert store.delete(
        conflicting.record_id,
        scope=AgentScope.REPOSITORY,
        root="C:/repo-a",
        repository_id="coordination-repo-a",
    ) is False


def test_scoped_memory_delete_uses_exact_session_id(store: MemoryStore):
    session_record = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.SESSION,
        scope_id="session-codex",
        key="session-delete-scope",
        value="scoped value",
    ), actor="user")

    assert store.get(session_record.record_id, scope=AgentScope.SESSION) is None
    assert store.get(session_record.record_id, scope=AgentScope.SESSION, session_id="session-codex") == session_record
    assert store.delete(
        session_record.record_id,
        scope=AgentScope.SESSION,
        session_id="session-codex",
    ) is True


def test_unscoped_memory_find_excludes_repository_rows(store: MemoryStore):
    record = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="unscoped-repository",
        value="repository value",
        provenance={"root": "C:/repo", "repository_id": "repo-id"},
    ))

    assert store.find(key=record.key, semantic=False) == []
    assert store.find(record_id=record.record_id, semantic=False) == []
    assert store.get(record.record_id) is None


def test_memory_find_enforces_root_repository_task_and_session_identity(store: MemoryStore):
    repo_a = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="shared-repo",
        value="repo-a",
        provenance={"root": "C:/repo-a", "repository_id": "repo-a"},
    ))
    repo_b = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="shared-repo",
        value="repo-b",
        provenance={"root": "C:/repo-b", "repository_id": "repo-b"},
    ))
    repo_missing_id = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="shared-repo",
        value="repo-missing-id",
        provenance={"root": "C:/repo-a"},
    ))
    session_one = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.SESSION,
        scope_id="session-one",
        key="shared-session",
        value="session-one",
    ))
    session_two = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.SESSION,
        scope_id="session-two",
        key="shared-session",
        value="session-two",
    ))
    rich_task = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.TASK,
        scope_id="task-rich",
        key="rich-task",
        value="rich",
        provenance={
            "root": "C:/repo-rich",
            "repository_id": "repo-rich",
            "clone_id": "clone-rich",
            "worktree_id": "worktree-rich",
            "branch": "branch-rich",
        },
    ))

    assert [record.record_id for record in store.find(scope=AgentScope.REPOSITORY, root="C:/repo-a", repository_id="repo-a", key="shared-repo")] == [repo_a.record_id]
    assert [record.record_id for record in store.find(scope=AgentScope.REPOSITORY, root="C:/repo-a", key="shared-repo")] == []
    assert [record.record_id for record in store.find(scope=AgentScope.REPOSITORY, root="C:/repo-b", repository_id="repo-b", key="shared-repo")] == [repo_b.record_id]
    assert [record.record_id for record in store.find(scope=AgentScope.REPOSITORY, repository_id="repo-a", key="shared-repo")] == [repo_a.record_id]
    assert store.find(scope=AgentScope.SESSION, key="shared-session") == []
    assert [record.record_id for record in store.find(scope=AgentScope.SESSION, session_id="session-one", key="shared-session")] == [session_one.record_id]
    assert [record.record_id for record in store.find(scope=AgentScope.SESSION, session_id="session-two", key="shared-session")] == [session_two.record_id]
    assert [record.record_id for record in store.find(
        scope=AgentScope.TASK,
        task_id="task-rich",
        clone_id="clone-rich",
        worktree_id="worktree-rich",
        branch="branch-rich",
        root="C:/repo-rich",
        repository_id="repo-rich",
        key="rich-task",
    )] == [rich_task.record_id]
    assert store.find(
        scope=AgentScope.TASK,
        task_id="task-rich",
        clone_id="wrong-clone",
        worktree_id="worktree-rich",
        branch="branch-rich",
        root="C:/repo-rich",
        repository_id="repo-rich",
        key="rich-task",
    ) == []


def test_memory_identity_indexes_exist_for_bounded_filtered_queries(store: MemoryStore):
    con = connect_sqlite(store.state_store.db_path)
    try:
        names = {str(row[1]) for row in con.execute("PRAGMA index_list(agent_memory_records)").fetchall()}
    finally:
        con.close()
    assert {
        "idx_agent_memory_scope_identity",
        "idx_agent_memory_provenance_root",
        "idx_agent_memory_provenance_repository",
        "idx_agent_memory_provenance_clone_id",
        "idx_agent_memory_provenance_worktree_id",
        "idx_agent_memory_provenance_branch",
    } <= names


def test_memory_query_limit_is_hard_capped(store: MemoryStore):
    for index in range(101):
        store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=AgentScope.GLOBAL,
                key=f"bounded-{index}",
                value=index,
            ),
            idempotency_key=f"bounded-{index}",
        )

    store.max_query_limit = 10_000
    assert len(store.find(scope=AgentScope.GLOBAL, limit=100_000)) == 100
    with pytest.raises(ValueError, match="memory limit"):
        store.find(scope=AgentScope.GLOBAL, limit="invalid")


def test_global_promotion_requires_user_approval(store: MemoryStore):
    record = confirmed_repository_record(store)
    with pytest.raises(ApprovalRequiredError):
        store.promote(record.record_id, AgentScope.GLOBAL, approver="agent")


def test_global_promotion_succeeds_with_user_approval(store: MemoryStore):
    record = confirmed_repository_record(store)
    promoted = store.promote(record.record_id, AgentScope.GLOBAL, approver="user", **_repository_identity(record))
    assert promoted.scope is AgentScope.GLOBAL
    assert promoted.status is MemoryStatus.CONFIRMED


def test_conflicting_high_confidence_records_are_quarantined(store: MemoryStore):
    r1 = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="database_port",
        value=5432,
        confidence=0.95,
        source="config",
        status=MemoryStatus.CONFIRMED,
    )
    store.record(r1, actor="user", idempotency_key="r1")

    r2 = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="database_port",
        value=3306,
        confidence=0.90,
        source="log",
        status=MemoryStatus.CONFIRMED,
    )
    saved_r2 = store.record(r2, actor="user", idempotency_key="r2")
    assert saved_r2.status is MemoryStatus.QUARANTINED
    assert "conflict" in (saved_r2.quarantine_reason or "").lower()


@pytest.mark.parametrize("scope", [AgentScope.TASK, AgentScope.SESSION])
def test_conflicts_are_isolated_by_scope_id(store: MemoryStore, scope: AgentScope):
    first = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=scope,
            scope_id="scope-one",
            key="isolated-key",
            value="one",
            confidence=0.95,
            status=MemoryStatus.CONFIRMED,
        ),
        actor="user",
        idempotency_key=f"{scope.value}-one",
    )
    second = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=scope,
            scope_id="scope-two",
            key="isolated-key",
            value="two",
            confidence=0.95,
            status=MemoryStatus.CONFIRMED,
        ),
        actor="user",
        idempotency_key=f"{scope.value}-two",
    )

    assert first.status is MemoryStatus.CONFIRMED
    assert second.status is MemoryStatus.CONFIRMED


def test_repository_conflicts_are_isolated_by_root(store: MemoryStore, tmp_path: Path):
    root_one = tmp_path / "repo-one"
    root_two = tmp_path / "repo-two"
    root_one.mkdir()
    root_two.mkdir()
    for root, value, key in ((root_one, "one", "repo-one"), (root_two, "two", "repo-two")):
        record = store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=AgentScope.REPOSITORY,
                scope_id=key,
                key="root-isolated-key",
                value=value,
                confidence=0.95,
                status=MemoryStatus.CONFIRMED,
                provenance={"root": str(root)},
            ),
            actor="user",
            idempotency_key=key,
        )
        assert record.status is MemoryStatus.CONFIRMED


def test_task_conflicts_are_isolated_by_provenance_root(store: MemoryStore, tmp_path: Path):
    for index in range(2):
        record = store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=AgentScope.TASK,
                scope_id="same-task",
                key="root-aware-task-key",
                value=index,
                confidence=0.95,
                status=MemoryStatus.CONFIRMED,
                provenance={"root": str(tmp_path / f"repo-{index}")},
            ),
            idempotency_key=f"root-aware-task-{index}",
        )
        assert record.status is MemoryStatus.CONFIRMED


def test_consistency_memory_kinds_round_trip():
    kinds = (
        MemoryKind.FINDING,
        MemoryKind.REUSABLE_CANDIDATE,
        MemoryKind.CONTRACT_MAPPING,
        MemoryKind.REJECTED_APPROACH,
        MemoryKind.UNKNOWN,
        MemoryKind.VALIDATION,
    )
    for kind in kinds:
        record = MemoryRecord.create(kind=kind, scope=AgentScope.TASK, key=kind.value, value={"kind": kind.value})
        restored = MemoryRecord.from_dict(record.to_dict())
        assert restored.kind is kind


def test_record_idempotency_reuses_existing_record(store: MemoryStore):
    first = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.TASK,
            key="same-request",
            value="first",
            scope_id="task-1",
        ),
        actor="agent",
        idempotency_key="memory-request-1",
    )
    second = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.TASK,
            key="same-request",
            value="second",
            scope_id="task-1",
        ),
        actor="agent",
        idempotency_key="memory-request-1",
    )

    assert second.record_id == first.record_id
    assert store.count() == 1
    assert [event.kind for event in store.state_store.events(
        stream_id=memory_event_stream_id(AgentScope.TASK, "task-1", "same-request")
    )].count("memory.recorded") == 1


def test_evidence_memory_persists_revision_metadata_and_is_idempotent(store: MemoryStore, tmp_path: Path):
    record = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        scope_id="repo",
        key="guard:finding:stable:rev-1",
        value={"status": "verified", "evidence_ids": ["ev-1"]},
        evidence_ids=("ev-1",),
        repository_revision="rev-1",
        path_refs=("src/app.py",),
        symbol_refs=("App.run",),
        related_task="task-1",
        expires_at=9999999999.0,
        provenance={"root": str(tmp_path), "repository_id": "repo-id"},
    )
    first = store.record(record, idempotency_key="guard:finding:stable:rev-1")
    second = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            scope_id="repo",
            key="guard:finding:stable:rev-1",
            value={"status": "changed"},
            repository_revision="rev-1",
        ),
        idempotency_key="guard:finding:stable:rev-1",
    )
    restored = store.get(first.record_id, **_repository_identity(first))

    assert second.record_id == first.record_id
    assert restored is not None
    assert restored.repository_revision == "rev-1"
    assert restored.path_refs == ("src/app.py",)
    assert restored.symbol_refs == ("App.run",)
    assert restored.related_task == "task-1"


def test_record_idempotency_is_atomic_under_concurrency(store: MemoryStore):
    def record_attempt(index: int) -> str:
        saved = store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=AgentScope.TASK,
                key="concurrent",
                value=index,
                scope_id="task-concurrent",
            ),
            actor="agent",
            idempotency_key="memory-concurrent-1",
        )
        return saved.record_id

    with ThreadPoolExecutor(max_workers=4) as executor:
        record_ids = list(executor.map(record_attempt, range(4)))

    assert len(set(record_ids)) == 1
    assert store.count() == 1
    assert [event.kind for event in store.state_store.events(
        stream_id=memory_event_stream_id(AgentScope.TASK, "task-concurrent", "concurrent")
    )].count("memory.recorded") == 1


def test_conflicting_high_confidence_insert_is_atomic_under_concurrency(tmp_path: Path):
    db_path = tmp_path / "agent_state.sqlite"
    stores = [
        MemoryStore(AgentStateStore(db_path)),
        MemoryStore(AgentStateStore(db_path)),
    ]

    def record_attempt(index: int) -> MemoryRecord:
        return stores[index].record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=AgentScope.REPOSITORY,
                scope_id="repo",
                key="concurrent-conflict",
                value=index,
                confidence=0.95,
                status=MemoryStatus.CONFIRMED,
                provenance={"root": str(tmp_path / "repo")},
            ),
            actor="agent",
            idempotency_key=f"conflict-{index}",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        saved = list(executor.map(record_attempt, range(2)))

    assert sum(item.status in (MemoryStatus.ACTIVE, MemoryStatus.CONFIRMED) for item in saved) == 1
    assert sum(item.status is MemoryStatus.QUARANTINED for item in saved) == 1

def test_repository_revision_is_preserved_in_provenance(store: MemoryStore, tmp_path: Path):
    record = MemoryRecord.create(
        kind=MemoryKind.FINDING,
        scope=AgentScope.REPOSITORY,
        key="parser",
        value="uses Pratt parsing",
        provenance={
            "root": str(tmp_path),
            "repository_id": "repo-id",
            "repository_revision": "rev-1",
            "path_refs": ["src/parser.py"],
            "symbol_refs": ["Parser.parse"],
            "related_task": "task-1",
        },
    )

    saved = store.record(record)
    restored = store.get(saved.record_id, **_repository_identity(saved))

    assert restored is not None
    assert restored.repository_revision == "rev-1"
    assert restored.path_refs == ("src/parser.py",)
    assert restored.symbol_refs == ("Parser.parse",)
    assert restored.provenance["related_task"] == "task-1"


def test_mark_stale_for_revision_preserves_metadata_and_emits_event(store: MemoryStore, tmp_path: Path):
    record = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            key="parser",
            value="old evidence",
            status=MemoryStatus.CONFIRMED,
            provenance={
                "root": str(tmp_path),
                "repository_id": "repo-id",
                "repository_revision": "rev-1",
                "path_refs": ["src/parser.py"],
            },
        )
    )

    assert store.mark_stale_for_revision(str(tmp_path), "rev-2", ["src/parser.py"]) == 1

    stale = store.get(record.record_id, **_repository_identity(record))
    assert stale is not None
    assert stale.status is MemoryStatus.STALE
    assert stale.provenance["repository_revision"] == "rev-1"
    assert stale.provenance["staled_by_revision"] == "rev-2"
    assert stale.provenance["superseded_metadata"]["status"] == "confirmed"
    stream_parts = (AgentScope.REPOSITORY.value, "", "parser")
    stream_id = "memory:" + "".join(f"{len(part)}:{part}" for part in stream_parts)
    assert any(event.kind == "memory.staled" for event in store.state_store.events(stream_id=stream_id))


def test_mark_stale_for_revision_guards_revision_paths_root_and_repeats(store: MemoryStore, tmp_path: Path):
    record = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            key="guarded",
            value="evidence",
            status=MemoryStatus.CONFIRMED,
            provenance={
                "repository_id": 'repo-evidence', "root": str(tmp_path),
                "repository_revision": "rev-1",
                "path_refs": ["src/guarded.py"],
            },
        )
    )

    assert store.mark_stale_for_revision(str(tmp_path), "rev-1", ["src/guarded.py"]) == 0
    assert store.mark_stale_for_revision(str(tmp_path), "rev-2", ["src/other.py"]) == 0
    assert store.mark_stale_for_revision(str(tmp_path), "rev-2", ["other/src/guarded.py"]) == 0
    assert store.mark_stale_for_revision(str(tmp_path / "other"), "rev-2", ["src/guarded.py"]) == 0
    assert store.mark_stale_for_revision(str(tmp_path), "rev-2", None) == 0

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(
            lambda _: store.mark_stale_for_revision(str(tmp_path), "rev-2", ["src/guarded.py"]),
            range(2),
        ))

    assert sorted(results) == [0, 1]
    stream_parts = (AgentScope.REPOSITORY.value, "", "guarded")
    stream_id = "memory:" + "".join(f"{len(part)}:{part}" for part in stream_parts)
    events = store.state_store.events(stream_id=stream_id)
    assert [event.kind for event in events].count("memory.staled") == 1
    assert store.get(record.record_id, **_repository_identity(record)).status is MemoryStatus.STALE


def test_mark_stale_for_revision_matches_beyond_100k_rows(store: MemoryStore, tmp_path: Path):
    root = str(tmp_path)
    rows = [
        (
            f"bulk-{index}",
            MemoryKind.FINDING.value,
            AgentScope.REPOSITORY.value,
            "",
            f"bulk-{index}",
            json.dumps("unrelated"),
            MemoryStatus.CONFIRMED.value,
            1.0,
            "agent",
            "[]",
            "normal",
            None,
            None,
            None,
            json.dumps({"repository_id": 'repo-evidence', "root": root, "repository_revision": "rev-1", "path_refs": [f"src/other-{index}.py"]}),
            float(index + 2),
            float(index + 2),
            None,
        )
        for index in range(100_000)
    ]
    rows.append(
        (
            "bulk-match",
            MemoryKind.FINDING.value,
            AgentScope.REPOSITORY.value,
            "",
            "bulk-match",
            json.dumps("matching"),
            MemoryStatus.CONFIRMED.value,
            1.0,
            "agent",
            "[]",
            "normal",
            None,
            None,
            None,
            json.dumps({"repository_id": 'repo-evidence', "root": root, "repository_revision": "rev-1", "path_refs": ["src/match.py"]}),
            1.0,
            1.0,
            None,
        )
    )
    con = connect_sqlite(store.state_store.db_path)
    try:
        con.executemany(
            """
            INSERT INTO agent_memory_records (
                record_id, kind, scope, scope_id, key, value, status, confidence, source,
                evidence_ids, sensitivity, contradicts_record_id, supersedes_record_id,
                quarantine_reason, provenance, created_at, updated_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        con.commit()
    finally:
        con.close()

    assert store.mark_stale_for_revision(root, "rev-2", ["src/match.py"]) == 1
    assert store.get("bulk-match", scope=AgentScope.REPOSITORY, repository_id='repo-evidence', root=root).status is MemoryStatus.STALE


def test_mark_stale_for_revision_matches_relative_and_absolute_roots(store: MemoryStore, tmp_path: Path):
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as root_dir:
        relative_root = os.path.relpath(root_dir, Path.cwd())
        record = store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=AgentScope.REPOSITORY,
                key="relative-root",
                value="evidence",
                status=MemoryStatus.CONFIRMED,
                provenance={
                    "repository_id": 'repo-evidence', "root": relative_root,
                    "repository_revision": "rev-1",
                    "path_refs": ["src/relative.py"],
                },
            )
        )

        assert store.mark_stale_for_revision(root_dir, "rev-2", ["src/relative.py"]) == 1
    assert store.get(record.record_id, **_repository_identity(record)).status is MemoryStatus.STALE


def test_mark_stale_for_revision_deduplicates_and_caps_changed_paths(store: MemoryStore, tmp_path: Path):
    record = store.record(
        MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.REPOSITORY,
            key="bounded-paths",
            value="evidence",
            status=MemoryStatus.CONFIRMED,
            provenance={
                "repository_id": 'repo-evidence', "root": str(tmp_path),
                "repository_revision": "rev-1",
                "path_refs": ["src/match.py"],
            },
        )
    )
    changed_paths = [None, "None", "src/match.py", "src/match.py"] + [
        f"src/other-{index}.py" for index in range(64)
    ]

    assert store.mark_stale_for_revision(str(tmp_path), "rev-2", changed_paths) == 1
    stale = store.get(record.record_id, **_repository_identity(record))
    assert stale is not None
    bounded_paths = stale.provenance["staled_changed_paths"]
    assert len(bounded_paths) == 32
    assert len(set(bounded_paths)) == len(bounded_paths)
    assert "None" not in bounded_paths


def test_mark_stale_batch_rolls_back_and_repeats_idempotently(store: MemoryStore, tmp_path: Path, monkeypatch):
    records = [
        store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=AgentScope.REPOSITORY,
                key=f"batch-{index}",
                value="evidence",
                status=MemoryStatus.CONFIRMED,
                provenance={
                    "repository_id": 'repo-evidence', "root": str(tmp_path),
                    "repository_revision": "rev-1",
                    "path_refs": [f"src/batch-{index}.py"],
                },
            )
        )
        for index in range(2)
    ]
    original_create = AgentEvent.create
    calls = 0

    def fail_on_second_create(cls, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected batch failure")
        return original_create(*args, **kwargs)

    monkeypatch.setattr(AgentEvent, "create", classmethod(fail_on_second_create))
    with pytest.raises(RuntimeError, match="injected batch failure"):
        store.mark_stale_for_revision(str(tmp_path), "rev-2", ["src/batch-0.py", "src/batch-1.py"])

    assert [store.get(record.record_id, **_repository_identity(record)).status for record in records] == [
        MemoryStatus.CONFIRMED,
        MemoryStatus.CONFIRMED,
    ]
    assert all(
        not [event for event in store.state_store.events(
            stream_id=f"memory:{AgentScope.REPOSITORY.value}:batch-{index}"
        ) if event.kind == "memory.staled"]
        for index in range(2)
    )

    count = store.mark_stale_for_revision(str(tmp_path), "rev-2", ["src/batch-0.py", "src/batch-1.py"])
    assert count == 2
    assert store.mark_stale_for_revision(str(tmp_path), "rev-2", ["src/batch-0.py", "src/batch-1.py"]) == 0


def test_memory_write_failure_rolls_back_record_event_and_cursor(store: MemoryStore, monkeypatch):
    idempotency_key = "memory-write-rollback"
    stream_ids: list[str] = []
    append_in_transaction = store.state_store.append_in_transaction
    save_record_row = store._save_record_row

    def capture_append(con, event, **kwargs):
        stream_ids.append(event.stream_id)
        result = append_in_transaction(con, event, **kwargs)
        assert con.execute(
            "SELECT COUNT(*) FROM agent_events WHERE stream_id = ? AND idempotency_key = ?",
            (event.stream_id, idempotency_key),
        ).fetchone()[0] == 1
        assert con.execute(
            "SELECT last_seq FROM agent_event_cursors WHERE stream_id = ?",
            (event.stream_id,),
        ).fetchone() == (1,)
        return result

    def fail_after_record_insert(con, record):
        save_record_row(con, record)
        assert con.execute(
            "SELECT COUNT(*) FROM agent_memory_records WHERE record_id = ?",
            (record.record_id,),
        ).fetchone()[0] == 1
        raise RuntimeError("injected failure after memory and event writes")

    monkeypatch.setattr(store.state_store, "append_in_transaction", capture_append)
    monkeypatch.setattr(store, "_save_record_row", fail_after_record_insert)
    with pytest.raises(RuntimeError, match="injected failure"):
        store.record(
            MemoryRecord.create(
                kind=MemoryKind.FINDING,
                scope=AgentScope.TASK,
                scope_id="task-rollback",
                key="rollback-memory",
                value={"safe": "transactional"},
            ),
            idempotency_key=idempotency_key,
        )

    assert len(stream_ids) == 1
    with closing(connect_sqlite(store.state_store.db_path)) as con:
        record_count = con.execute(
            "SELECT COUNT(*) FROM agent_memory_records WHERE key = ?",
            ("rollback-memory",),
        ).fetchone()[0]
        event_count = con.execute(
            "SELECT COUNT(*) FROM agent_events WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()[0]
        cursor_count = con.execute(
            "SELECT COUNT(*) FROM agent_event_cursors WHERE stream_id = ?",
            (stream_ids[0],),
        ).fetchone()[0]
    assert record_count == 0
    assert event_count == 0
    assert cursor_count == 0
