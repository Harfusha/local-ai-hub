from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import math
import threading
import time

import pytest

from local_ai_hub.monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope
from local_ai_hub.request_budget import (
    BudgetExceededError, ExecutionBudget, current_execution_budget, execution_budget_scope,
)


def budget(**limits):
    return ExecutionBudget.from_request(
        {"hardware": {"profile": "high"}, "server": {"request_timeout_seconds": 300}},
        {"execution_budget": limits},
    )


@pytest.mark.parametrize("value", [True, False, -1, 1.5, "2", None, math.inf, math.nan, 10**1000])
def test_call_limit_rejects_noncanonical_values(value):
    with pytest.raises(ValueError):
        budget(max_model_calls=value)


@pytest.mark.parametrize("value", [True, False, 0, -1, "2", None, math.inf, math.nan])
def test_timeout_must_be_finite_positive_number(value):
    with pytest.raises(ValueError):
        budget(timeout_seconds=value)


def test_configured_limits_bound_explicit_long_job_without_async_implicit_upgrade():
    config = {"hardware": {"profile": "cpu"}, "server": {"request_timeout_seconds": 90},
              "execution_budget": {"limits": {"max_model_calls": 2}}}
    automatic = ExecutionBudget.from_request(config, {"delivery": "async", "latency_budget_ms": 600000})
    assert automatic.limits["timeout_seconds"] == 15
    assert automatic.limits["max_model_calls"] == 1
    explicit = ExecutionBudget.from_request(config, {"execution_budget": {"timeout_seconds": 60, "max_model_calls": 2}})
    assert explicit.limits["timeout_seconds"] == 60
    assert explicit.limits["max_model_calls"] == 2
    with pytest.raises(ValueError, match="server limit"):
        ExecutionBudget.from_request(config, {"execution_budget": {"timeout_seconds": 91}})
    with pytest.raises(ValueError, match="server limit"):
        ExecutionBudget.from_request(config, {"execution_budget": {"max_model_calls": 3}})


def test_effective_detected_profile_and_fractional_timeout_are_honored():
    ledger = ExecutionBudget.from_request({"hardware": {"profile": "auto"}, "_hardware": {"profile": "high"}})
    assert ledger.limits["max_model_calls"] == 3
    assert budget(timeout_seconds=0.25).limits["timeout_seconds"] == 0.25


def test_parallel_reservations_cannot_overspend_one_remaining_call():
    ledger = budget(max_model_calls=1)
    start = threading.Barrier(8)

    def run(_):
        start.wait()
        try:
            ledger.reserve("model-a", 50, 20)
            return True
        except BudgetExceededError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(run, range(8))) == 1
    assert ledger.snapshot()["usage"]["model_calls"] == 1


def test_unknown_attempt_does_not_refill_and_confirmed_completion_refunds_only_unused_tokens():
    ledger = budget(max_model_calls=2, max_input_tokens=100, max_output_tokens=40)
    ticket = ledger.reserve("model-a", 40, 20)
    ticket.complete(input_tokens=10, output_tokens=2, confirmed=False)
    assert ledger.snapshot()["usage"]["input_tokens"] == 40
    assert ledger.snapshot()["usage"]["output_tokens"] == 20
    second = ledger.reserve("model-a", 40, 20)
    second.complete(input_tokens=30, output_tokens=5, confirmed=True)
    second.complete(input_tokens=0, output_tokens=0, confirmed=True)
    usage = ledger.snapshot()["usage"]
    assert (usage["model_calls"], usage["input_tokens"], usage["output_tokens"]) == (2, 70, 25)
    with pytest.raises(BudgetExceededError, match="model_calls"):
        ledger.reserve("model-a", 1, 1)


def test_unconfirmed_overage_is_recorded_without_replacing_unknown_backend_outcome():
    ledger = budget(max_output_tokens=20)
    ticket = ledger.reserve("model-a", 5, 20)
    ticket.complete(output_tokens=21, confirmed=False)
    assert ledger.snapshot()["usage"]["output_tokens"] == 21
    with pytest.raises(BudgetExceededError, match="output_tokens"):
        ledger.check("next invocation")


def test_auxiliary_subscriber_reserves_whole_batch_plan_atomically():
    ledger = budget(max_auxiliary_calls=1)
    with pytest.raises(BudgetExceededError, match="auxiliary_calls"):
        ledger.reserve_auxiliary_batches("embed", [4, 5], kind="embedding", shared_work_id="work")
    assert ledger.snapshot()["usage"]["auxiliary_calls"] == 0
    tickets = ledger.reserve_auxiliary_batches("embed", [4], kind="embedding", shared_work_id="work")
    assert len(tickets) == 1 and tickets[0].physical is False
    assert ledger.snapshot()["usage"]["auxiliary_input_tokens"] == 4


def test_failed_attempt_known_excess_is_charged_and_blocks_further_work():
    ledger = budget(max_output_tokens=10)
    ticket = ledger.reserve("model-a", 10, 10)
    ticket.complete(output_tokens=11, confirmed=False)
    assert ledger.snapshot()["usage"]["output_tokens"] == 11
    with pytest.raises(BudgetExceededError, match="output_tokens"):
        ledger.check()


def test_retry_and_model_change_are_aggregate_and_auxiliary_is_separate():
    ledger = budget(max_retries=1, max_model_switches=1, max_auxiliary_calls=1)
    ledger.reserve("embed-a", 20, 0, kind="embedding")
    ledger.reserve("model-a", 20, 10)
    ledger.reserve("model-b", 20, 10, retry=True)
    with pytest.raises(BudgetExceededError, match="retries"):
        ledger.reserve("model-b", 20, 10, retry=True)
    with pytest.raises(BudgetExceededError, match="model_switches"):
        ledger.reserve("model-c", 20, 10)
    with pytest.raises(BudgetExceededError, match="auxiliary_calls"):
        ledger.reserve("embed-a", 20, 0, kind="embedding")


def test_snapshot_restores_spent_allowance_and_elapsed_absolute_deadline(monkeypatch):
    ledger = budget(timeout_seconds=30, max_model_calls=1)
    ledger.reserve("model-a", 25, 10)
    snapshot = ledger.snapshot()
    original_now = time.time()
    monkeypatch.setattr("local_ai_hub.request_budget.time.time", lambda: original_now + 20)
    restored = ExecutionBudget.from_snapshot(snapshot)
    assert restored.budget_id == ledger.budget_id
    assert 8 <= restored.deadline.remaining_seconds <= 11
    with pytest.raises(BudgetExceededError, match="model_calls"):
        restored.reserve("model-a", 1, 1)


def test_restart_after_clock_rollback_fails_closed(monkeypatch):
    ledger = budget()
    snapshot = ledger.snapshot()
    monkeypatch.setattr("local_ai_hub.request_budget.time.time", lambda: snapshot["recorded_at"] - 10)
    restored = ExecutionBudget.from_snapshot(snapshot)
    with pytest.raises(BudgetExceededError, match="deadline"):
        restored.check()


def test_cancelled_snapshot_and_nested_scope_cannot_replenish_parent():
    parent = budget(max_model_calls=1)
    child = budget(max_model_calls=10)
    with execution_budget_scope(parent):
        parent.reserve("model-a", 20, 10)
        with execution_budget_scope(child) as effective:
            assert current_execution_budget() is effective is parent
            assert current_deadline() is parent.deadline
            with pytest.raises(BudgetExceededError, match="model_calls"):
                effective.reserve("model-a", 20, 10)
    assert current_execution_budget() is None
    parent.cancel()
    with pytest.raises(BudgetExceededError, match="cancelled"):
        ExecutionBudget.from_snapshot(parent.snapshot()).check()


def test_independent_shared_compute_counts_physical_once_without_parent_cancellation():
    subscriber = budget(max_model_calls=1)
    physical = subscriber.clone_for_compute()
    logical = subscriber.reserve("model-a", 20, 10, physical=False, shared_work_id="shared-1")
    subscriber.cancel()
    with execution_budget_scope(physical, independent=True):
        attempt = physical.reserve("model-a", 20, 10, shared_work_id="shared-1")
        attempt.complete(input_tokens=20, output_tokens=5, confirmed=True)
    logical.complete(input_tokens=20, output_tokens=5, confirmed=True)
    assert subscriber.snapshot()["usage"]["physical_calls"] == 0
    assert subscriber.snapshot()["usage"]["shared_logical_calls"] == 1
    assert physical.snapshot()["usage"]["physical_calls"] == 1
    assert physical.deadline.deadline <= subscriber.deadline.deadline


def test_durable_reservation_failure_blocks_handoff_and_keeps_safe_state():
    ledger = budget()
    saved = ledger.snapshot()

    def unavailable(_snapshot):
        raise OSError("storage unavailable")

    restored = ExecutionBudget.from_snapshot(saved, persist=unavailable)
    with pytest.raises(OSError, match="storage unavailable"):
        restored.reserve("model-a", 20, 10)
    assert restored.snapshot()["usage"]["model_calls"] == 0


def test_supplied_budget_cannot_extend_existing_monotonic_deadline():
    deadline = MonotonicDeadline.from_timeout(2)
    with deadline_scope(deadline):
        ledger = budget(timeout_seconds=120)
    assert ledger.deadline.deadline == deadline.deadline


def test_cache_only_request_needs_no_allowance_and_narrowing_cannot_expand_limits():
    ledger = budget(max_model_calls=0, max_output_tokens=0)
    ledger.check("exact cache result")
    ledger.narrow({"max_model_calls": 10})
    assert ledger.limits["max_model_calls"] == 0
    with pytest.raises(BudgetExceededError):
        ledger.reserve("model-a", 1, 0)



def test_nested_child_inherits_parent_model_switch_budget():
    parent = budget(max_model_calls=2, max_model_switches=0)
    child_request = budget(max_model_calls=1)
    parent.reserve("model-a", 1, 1)

    with parent.reserve_child(child_request.limits) as child:
        with pytest.raises(BudgetExceededError, match="model_switches"):
            child.reserve("model-b", 1, 1)


def test_nested_child_can_spend_one_parent_model_switch():
    parent = budget(max_model_calls=2, max_model_switches=1)
    child_request = budget(max_model_calls=1)
    parent.reserve("model-a", 1, 1)

    with parent.reserve_child(child_request.limits) as child:
        child.reserve("model-b", 1, 1)

    assert parent.snapshot()["usage"]["model_switches"] == 1

def test_incomplete_or_forged_snapshot_never_gets_a_new_deadline():
    snapshot = budget().snapshot()
    del snapshot["expires_at"]
    with pytest.raises(ValueError):
        ExecutionBudget.from_snapshot(snapshot)
    snapshot = budget().snapshot()
    snapshot["usage"]["model_calls"] = True
    with pytest.raises(ValueError):
        ExecutionBudget.from_snapshot(snapshot)


def test_nested_child_reserves_only_remaining_parent_allowance_and_rolls_back_on_failed_handoff():
    parent = budget(max_model_calls=3, max_input_tokens=100, max_output_tokens=60)
    parent.reserve("model-a", 10, 5)
    before = parent.snapshot()["usage"]
    child_request = budget(max_model_calls=3, max_input_tokens=100, max_output_tokens=60)

    with pytest.raises(RuntimeError, match="handoff failed"):
        with parent.reserve_child(child_request.limits) as child:
            assert child.limits["max_model_calls"] == 2
            assert child.limits["max_input_tokens"] == 90
            assert child.limits["max_output_tokens"] == 55
            raise RuntimeError("handoff failed")
    assert parent.snapshot()["usage"] == before

    with parent.reserve_child(child_request.limits) as child:
        assert child.limits["max_model_calls"] == 2
    assert parent.snapshot()["usage"]["model_calls"] == 3
    assert parent.snapshot()["usage"]["input_tokens"] == 100
