"""Verify checkpoint advice from persisted task state through the completion gate."""
import pytest

from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskCheckpoint, TaskStatus
from test_agent_verification import _test_contract, receipt_for, stores  # noqa: F401


@pytest.mark.parametrize(("steps", "expected"), [
    ("AAAA", "repeated_checkpoint_pattern"),
    ("ABAAAA", "repeated_checkpoint_pattern"),
    ("ABAB", "checkpoint_cycle"),
    ("ABCABC", "checkpoint_cycle"),
    ("ABCDABCD", "checkpoint_cycle"),
])
def test_persisted_checkpoint_advice_distinguishes_stalls_and_cycles(stores, steps, expected):
    tasks, verifier = stores
    task = tasks.create(
        _test_contract(goal="Verify checkpoint progression", acceptance_criteria=("review",)),
        ScopeContext(task_id="checkpoint-pattern"), task_id="checkpoint-pattern",
    )
    tasks.transition(task.task_id, TaskStatus.ACTIVE, reason="Begin review",
                     actor="agent", idempotency_key="start")
    for action in steps:
        tasks.checkpoint(task.task_id, TaskCheckpoint(phase="review", next_action=action))
    result = verifier.completion(task.task_id)
    assert not result.complete
    progress = result.execution["progress"]
    assert progress["status"] == expected
    if expected == "repeated_checkpoint_pattern":
        assert "repeated_checkpoint_cycle" not in progress
        assert "alternating" not in progress["recommended_action"]
    else:
        assert progress["repeated_checkpoint_cycle"] == len(steps)


def test_accepted_receipt_splits_identical_checkpoint_cycles(stores):
    tasks, verifier = stores
    task_id = "checkpoint-evidence"
    tasks.create(
        _test_contract(goal="Verify independent reviews", acceptance_criteria=("review", "audit")),
        ScopeContext(task_id=task_id), task_id=task_id,
    )
    tasks.transition(task_id, TaskStatus.ACTIVE, reason="Begin review",
                     actor="agent", idempotency_key="start")

    def repeat_pair():
        for action in ("inspect", "compare"):
            tasks.checkpoint(task_id, TaskCheckpoint(phase="review", next_action=action))

    repeat_pair()
    repeat_pair()
    before = verifier.completion(task_id)
    assert before.execution["progress"]["status"] == "checkpoint_cycle"
    assert before.execution["progress"]["repeated_checkpoint_cycle"] == 4

    verifier.record(receipt_for(task_id, "review", artifact_store=verifier.artifact_store))
    accepted = verifier.completion(task_id)
    assert accepted.satisfied_criteria == ("review",)
    assert not accepted.complete
    assert "repeated_checkpoint_cycle" not in accepted.execution["progress"]

    repeat_pair()
    restarted = verifier.completion(task_id).execution["progress"]
    assert restarted["status"] == "recent_or_not_active"
    assert restarted["repeated_checkpoints"] == 1
    assert "repeated_checkpoint_cycle" not in restarted

    repeat_pair()
    stalled = verifier.completion(task_id).execution["progress"]
    assert stalled["status"] == "checkpoint_cycle"
    assert stalled["repeated_checkpoint_cycle"] == 4
