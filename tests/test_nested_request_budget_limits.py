from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Barrier
import time

from local_ai_hub.execution_admission import request_budgeted
from local_ai_hub.request_budget import current_execution_budget


class NestedBudgetService:
    config = {"hardware": {"profile": "high"}}

    @request_budgeted
    def outer(self, args):
        parent = current_execution_budget()
        assert parent is not None
        before = parent.snapshot()
        inner = self.inner({"execution_budget": {"max_retries": 0, "timeout_seconds": 1}})
        finished = time.time()
        return before, inner, parent.snapshot(), finished

    @request_budgeted
    def inner(self, args):
        budget = current_execution_budget()
        assert budget is not None
        before = budget.snapshot()
        budget.reserve("test-model", 1, 1)
        return before, budget.snapshot()


def test_nested_explicit_limits_narrow_shared_parent_budget():
    before, (inner_before, inner_after), after, finished = NestedBudgetService().outer(
        {"execution_budget": {"max_retries": 3, "timeout_seconds": 30}}
    )
    assert before["limits"]["max_retries"] == 3
    assert before["limits"]["timeout_seconds"] == 30
    assert inner_before["limits"]["max_retries"] == 0
    assert inner_before["limits"]["timeout_seconds"] <= 1
    assert inner_before["expires_at"] <= finished + 1
    assert inner_before["budget_id"] == inner_after["budget_id"] == before["budget_id"] == after["budget_id"]
    assert inner_after["usage"]["model_calls"] == inner_before["usage"]["model_calls"] + 1
    assert after["usage"]["model_calls"] == before["usage"]["model_calls"] + 1
    assert after["limits"] == before["limits"]


class ConcurrentBudgetService:
    config = {"hardware": {"profile": "high"}}

    @request_budgeted
    def outer(self, args):
        parent = current_execution_budget()
        assert parent is not None
        before = parent.snapshot()
        barrier = Barrier(2, timeout=5)

        def run_child(retries, seconds):
            return self.inner({"execution_budget": {
                "max_retries": retries, "timeout_seconds": seconds,
            }}, barrier)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(copy_context().run, run_child, 0, 10),
                pool.submit(copy_context().run, run_child, 1, 20),
            ]
            children = [future.result(timeout=10) for future in futures]
        return before, children, parent.snapshot()

    @request_budgeted
    def inner(self, args, barrier):
        budget = current_execution_budget()
        assert budget is not None
        barrier.wait()
        snapshot = budget.snapshot()
        budget.reserve("test-model", 1, 1)
        barrier.wait()
        return snapshot


def test_concurrent_nested_limits_are_independent_and_share_parent_usage():
    before, (short, long), after = ConcurrentBudgetService().outer(
        {"execution_budget": {"max_retries": 3, "timeout_seconds": 30}}
    )
    assert short["limits"]["max_retries"] == 0
    assert long["limits"]["max_retries"] == 1
    assert short["limits"]["timeout_seconds"] == 10
    assert long["limits"]["timeout_seconds"] == 20
    assert short["expires_at"] < long["expires_at"] <= before["expires_at"]
    assert short["budget_id"] == long["budget_id"] == before["budget_id"] == after["budget_id"]
    assert after["limits"] == before["limits"]
    assert after["usage"]["model_calls"] == before["usage"]["model_calls"] + 2
