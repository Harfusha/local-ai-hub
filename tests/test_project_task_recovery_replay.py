from types import SimpleNamespace

import pytest

from local_ai_hub import agent_task_core, agent_task_plan, project_identity
from local_ai_hub.agent_task_models import ConcurrentTaskUpdateError


def test_future_receipt_is_not_fresh():
    from dataclasses import replace
    from local_ai_hub.agent_verification import VerificationReceipt

    receipt = replace(VerificationReceipt.create(
        "task", "review", passed=True, evidence_id="evidence",
        evidence_type="source_review"), observed_at=10.0, expires_at=20.0)
    assert not receipt.is_fresh(9.0)
    assert receipt.is_fresh(10.0)
    assert receipt.is_fresh(20.0)
    assert not receipt.is_fresh(21.0)
    assert not replace(receipt, expires_at=None).is_fresh(9.0)


def test_conflicting_latest_receipts_at_same_time_fail_closed(monkeypatch):
    from dataclasses import replace
    from local_ai_hub import agent_verification as verification

    passed = replace(verification.VerificationReceipt.create(
        "task", "review", passed=True, evidence_id="evidence", owner="agent",
        evidence_type="source_review"), observed_at=10.0)
    failed = replace(passed, receipt_id="failed", passed=False)
    monkeypatch.setattr(verification, "_receipt_evidence_matches", lambda *args, **kwargs: True)
    for receipts in ((passed, failed), (failed, passed)):
        result = verification.evaluate_completion_receipts(
            "task", ("review",), receipts, owner="agent", now=11.0,
            required_evidence_types={"review": "source_review"})
        assert not result.complete
        assert "review:receipt_timestamp_ambiguous" in result.hard_blockers
    newer = replace(passed, receipt_id="newer", observed_at=12.0)
    result = verification.evaluate_completion_receipts(
        "task", ("review",), (passed, failed, newer), owner="agent", now=13.0,
        required_evidence_types={"review": "source_review"})
    assert result.complete


@pytest.mark.parametrize("clock_delta", [0.0, -1.0])
def test_receipt_projection_advances_revision_when_clock_stalls(tmp_path, monkeypatch, clock_delta):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import TaskStore
    from local_ai_hub import agent_task_lifecycle
    from tests.agent_fixture_support import task_contract

    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite"))
    task = store.create(task_contract(goal="Receipt revision"),
                        ScopeContext(repository_id="repo", task_id="task", session_id="session"),
                        task_id="task")
    monkeypatch.setattr(agent_task_lifecycle.time, "time", lambda: task.updated_at + clock_delta)
    updated = store.add_verification_receipt("task", "criterion", "receipt")
    assert updated.updated_at > task.updated_at
    assert store.get("task").updated_at == updated.updated_at


def test_noop_checkpoint_projection_rejects_concurrent_plan_edit(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from local_ai_hub import file_locks
    from local_ai_hub.repo_plan import agent_bridge, storage
    from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError

    pending = tmp_path / "pending.json"
    pending.write_text("pending", encoding="utf-8")
    fields = {"work_status": "active", "work_phase": "implementation",
              "next_action": "continue", "blocker": None}
    entry = {"event_id": "event", "next_task_digest": "next", "project_update": {}}
    record = {"version": 3, "task_id": "task", "root": "root", "plan_id": "plan",
              "plan_task_id": "pt", "baseline": fields.copy(), "entries": [entry]}
    latest = SimpleNamespace(task_id="task", status=SimpleNamespace(value="active"), owner="agent",
                             checkpoint=SimpleNamespace(phase="implementation", next_action="continue", blockers=[]))
    binding = SimpleNamespace(plan_id="plan", plan_task_id="pt", plan_rel_path="plan.json")
    revision = ["before"]
    fake_storage = SimpleNamespace(read_plan_file=lambda path: ({"tasks": {"pt": fields.copy()}}, revision[0]))
    monkeypatch.setattr(file_locks, "exclusive_file_update", lambda path: nullcontext())
    monkeypatch.setattr(agent_task_plan, "_task_scope_root", lambda task: "root")
    monkeypatch.setattr(agent_bridge, "TaskBindingManager", lambda root: SimpleNamespace(get_binding=lambda task: binding))
    monkeypatch.setattr(agent_bridge, "project_checkpoint_fields", lambda *args: None)
    monkeypatch.setattr(storage, "RepoPlanStorage", lambda root: fake_storage)
    sync = agent_task_plan.TaskPlanSyncMixin()
    monkeypatch.setattr(sync, "get", lambda task: latest, raising=False)
    monkeypatch.setattr(sync, "_read_plan_sync_intent", lambda path: record)
    monkeypatch.setattr(sync, "_committed_plan_intents", lambda value: [entry])
    monkeypatch.setattr(sync, "_plan_sync_task_digest", lambda task: "next")
    monkeypatch.setattr(sync, "_apply_project_task_update", lambda *args: revision.__setitem__(0, "after"))

    with pytest.raises(RepoPlanConflictError, match="plan changed"):
        sync._sync_plan_intents(latest, tmp_path / "lock", pending)
    assert pending.exists()


def test_published_task_recovery_acknowledges_after_source_changes(monkeypatch):
    before = {"task_id": "task", "status": "active", "contract": {}, "checkpoint": {}}
    after = {**before, "status": "completed"}
    intent = {
        "version": 1, "task_id": "task", "before_payload": before,
        "after_payload": after, "expected_before_revision": "old",
        "project_id": "project", "worktree_id": "tree", "source_snapshot_id": "old-source",
    }

    def unexpected(*args, **kwargs):
        pytest.fail("An already published update must not inspect source or write again")

    store = SimpleNamespace(
        get=lambda *a, **k: {"record": {"payload": after}, "revision": "new"},
        save=unexpected,
    )
    monkeypatch.setattr(agent_task_plan, "_project_task_write_scope_current", lambda *a: True)
    monkeypatch.setattr(agent_task_core, "_shared_project_task_store", lambda *a: store)
    monkeypatch.setattr(project_identity, "repository_snapshot_id", unexpected)
    agent_task_plan.TaskPlanSyncMixin()._apply_project_task_update("root", intent)

    store.get = lambda *a, **k: {"record": {"payload": before}, "revision": "old"}
    monkeypatch.setattr(project_identity, "repository_snapshot_id", lambda root: "changed")
    with pytest.raises(ConcurrentTaskUpdateError, match="repository scope changed"):
        agent_task_plan.TaskPlanSyncMixin()._apply_project_task_update("root", intent)

    store.get = lambda *a, **k: {"record": {"payload": after}, "revision": "new"}
    monkeypatch.setattr(agent_task_plan, "_project_task_write_scope_current", lambda *a: False)
    with pytest.raises(ConcurrentTaskUpdateError, match="repository identity changed"):
        agent_task_plan.TaskPlanSyncMixin()._apply_project_task_update("root", intent)
