from __future__ import annotations

import time
from contextlib import closing
import pytest
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
from local_ai_hub.sqlite_support import connect_sqlite


def test_memory_compaction_basic(tmp_path):
    store_dir = tmp_path / "agent_state.sqlite"
    state_store = AgentStateStore(store_dir)
    mem_store = MemoryStore(state_store)
    root = str(tmp_path.resolve())
    task_id = "compaction-test-task"

    # Insert 4 local task finding records
    now = time.time()
    for i in range(4):
        rec = MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.TASK,
            scope_id=task_id,
            key=f"discovery_{i}",
            value={"detail": f"found item {i}"},
            confidence=0.9,
            source="test",
            provenance={"root": root, "task_id": task_id},
        )
        mem_store.record(rec)

    # Initial count should be 4
    active_before = mem_store.find(
        scope=AgentScope.TASK,
        status=MemoryStatus.ACTIVE,
        root=root,

        task_id=task_id,
    )
    assert len(active_before) == 4

    # Compact with min_records=3
    res = mem_store.compact(min_records=3, actor="test_runner")
    assert res["success"] is True
    assert res["compacted_groups"] == 1
    assert res["compacted_records"] == 4
    assert len(res["created_records"]) == 1

    digest_info = res["created_records"][0]
    assert digest_info["key"].startswith("compacted_finding_")
    assert digest_info["value"]["record_count"] == 4

    # Active records in TASK scope: the 4 original should now be SUPERSEDED, and 1 new compacted digest is ACTIVE
    active_after = mem_store.find(
        scope=AgentScope.TASK,
        status=MemoryStatus.ACTIVE,
        root=root,

        task_id=task_id,
    )
    assert len(active_after) == 1
    assert active_after[0].key.startswith("compacted_finding_")

    # Check that superseded records point to the digest
    superseded = mem_store.find(
        scope=AgentScope.TASK,
        status=MemoryStatus.SUPERSEDED,
        root=root,

        task_id=task_id,
    )
    assert len(superseded) == 4
    for r in superseded:
        assert r.supersedes_record_id == active_after[0].record_id


def test_memory_compaction_insufficient_records(tmp_path):
    store_dir = tmp_path / "agent_state.sqlite"
    state_store = AgentStateStore(store_dir)
    mem_store = MemoryStore(state_store)
    root = str(tmp_path.resolve())
    task_id = "compaction-test-task"

    # Insert only 2 records
    for i in range(2):
        rec = MemoryRecord.create(
            kind=MemoryKind.FINDING,
            scope=AgentScope.TASK,
            scope_id=task_id,
            key=f"gotcha_{i}",
            value=f"watch out {i}",
            provenance={"root": root, "task_id": task_id},
        )
        mem_store.record(rec)

    # Compact with min_records=3 should skip
    res = mem_store.compact(min_records=3)
    assert res["success"] is True
    assert res["compacted_groups"] == 0
    assert res["compacted_records"] == 0


@pytest.mark.parametrize("target_scope", [AgentScope.GLOBAL, AgentScope.REPOSITORY])
def test_compaction_cannot_promote_session_memory_without_approval(tmp_path, target_scope):
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    memory = MemoryStore(state)
    for index in range(2):
        memory.record(MemoryRecord.create(
            kind=MemoryKind.FINDING, scope=AgentScope.SESSION, scope_id="private-session",
            key=f"private-{index}", value=f"session observation {index}",
        ))
    with closing(connect_sqlite(state.db_path)) as con:
        before = con.execute("SELECT COUNT(*) FROM agent_events").fetchone()[0]

    with pytest.raises(ValueError, match="cannot change scope"):
        memory.compact(min_records=2, target_scope=target_scope)

    assert memory.count() == 2
    with closing(connect_sqlite(state.db_path)) as con:
        assert con.execute("SELECT COUNT(*) FROM agent_events").fetchone()[0] == before
    assert memory.find(scope=AgentScope.GLOBAL) == []


def test_compaction_does_not_resurrect_a_concurrently_deleted_observation(tmp_path, monkeypatch):
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    memory = MemoryStore(state)
    records = [memory.record(MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.SESSION, scope_id="session",
        key=f"observation-{index}", value=index,
    )) for index in range(2)]
    peer = MemoryStore(AgentStateStore(state.db_path))
    decode = memory._decode_memory_rows

    def delete_after_snapshot(rows):
        snapshot = decode(rows)
        assert peer.delete(records[0].record_id, scope=AgentScope.SESSION,
                           scope_id="session", session_id="session")
        return snapshot

    monkeypatch.setattr(memory, "_decode_memory_rows", delete_after_snapshot)
    result = memory.compact(min_records=2)

    assert result["compacted_groups"] == 0
    assert result["created_records"] == []
    assert peer.count() == 1
    remaining = peer.find(scope=AgentScope.SESSION, session_id="session")
    assert [record.record_id for record in remaining] == [records[1].record_id]
    assert remaining[0].status is MemoryStatus.ACTIVE
