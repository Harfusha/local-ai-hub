from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from local_ai_hub.agent_events import AgentEvent, AgentStateStore, SwarmPubSub
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStore
from local_ai_hub.agent_tasks import CompletionGateError, GoalContract, TaskStore, TaskStatus
from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore
from local_ai_hub.agent_context import ContextCompiler, ContextRequest
from local_ai_hub.agent_blackboard import BlackboardStore
from local_ai_hub.features import FeatureSet
from local_ai_hub.leases import ScopeLeaseStore
from local_ai_hub.sqlite_support import connect_sqlite


def test_speculative_draft_reads_text_key(tmp_path: Path):
    """A1: speculative_draft must read 'text' (not 'response') from _generate() result."""
    from local_ai_hub.services import LocalAIServices

    config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"fast_code": "test-model", "heavy_code": "test-heavy"},
    }
    services = LocalAIServices(
        config=config,
        runtime=MagicMock(),
        scheduler=MagicMock(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=MagicMock(),
    )
    # Mock _generate to return the standard dict with "text"
    services._generate = MagicMock(return_value={
        "success": True,
        "text": "def add(a, b):\n    return a + b\n",
        "duration_ms": 42,
    })

    result = services.speculative_draft({"task": "add function"})
    assert result["success"] is True
    assert result["draft"] == "def add(a, b):\n    return a + b"


def test_swarm_pubsub_publish_appends_to_state_store(tmp_path: Path):
    """A2: SwarmPubSub.publish must call append() not non-existent append_event()."""
    db_path = tmp_path / "state.sqlite3"
    state_store = AgentStateStore(db_path=db_path)
    state_store._ensure_schema()

    pubsub = SwarmPubSub(state_store=state_store)
    res = pubsub.publish("test_channel", message={"msg": "hello"}, sender="agent_1")
    assert res["success"] is True

    # Verify the event was actually persisted in agent_events table
    con = connect_sqlite(db_path)
    try:
        rows = con.execute("SELECT kind, payload FROM agent_events WHERE stream_id='pubsub:test_channel'").fetchall()
        assert len(rows) == 1
        assert rows[0][0] == "pubsub.message"
    finally:
        con.close()


def test_features_coord_and_task_actions_include_new():
    """A4 & D1: features.py must declare all supported actions."""
    features = FeatureSet({
        "models": {"fast_code": "dummy"},
        "ollama": {"enabled": True},
        "hardware": {"profile": "high"},
        "features": {"tasks": True, "coord": True, "agent_os": True, "repo": True, "local_code_generation": True},
    })
    coord_acts = features.supported_coord_actions()
    assert "task_sync" in coord_acts
    assert "task_zombie_reap" in coord_acts
    assert "task_cleanup_worktree" in coord_acts

    repo_acts = features.supported_repo_actions()
    assert "reachability_dead_code" in repo_acts
    assert "mutation_test" in repo_acts
    assert "type_stubs" in repo_acts
    assert "skeletonize" in repo_acts

    task_acts = features.supported_task_actions()
    assert "complete_code" in task_acts


def test_memory_cascade_delete_and_compact_linking(tmp_path: Path):
    """B1: delete() and reap_expired() must cascade clean agent_entity_relations."""
    db_path = tmp_path / "state.sqlite3"
    state_store = AgentStateStore(db_path=db_path)
    store = MemoryStore(state_store=state_store)

    # Record two memory items with relations
    rec1 = store.record(MemoryRecord.create(
        kind=MemoryKind.DECISION,
        scope=AgentScope.SESSION,
        scope_id="session-cascade",
        key="key1",
        value="val1",
        provenance={"root": str(tmp_path), "repository_id": "repo-enhancements"},
    ))
    rec2 = store.record(MemoryRecord.create(
        kind=MemoryKind.DECISION,
        scope=AgentScope.SESSION,
        scope_id="session-cascade",
        key="key2",
        value="val2",
        provenance={"root": str(tmp_path), "repository_id": "repo-enhancements"},
    ))
    store.record_relation(rec1.record_id, "relates_to", rec2.record_id, root=str(tmp_path), repository_id="repo-enhancements")

    # Check relation exists
    relations = store.find_relations(source_entity=rec1.record_id, root=str(tmp_path), repository_id="repo-enhancements")
    assert len(relations) >= 1

    # Delete rec1 -> relation must be cleaned
    deleted = store.delete(
        rec1.record_id,
        scope=AgentScope.SESSION,
        scope_id="session-cascade",
    )
    assert deleted is True
    relations_after = store.find_relations(source_entity=rec1.record_id, root=str(tmp_path), repository_id="repo-enhancements")
    assert len(relations_after) == 0


def test_task_completion_gate_checks_receipt_freshness(tmp_path: Path):
    """B2: Task completion must reject expired verification receipts."""
    db_path = tmp_path / "state.sqlite3"
    state_store = AgentStateStore(db_path=db_path)
    task_store = TaskStore(state_store=state_store)
    import subprocess
    from tests.revision_support import GitHeadRevisionReader
    from agent_fixture_support import bootstrap_project
    from local_ai_hub.project_identity import persist_git_project_id
    from local_ai_hub.artifacts import ArtifactStore
    repo = tmp_path / "repo"
    repo.mkdir()
    for command in (
        ["git", "init", "--quiet"],
        ["git", "config", "user.name", "Test"],
        ["git", "config", "user.email", "test@example.invalid"],
        ["git", "commit", "--quiet", "--allow-empty", "-m", "seed"],
    ):
        subprocess.run(command, cwd=repo, check=True)
    project_id = "00000000-0000-0000-0000-000000000022"
    persist_git_project_id(repo, project_id)
    bootstrap_project(repo, project_id)
    task_store.repo_state = GitHeadRevisionReader()
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verif_store = VerificationStore(state_store=state_store, task_store=task_store, artifact_store=artifacts)

    contract = GoalContract(
        goal="Pass tests",
        acceptance_criteria=("all_passed",),
        slo_profile={"verified_execution": {"version": 1, "units": {
            "all_passed": {"evidence_type": "source_review"},
        }}},
    )
    context = ScopeContext(task_id="test")
    task = task_store.create(contract=contract, context=context, repo_root=str(repo))
    task_store.transition(task.task_id, TaskStatus.ACTIVE, reason="start", actor="agent", idempotency_key="k1")
    task_store.transition(task.task_id, TaskStatus.VERIFYING, reason="verify", actor="agent", idempotency_key="k2")

    # Create an expired receipt (expires_at in past)
    revision = task_store.repo_state.fingerprint(str(repo))["fingerprint"]
    evidence = artifacts.put_json({
        "kind": "work_source_review", "passed": True, "task_id": task.task_id,
        "owner": "agent", "criteria": ["all_passed"],
        "repository_revision": revision, "mutation_generation": 0,
    }, kind="source_review")
    expired_rcpt = VerificationReceipt.create(
        task_id=task.task_id,
        criterion="all_passed",
        passed=True,
        evidence_id=evidence,
        owner="agent",
        repository_revision=revision,
        evidence_type="source_review",
        expires_at=time.time() - 100.0,
    )
    verif_store.record(expired_rcpt)
    task_store.add_verification_receipt(task.task_id, "all_passed", expired_rcpt.receipt_id)

    # Attempting to transition to COMPLETED must raise CompletionGateError due to stale receipt
    with pytest.raises(CompletionGateError) as excinfo:
        task_store.transition(task.task_id, TaskStatus.COMPLETED, reason="done", actor="agent", idempotency_key="k3")
    assert "expired" in str(excinfo.value).lower()


def test_lease_release_scoped_wait_cleanup(tmp_path: Path):
    """Releasing one actual-owner lease clears only its own wait paths."""
    leases = ScopeLeaseStore(state_dir=tmp_path)
    claim_a = leases.claim(owner="agent-a", root=str(tmp_path), paths=["file_a.py"], ttl_seconds=600)
    claim_b = leases.claim(owner="agent-b", root=str(tmp_path), paths=["file_b.py"], ttl_seconds=600)

    # Add wait records for both paths
    con = leases._connect()
    try:
        now = time.time()
        _, root_id = leases._root(str(tmp_path))
        con.execute("INSERT INTO lease_waits VALUES (?, ?, ?, ?, ?)", ("waiter1", "agent-a", root_id, "file_a.py", now))
        con.execute("INSERT INTO lease_waits VALUES (?, ?, ?, ?, ?)", ("waiter2", "agent-b", root_id, "file_b.py", now))
        con.commit()
    finally:
        con.close()

    # Release ONLY lease A
    leases.release(owner="agent-a", lease_id=claim_a["lease_id"])

    # Waiter for file_a.py is cleaned, but waiter for file_b.py must REMAIN
    con = leases._connect()
    try:
        rows = con.execute("SELECT requested_path FROM lease_waits WHERE blocked_by IN ('agent-a','agent-b')").fetchall()
        paths = [r[0] for r in rows]
        assert "file_a.py" not in paths
        assert "file_b.py" in paths
    finally:
        con.close()


def test_blackboard_in_compiled_context(tmp_path: Path):
    """ContextCompiler includes the blackboard for the requested checkout."""
    from local_ai_hub.agent_blackboard import scoped_board_id

    db_path = tmp_path / "state.sqlite3"
    state_store = AgentStateStore(db_path=db_path)
    state_store._ensure_schema()
    blackboard = BlackboardStore(db_path=db_path)
    compiler = ContextCompiler(state_store=state_store, blackboard=blackboard)

    board_id = scoped_board_id("task", tmp_path, "test_task")
    blackboard.update(board_id, "system_status", {"load": "normal", "healthy": True}, author="monitor")

    res = compiler.compile(ContextRequest(task_id="test_task", root=str(tmp_path)))
    element_sources = [el.source_kind for el in res.elements]
    assert "blackboard" in element_sources
    assert any("system_status" in el.content for el in res.elements)


def test_agent_scope_parse_and_contract_reject_aliases():
    contract = GoalContract(goal="Refactor parser").to_dict()
    for value in ("code", "project", "repo", "workspace", "user", "UNKNOWN_RANDOM"):
        with pytest.raises(ValueError):
            AgentScope.parse(value, default=AgentScope.TASK)
        invalid = {**contract, "scope": value}
        with pytest.raises(ValueError):
            GoalContract.from_dict(invalid)
    assert GoalContract.from_dict(contract).scope is AgentScope.TASK


def test_lease_claim_auto_resolves_absolute_paths(tmp_path: Path):
    """ScopeLeaseStore.claim seamlessly converts absolute paths within root to relative paths."""
    leases = ScopeLeaseStore(state_dir=tmp_path)
    file_path = tmp_path / "src" / "worker.py"
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text("# worker", encoding="utf-8")

    # Claiming with an absolute path must succeed and store relative path
    claim_res = leases.claim(owner="agent_worker", root=str(tmp_path), paths=[str(file_path)])
    assert claim_res["success"] is True
    assert claim_res["paths"] == ["src/worker.py"]

