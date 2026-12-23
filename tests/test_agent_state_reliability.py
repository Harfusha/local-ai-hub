from __future__ import annotations

import sqlite3
import subprocess
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from local_ai_hub.agent_blackboard import BlackboardStore
from local_ai_hub.agent_context import ContextCompiler, ContextRequest
from local_ai_hub.agent_events import AgentEvent, AgentStateStore
from local_ai_hub.agent_identity import AgentScope
from local_ai_hub.agent_incidents import IncidentStore
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
from local_ai_hub.agent_tasks import (
    CompletionGateError, GoalContract, ScopeContext, TaskCheckpoint, TaskState, TaskStatus, TaskStore,
)
from local_ai_hub import trace_context
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub import agent_verification
from local_ai_hub.leases import ScopeLeaseStore
from local_ai_hub.rag import RAGStore
from local_ai_hub.http_server import _api_result_http_response
from local_ai_hub.scheduler import QueueFullError


def test_memory_expiration_and_reap(tmp_path: Path) -> None:
    db = tmp_path / "state.sqlite3"
    state_store = AgentStateStore(db)
    mem_store = MemoryStore(state_store)

    now = time.time()
    # 1. Normal record (no expiry)
    rec1 = MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.GLOBAL,
        key="normal_key",
        value="normal_val",
    )
    # 2. Expired record
    rec2 = MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.GLOBAL,
        key="expired_key",
        value="expired_val",
        expires_at=now - 50.0,
    )
    # 3. Future expiring record
    rec3 = MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.GLOBAL,
        key="future_key",
        value="future_val",
        expires_at=now + 500.0,
    )

    mem_store.record(rec1)
    mem_store.record(rec2)
    mem_store.record(rec3)

    # find() should only return non-expired records by default
    found = mem_store.find()
    keys = {r.key for r in found}
    assert "normal_key" in keys
    assert "future_key" in keys
    assert "expired_key" not in keys

    # find(include_expired=True) returns all
    all_found = mem_store.find(include_expired=True)
    all_keys = {r.key for r in all_found}
    assert "expired_key" in all_keys

    # get() filters expired by default
    assert mem_store.get(rec2.record_id) is None
    assert mem_store.get(rec2.record_id, include_expired=True) is not None
    assert mem_store.get(rec1.record_id) is not None

    # reap_expired() removes expired records
    reaped = mem_store.reap_expired()
    assert reaped == 1
    assert mem_store.get(rec2.record_id, include_expired=True) is None
    assert mem_store.get(rec1.record_id) is not None


def test_task_heartbeat_and_extended_reap(tmp_path: Path) -> None:
    db = tmp_path / "state.sqlite3"
    state_store = AgentStateStore(db)
    task_store = TaskStore(state_store, default_heartbeat_ttl=10.0)
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=repo_root, check=True)
    subprocess.run(["git", "config", "user.name", "Agent state test"], cwd=repo_root, check=True)
    subprocess.run(["git", "config", "user.email", "agent-state-test@example.invalid"], cwd=repo_root, check=True)
    (repo_root / "README.md").write_text("test repository\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "initialize test repository"], cwd=repo_root, check=True)
    control = repo_root / ".local-ai-hub"
    control.mkdir()
    (control / ".gitignore").write_text("local/\n", encoding="utf-8")
    from local_ai_hub.repo_agent_state import ensure_agent_os_layout
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    ensure_agent_os_layout(repo_root)
    RepoKnowledgeStore(repo_root).bootstrap(
        str(uuid.uuid4()), mode="shared", owner="test-bootstrap",
        idempotency_key="test-project-bootstrap", authorize_write=lambda: True,
    )
    subprocess.run(["git", "add", ".local-ai-hub"], cwd=repo_root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "bootstrap shared Agent OS"], cwd=repo_root, check=True)

    contract = GoalContract(
        goal="test heartbeat",
        acceptance_criteria=("heartbeat updates and reaping are correct",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "heartbeat updates and reaping are correct": {"evidence_type": "test"},
        }}},
    )
    context = ScopeContext()
    trace_token = trace_context.set_context(
        agent="agent-a", request_id="heartbeat-request", trace_id="heartbeat-trace"
    )
    t1 = task_store.create(contract, context, task_id="task_hb_1", repo_root=str(repo_root))
    t1 = task_store.transition(t1.task_id, TaskStatus.ACTIVE, reason="activate", actor="agent", idempotency_key="act1")

    # Call heartbeat
    before_hb = t1.heartbeat_expires_at
    time.sleep(0.01)
    t1_updated = task_store.heartbeat(t1.task_id, ttl_seconds=60.0)
    assert t1_updated.heartbeat_expires_at > before_hb

    # Create tasks in various states with expired heartbeats
    t_active = task_store.create(contract, context, task_id="task_act", repo_root=str(repo_root))
    task_store.transition(t_active.task_id, TaskStatus.ACTIVE, reason="act", actor="agent", idempotency_key="act_t")

    t_verifying = task_store.create(contract, context, task_id="task_ver", repo_root=str(repo_root))
    task_store.transition(t_verifying.task_id, TaskStatus.ACTIVE, reason="act", actor="agent", idempotency_key="act_v")
    task_store.transition(t_verifying.task_id, TaskStatus.VERIFYING, reason="ver", actor="agent", idempotency_key="ver_v")

    t_waiting = task_store.create(contract, context, task_id="task_wait", repo_root=str(repo_root))
    task_store.transition(t_waiting.task_id, TaskStatus.ACTIVE, reason="act", actor="agent", idempotency_key="act_w")
    task_store.transition(t_waiting.task_id, TaskStatus.WAITING, reason="wait", actor="agent", idempotency_key="wait_w")

    t_blocked = task_store.create(contract, context, task_id="task_block", repo_root=str(repo_root))
    task_store.transition(t_blocked.task_id, TaskStatus.ACTIVE, reason="act", actor="agent", idempotency_key="act_b")
    task_store.transition(t_blocked.task_id, TaskStatus.BLOCKED, reason="block", actor="agent", idempotency_key="block_b")
    trace_context.reset_context(trace_token)

    # Manually backdate heartbeats after transitions complete
    with closing(sqlite3.connect(db)) as con:
        con.execute(
            "UPDATE agent_tasks_projection SET heartbeat_expires_at = ? WHERE task_id IN ('task_act', 'task_ver', 'task_wait', 'task_block')",
            (time.time() - 10,),
        )
        con.commit()

    reaped = task_store.reap_expired_heartbeats(repo_root=repo_root)
    assert "task_act" in reaped
    assert "task_ver" in reaped
    assert "task_wait" in reaped
    assert "task_block" in reaped

    assert task_store.get("task_act").status == TaskStatus.ABANDONED
    assert task_store.get("task_ver").status == TaskStatus.ABANDONED
    assert task_store.get("task_wait").status == TaskStatus.ABANDONED
    assert task_store.get("task_block").status == TaskStatus.ABANDONED


def test_task_complete_from_waiting_or_blocked_requires_verified_receipts(tmp_path: Path) -> None:
    db = tmp_path / "state.sqlite3"
    state_store = AgentStateStore(db)
    task_store = TaskStore(state_store)

    contract = GoalContract(
        goal="complete waiting",
        acceptance_criteria=("task lifecycle",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "task lifecycle": {"evidence_type": "test"},
        }}},
    )
    context = ScopeContext()
    t_wait = task_store.create(contract, context, task_id="t_wait_comp")
    task_store.transition(t_wait.task_id, TaskStatus.ACTIVE, reason="act", actor="agent", idempotency_key="act_wc")
    task_store.transition(t_wait.task_id, TaskStatus.WAITING, reason="wait", actor="agent", idempotency_key="wait_wc")

    with pytest.raises(CompletionGateError, match="Cannot transition to COMPLETED"):
        task_store.complete("t_wait_comp")
    assert task_store.get("t_wait_comp").status == TaskStatus.WAITING

    t_block = task_store.create(contract, context, task_id="t_block_comp")
    task_store.transition(t_block.task_id, TaskStatus.ACTIVE, reason="act", actor="agent", idempotency_key="act_bc")
    task_store.transition(t_block.task_id, TaskStatus.BLOCKED, reason="block", actor="agent", idempotency_key="block_bc")

    with pytest.raises(CompletionGateError, match="Cannot transition to COMPLETED"):
        task_store.complete("t_block_comp")
    assert task_store.get("t_block_comp").status == TaskStatus.BLOCKED


def test_blackboard_delete(tmp_path: Path) -> None:
    db = tmp_path / "bb.sqlite3"
    bb = BlackboardStore(db)

    bb.update("board_1", "sec_a", "content_a", author="alice")
    bb.update("board_1", "sec_b", "content_b", author="bob")
    bb.update("board_2", "sec_c", "content_c", author="carol")

    # Delete single section
    del_res = bb.delete("board_1", section="sec_a")
    assert del_res["success"] is True
    assert del_res["deleted_count"] == 1
    assert bb.get("board_1", section="sec_a")["success"] is False
    assert len(bb.get("board_1")["sections"]) == 1

    # Delete entire board
    del_board = bb.delete("board_1")
    assert del_board["success"] is True
    assert del_board["deleted_count"] == 1
    assert bb.get("board_1")["sections"] == {}
    assert bb.get("board_2", section="sec_c")["section"]["content"] == "content_c"


def test_event_store_schema_and_publish_overflow(tmp_path: Path) -> None:
    db = tmp_path / "events.sqlite3"
    store = AgentStateStore(db)

    # Subscribe with tiny queue
    q = store.subscribe(maxsize=2)
    # Append 5 events
    for i in range(5):
        store.append(AgentEvent.create(stream_id="s1", kind="test.evt", payload={"idx": i}))

    # Queue should stay bounded and mark every evicted or dropped sequence.
    items = []
    while not q.empty():
        items.append(q.get_nowait())
    assert len(items) <= 2
    gap_ranges = [
        item_range
        for item in items if item.kind == "stream.gap"
        for item_range in item.payload.get("gap_ranges", [])
    ]
    assert gap_ranges
    assert all(
        any(item_range["stream_id"] == "s1" and item_range["from_seq"] <= seq <= item_range["to_seq"] for item_range in gap_ranges)
        for seq in range(1, 5)
    )
    assert any(item.kind == "test.evt" and item.seq == 5 for item in items)


def test_store_concurrency_locks(tmp_path: Path) -> None:
    db = tmp_path / "concurrent.sqlite3"
    state_store = AgentStateStore(db)

    errors: list[Exception] = []
    start = threading.Barrier(8)

    def init_stores() -> None:
        try:
            start.wait()
            m = MemoryStore(state_store)
            i = IncidentStore(state_store)
            v = VerificationStore(state_store)
            c = ContextCompiler(state_store)
            assert m._initialized
            assert i._initialized
            assert v._initialized
            assert c._initialized
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=init_stores) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []


def test_verification_schema_is_not_partially_visible_during_init(tmp_path: Path, monkeypatch) -> None:
    db = tmp_path / "agent_state.sqlite3"
    state_store = AgentStateStore(db)
    real_connect = agent_verification.connect_sqlite
    visible_groups: list[set[str]] = []

    class ObservedConnection:
        def __init__(self, connection):
            self.connection = connection
            self.observed = False

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def __enter__(self):
            self.connection.__enter__()
            return self

        def __exit__(self, *exc):
            return self.connection.__exit__(*exc)

        def execute(self, sql, *args):
            result = self.connection.execute(sql, *args)
            if not self.observed and "create table" in sql.casefold() and "agent_verification_receipts" in sql:
                self.observed = True
                observer = sqlite3.connect(db, timeout=0.2)
                try:
                    names = {
                        row[0]
                        for row in observer.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    }
                    visible_groups.append(names & {
                        "agent_verification_receipts", "agent_change_intents", "agent_outcomes",
                    })
                finally:
                    observer.close()
            return result

    monkeypatch.setattr(
        agent_verification,
        "connect_sqlite",
        lambda path: ObservedConnection(real_connect(path)),
    )

    VerificationStore(state_store)

    assert visible_groups == [set()]


def test_disabled_agent_state_keeps_stateless_context_useful(tmp_path: Path) -> None:
    state = AgentStateStore(tmp_path / "agent_state.sqlite3", enabled=False)
    leases = ScopeLeaseStore(tmp_path / "leases")
    repo = tmp_path / "repo"
    repo.mkdir()
    claimed = leases.claim(owner="other-agent", root=str(repo), paths=["src/core.py"], purpose="inspect")
    assert claimed["success"] is True

    compiler = ContextCompiler(state, lease_store=leases)
    compiled = compiler.compile(
        ContextRequest(
            task_id="task-stateless",
            token_budget=512,
            include_kinds=("active_lease",),
            root=str(repo),
        )
    )

    assert state.enabled is False
    assert compiled.elements
    assert "src/core.py" in compiled.text()
    assert "other-agent" in compiled.text()
    assert compiled.to_dict(compact=True)["etag"]


def test_rag_embedder_queue_exception_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kwargs: (
            {
                "operation": operation,
                "language": language,
                "model": "test-embedding-model",
                "backend": "test-backend",
                "device": "cpu",
                "model_digest": "a" * 64,
            }
            if operation == "document" and language == "en" else None
        ),
    )
    services = MagicMock()
    services.embed.side_effect = QueueFullError("queue full")

    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "rag": {"extensions": [".py"]},
    }
    store = RAGStore(config=config, services=services, reranker=MagicMock())
    root = tmp_path / "proj"
    root.mkdir()
    f1 = root / "code.py"
    f1.write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    res = store.index(str(root), document_languages={"code.py": "en"})
    services.embed.assert_called_once()
    assert res["success"] is False
    assert res["retryable"] is True
    assert res["error_code"] == "queue_limit"
    assert res["operation_not_started"] is True
    assert res["request_not_sent"] is True
    assert res["retry_after_seconds"] == 5

    document_result = store.ingest_document(
        root=str(root), workspace="workspace", title="deferred", content="A document.",
        metadata={"language": "en"},
    )
    assert document_result["success"] is True
    assert document_result["degraded"] is True
    assert document_result["embedded"] is False
    assert document_result["retrieval_mode"] == "lexical_only"
    assert document_result["fallback"] == "embedding_admission_rejected"
    assert document_result["embedding_failure_kind"] == "QueueFullError"
    assert document_result["embedding_retryable"] is True
    with closing(store._connect()) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM rag_documents WHERE workspace=? AND path=?",
            ("workspace", "doc:deferred"),
        ).fetchone()[0] == 1

def test_http_and_mcp_coordination_endpoints(tmp_path: Path) -> None:
    from local_ai_hub.client import HubClient

    c = HubClient.__new__(HubClient)
    c.post = MagicMock(return_value={"success": True, "deleted_count": 1})
    res = c.coord("blackboard_delete", board_id="b1", section="s1")
    assert res["success"] is True
    c.post.assert_called_once_with(
        "/api/agent-state/blackboard",
        {
            "action": "delete",
            "board_id": "b1",
            "section": "s1",
        },
    )


def test_incident_initialization_retries_transient_preflight_drift(tmp_path: Path, monkeypatch):
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    state._ensure_schema()
    original = state._preflight_schema_read_only
    attempts = []

    def preflight():
        attempts.append(1)
        if len(attempts) == 1:
            raise sqlite3.OperationalError("database is locked: agent_state changed during schema preflight")
        original()

    monkeypatch.setattr(state, "_preflight_schema_read_only", preflight)
    incidents = IncidentStore(state)
    assert incidents._initialized
    assert len(attempts) == 2


def test_incident_initialization_rejects_invalid_schema_without_retry(tmp_path: Path, monkeypatch):
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    state._ensure_schema()
    attempts = []

    def preflight():
        attempts.append(1)
        raise RuntimeError("invalid durable schema")

    monkeypatch.setattr(state, "_preflight_schema_read_only", preflight)
    with pytest.raises(RuntimeError, match="invalid durable schema"):
        IncidentStore(state)
    assert len(attempts) == 1
    with closing(sqlite3.connect(state.db_path)) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name = 'agent_incidents'").fetchone() is None


def test_incident_schema_is_not_partially_visible_during_initialization(tmp_path: Path, monkeypatch):
    from local_ai_hub import agent_incidents

    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    state._ensure_schema()
    real_connect = agent_incidents.connect_sqlite
    observations = []

    class ObservedConnection:
        def __init__(self, connection):
            self.connection = connection

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def __enter__(self):
            self.connection.__enter__()
            return self

        def __exit__(self, *exc):
            return self.connection.__exit__(*exc)

        def execute(self, sql, *args):
            result = self.connection.execute(sql, *args)
            if "create table" in sql.casefold() and "agent_incidents" in sql:
                with closing(sqlite3.connect(state.db_path, timeout=0.2)) as reader:
                    observations.append(reader.execute(
                        "SELECT name FROM sqlite_master WHERE name = 'agent_incidents'"
                    ).fetchall())
            return result

    monkeypatch.setattr(agent_incidents, "connect_sqlite", lambda *a, **kw: ObservedConnection(real_connect(*a, **kw)))
    assert IncidentStore(state)._initialized
    assert observations == [[]]


def test_standalone_verification_schema_reopens_with_required_task_projection(tmp_path: Path):
    path = tmp_path / "agent_state.sqlite"
    verification = VerificationStore(AgentStateStore(path))
    assert verification.task_store is None
    reopened = AgentStateStore(path)
    reopened._ensure_schema()
    assert IncidentStore(reopened)._initialized
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT name FROM sqlite_master WHERE name = 'agent_tasks_projection'").fetchone()
