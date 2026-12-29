"""Nested admission must retain the parent ledger and enforce stricter limits."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from local_ai_hub.execution_admission import request_budgeted
from local_ai_hub.monotonic_deadline import MonotonicDeadline
from local_ai_hub.request_budget import (
    BudgetExceededError,
    ExecutionBudget,
    ScopedExecutionBudget,
    current_execution_budget,
    execution_budget_scope,
)


class _Service:
    config = {}

    @request_budgeted
    def invoke(self, payload):
        ledger = current_execution_budget()
        ledger.reserve("fixture-model", 1, 1)
        return {"success": True, "budget_id": ledger.budget_id, "snapshot": ledger.snapshot()}

    @request_budgeted
    def failing(self, payload):
        current_execution_budget().reserve("fixture-model", 1, 1)
        raise RuntimeError("fixture failure")


def test_nested_request_tightens_shared_ledger_without_resetting_usage():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"max_model_calls": 3}})
    service = _Service()
    with execution_budget_scope(parent):
        assert service.invoke({})["budget_id"] == parent.budget_id
        nested = service.invoke({"execution_budget": {"max_model_calls": 1}})
        assert nested["success"] is True
        assert nested["budget_id"] == parent.budget_id
        assert nested["snapshot"]["usage"]["model_calls"] == 2
        assert parent.snapshot()["limits"]["max_model_calls"] == 3
        assert service.invoke({})["success"] is True


def test_scopes_charge_ancestors_and_refund_confirmed_usage():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"max_model_calls": 4}})
    parent.reserve("fixture-model", 1, 1)
    child = ScopedExecutionBudget(parent, {"max_model_calls": 2})
    grandchild = ScopedExecutionBudget(child, {"max_model_calls": 1})
    ticket = grandchild.reserve("fixture-model", 4, 4)
    ticket.complete(input_tokens=2, output_tokens=1, confirmed=True)
    ticket.complete(input_tokens=0, output_tokens=0, confirmed=True)
    with pytest.raises(BudgetExceededError):
        grandchild.reserve("fixture-model", 1, 1)
    child.reserve("fixture-model", 1, 1)
    with pytest.raises(BudgetExceededError):
        child.reserve("fixture-model", 1, 1)
    assert parent.snapshot()["usage"]["model_calls"] == 3
    assert parent.snapshot()["usage"]["input_tokens"] == 4


def test_qualified_native_scope_keeps_explicit_input_ceiling():
    parent = ExecutionBudget.from_request({"_explicit_execution_budget_limits": []}, {}, _ordinary_native_direct=True)
    child = ScopedExecutionBudget(parent, {"max_model_calls": 2})
    child.check_ordinary_native_input(100000, 131072)
    child.reserve("fixture-model", 100000, 1, _qualified_ordinary_native_context=131072)
    assert parent.snapshot()["usage"]["input_tokens"] == 100000

    limited = ScopedExecutionBudget(parent, {"max_input_tokens": 10})
    with pytest.raises(BudgetExceededError):
        limited.check_ordinary_native_input(11, 131072)
    with pytest.raises(BudgetExceededError):
        limited.reserve("fixture-model", 11, 1, _qualified_ordinary_native_context=131072)


def test_async_child_reservation_charges_scopes_and_rolls_back_on_failure():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"max_model_calls": 4}})
    child = ScopedExecutionBudget(parent, {"max_model_calls": 2})
    nested = ScopedExecutionBudget(child, {"max_model_calls": 1})
    limits = {**parent.limits, "max_model_calls": 1, "max_model_switches": 0,
              "max_input_tokens": 0, "max_output_tokens": 0, "max_input_tokens_per_call": 0,
              "max_auxiliary_calls": 0, "max_auxiliary_input_tokens": 0, "max_retries": 0}
    with pytest.raises(RuntimeError, match="handoff failed"):
        with nested.reserve_child(limits):
            raise RuntimeError("handoff failed")
    assert parent.snapshot()["usage"]["model_calls"] == 0
    assert nested.snapshot()["scope_usage"]["model_calls"] == 0
    assert child.snapshot()["scope_usage"]["model_calls"] == 0

    with nested.reserve_child(limits) as independent:
        assert independent.limits["max_model_calls"] == 1
    assert parent.snapshot()["usage"]["model_calls"] == 1
    assert child.snapshot()["scope_usage"]["model_calls"] == 1
    with pytest.raises(BudgetExceededError):
        nested.reserve("fixture-model", 1, 1)
    child.reserve("fixture-model", 1, 1)
    with pytest.raises(BudgetExceededError):
        child.reserve("fixture-model", 1, 1)


def test_compute_clone_inherits_scoped_per_call_limit():
    parent = ExecutionBudget.from_request({}, {})
    scoped = ScopedExecutionBudget(parent, {"max_input_tokens_per_call": 32})
    clone = scoped.clone_for_compute()
    assert clone.limits["max_input_tokens_per_call"] == 32
    with pytest.raises(BudgetExceededError):
        clone.reserve("fixture-model", 100, 0)


def test_async_child_inherits_scoped_per_call_limit():
    parent = ExecutionBudget.from_request({}, {})
    scoped = ScopedExecutionBudget(parent, {"max_input_tokens_per_call": 32})
    limits = {**parent.limits, "max_input_tokens_per_call": 1024, "max_input_tokens": 1024}
    with scoped.reserve_child(limits) as child:
        assert child.limits["max_input_tokens_per_call"] == 32
        with pytest.raises(BudgetExceededError):
            child.reserve("fixture-model", 100, 0)


def test_scoped_compute_clone_uses_scope_and_parent_remainders():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"max_model_calls": 4}})
    parent.reserve("fixture-model", 1, 1)
    child = ScopedExecutionBudget(parent, {"max_model_calls": 2})
    child.reserve("fixture-model", 1, 1)
    clone = child.clone_for_compute()
    assert clone.limits["max_model_calls"] == 1
    assert clone.deadline.deadline <= child.deadline.deadline
    assert clone.budget_id != parent.budget_id


def test_sibling_scopes_charge_only_their_own_retry_and_auxiliary_work():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {
        "max_model_calls": 4, "max_retries": 2, "max_auxiliary_calls": 4,
        "max_auxiliary_input_tokens": 100,
    }})
    first = ScopedExecutionBudget(parent, {"max_retries": 1, "max_auxiliary_calls": 1})
    second = ScopedExecutionBudget(parent, {"max_retries": 1, "max_auxiliary_calls": 1})
    first.reserve("fixture-model", 1, 1, retry=True)
    second.reserve("fixture-model", 1, 1, retry=True)
    with pytest.raises(BudgetExceededError):
        first.reserve("fixture-model", 1, 1, retry=True)
    tickets = first.reserve_auxiliary_batches("embed", [2], kind="embedding", shared_work_id="one")
    tickets[0].complete(input_tokens=1, confirmed=True)
    second.reserve_auxiliary_batches("embed", [3], kind="embedding", shared_work_id="two")
    with pytest.raises(BudgetExceededError):
        first.reserve_auxiliary_batches("embed", [1], kind="embedding", shared_work_id="three")
    usage = parent.snapshot()["usage"]
    assert usage["retries"] == 2
    assert usage["auxiliary_calls"] == 2
    assert usage["auxiliary_input_tokens"] == 4


def test_nested_request_cannot_widen_parent_or_bypass_validation():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"max_model_calls": 2}})
    with execution_budget_scope(parent):
        service = _Service()
        assert service.invoke({"execution_budget": {"max_model_calls": 10}})["success"] is True
        assert parent.snapshot()["limits"]["max_model_calls"] == 2
        rejected = service.invoke({"execution_budget": {"max_model_calls": -1}})
        assert rejected["error_code"] == "invalid_execution_budget"
        assert parent.snapshot()["usage"]["model_calls"] == 1


def test_nested_request_shortens_shared_deadline():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"timeout_seconds": 60}})
    with execution_budget_scope(parent):
        before = parent.snapshot()
        result = _Service().invoke({"execution_budget": {"timeout_seconds": 5}})
        assert result["success"] is True
        assert 0 < result["snapshot"]["remaining_seconds"] <= 5
        assert result["snapshot"]["expires_at"] <= before["expires_at"]
        assert parent.snapshot()["limits"]["timeout_seconds"] == 60
        assert parent.expires_at == before["expires_at"]


def test_nested_exception_retains_usage_without_changing_parent_policy():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"max_model_calls": 3}})
    service = _Service()
    with execution_budget_scope(parent):
        with pytest.raises(RuntimeError, match="fixture failure"):
            service.failing({"execution_budget": {"max_model_calls": 1}})
        assert current_execution_budget() is parent
        assert parent.snapshot()["usage"]["model_calls"] == 1
        assert parent.limits["max_model_calls"] == 3
        assert service.invoke({})["success"] is True
        assert parent.snapshot()["usage"]["model_calls"] == 2


def test_concurrent_sibling_scopes_share_usage_and_keep_separate_limits():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"max_model_calls": 3}})
    narrow = ScopedExecutionBudget(parent, {"max_model_calls": 1})
    wide = ScopedExecutionBudget(parent, {"max_model_calls": 3})
    first_reserved, second_reserved = Event(), Event()

    def first():
        narrow.reserve("fixture-model", 1, 1)
        first_reserved.set()
        assert second_reserved.wait(5)
        with pytest.raises(BudgetExceededError):
            narrow.reserve("fixture-model", 1, 1)

    def second():
        assert first_reserved.wait(5)
        wide.reserve("fixture-model", 1, 1)
        second_reserved.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(first), pool.submit(second)]
        for future in futures:
            future.result(timeout=10)
    assert parent.snapshot()["usage"]["model_calls"] == 2
    assert parent.limits["max_model_calls"] == 3
    parent.narrow({"max_model_calls": 2})
    with pytest.raises(BudgetExceededError):
        wide.reserve("fixture-model", 1, 1)


def test_nested_deadlines_are_bounded_and_do_not_expire_the_parent():
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"timeout_seconds": 60}})
    child = ScopedExecutionBudget(parent, {"timeout_seconds": 20})
    grandchild = ScopedExecutionBudget(child, {"timeout_seconds": 5})
    assert grandchild.deadline.deadline <= child.deadline.deadline <= parent.deadline.deadline
    assert grandchild.expires_at <= child.expires_at <= parent.expires_at
    grandchild.deadline.shorten_to(MonotonicDeadline.from_timeout(0))
    with pytest.raises(BudgetExceededError):
        grandchild.check()
    child.check()
    parent.check()
    parent.deadline.shorten_to(MonotonicDeadline.from_timeout(0))
    assert child.deadline.is_expired
    assert child.deadline.remaining_seconds == 0
    with pytest.raises(BudgetExceededError):
        child.check()


def test_nested_timeout_includes_admission_elapsed_time(monkeypatch):
    import time
    from types import SimpleNamespace
    from local_ai_hub import execution_admission

    # Simulate time already spent between entering the wrapper and creating
    # the scoped view, without relying on scheduler timing or sleeps.
    monkeypatch.setattr(execution_admission, "time", SimpleNamespace(
        monotonic=lambda: time.monotonic() - 0.25,
        time=lambda: time.time() - 0.25,
    ))
    parent = ExecutionBudget.from_request({}, {"execution_budget": {"timeout_seconds": 60}})
    with execution_budget_scope(parent):
        result = _Service().invoke({"execution_budget": {"timeout_seconds": 5}})
    assert result["success"] is True
    assert 0 < result["snapshot"]["remaining_seconds"] <= 4.75
    assert parent.deadline.remaining_seconds > 5

