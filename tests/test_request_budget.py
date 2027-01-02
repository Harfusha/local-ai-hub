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


@pytest.mark.parametrize("action", ["generate_tests", "continue_conversation"])
@pytest.mark.parametrize("enabled,limit,expected", [(True, 2, 3), (False, 2, 1),
                                                    ("false", 2, 1), (True, True, 1),
                                                    (True, "2", 1), (True, 16, 1)])
def test_automatic_budget_respects_shared_fallback_policy(action, enabled, limit, expected):
    config = {"hardware": {"profile": "high"},
              "resilience": {"model_fallback_enabled": enabled, "max_model_fallbacks": limit}}
    assert ExecutionBudget.from_request(config, action=action).limits["max_model_calls"] == expected


def test_async_budget_uses_shared_fallback_policy(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.async_jobs import AsyncJobManager, RequestBudget

    monkeypatch.setattr(RequestBudget, "create", lambda *args, **kwargs: kwargs)
    manager = SimpleNamespace(config={"resilience": {"model_fallback_enabled": False, "max_model_fallbacks": 4}},
                              max_attempts=1, wait_max_seconds=60)
    assert AsyncJobManager._new_request_budget(manager, "delegate", {})["fallback_calls"] == 1


@pytest.mark.parametrize("value", [True, False, -1, 1.5, "2", None, math.inf, math.nan, 10**1000])
def test_call_limit_rejects_noncanonical_values(value):
    with pytest.raises(ValueError):
        budget(max_model_calls=value)


@pytest.mark.parametrize("value", [True, False, 0, -1, "2", None, math.inf, math.nan])
def test_timeout_must_be_finite_positive_number(value):
    with pytest.raises(ValueError):
        budget(timeout_seconds=value)


@pytest.mark.parametrize("profile", [None, "cpu", "integrated", "low", "balanced", "medium", "high", "max"])
def test_automatic_budget_ignores_legacy_hardware_profile_and_obeys_operator_caps(profile):
    hardware = {} if profile is None else {"profile": profile}
    config = {"hardware": hardware, "server": {"request_timeout_seconds": 90},
              "execution_budget": {"limits": {"max_model_calls": 2}}}
    automatic = ExecutionBudget.from_request(config, {"delivery": "async", "latency_budget_ms": 600000})
    assert automatic.limits["timeout_seconds"] == 60
    assert automatic.limits["max_model_calls"] == 2
    explicit = ExecutionBudget.from_request(config, {"execution_budget": {"timeout_seconds": 60, "max_model_calls": 2}})
    assert explicit.limits["timeout_seconds"] == 60
    assert explicit.limits["max_model_calls"] == 2
    with pytest.raises(ValueError, match="server limit"):
        ExecutionBudget.from_request(config, {"execution_budget": {"timeout_seconds": 91}})
    with pytest.raises(ValueError, match="server limit"):
        ExecutionBudget.from_request(config, {"execution_budget": {"max_model_calls": 3}})


def test_requested_output_length_respects_operator_and_explicit_budget():
    config = {"hardware": {"profile": "cpu"}, "execution_budget": {"limits": {"max_output_tokens": 2048}}}
    assert ExecutionBudget.from_request(config).limits["max_output_tokens"] == 2048
    requested = ExecutionBudget.from_request(config, {"max_tokens": 1024})
    assert requested.limits["max_output_tokens"] == 1024
    requested.reserve("model", 100, 1024).complete()
    assert ExecutionBudget.from_request(config, {"max_tokens": 4096}).limits["max_output_tokens"] == 2048
    explicit = ExecutionBudget.from_request(config, {"max_tokens": 1024,
        "execution_budget": {"max_output_tokens": 64}})
    assert explicit.limits["max_output_tokens"] == 64


def test_default_input_budget_uses_operator_ceiling_not_profile_guess():
    config = {"hardware": {"profile": "cpu"},
              "execution_budget": {"limits": {"max_input_tokens_per_call": 4096}}}
    ledger = ExecutionBudget.from_request(config)
    assert ledger.limits["max_input_tokens_per_call"] == 4096
    ledger.reserve("local-model", 4096, 1).complete()
    with pytest.raises(BudgetExceededError, match="input_tokens_per_call"):
        ledger.reserve("local-model", 4097, 1)
    with pytest.raises(ValueError, match="server limit"):
        ExecutionBudget.from_request(config, {"execution_budget": {"max_input_tokens_per_call": 4097}})


def test_service_admission_preserves_requested_output_ceiling():
    from local_ai_hub.execution_admission import request_budgeted

    class Service:
        config = {"hardware": {"profile": "cpu"}, "_execution_manifest": {}}

        @request_budgeted
        def reason(self, args):
            ledger = current_execution_budget()
            ledger.reserve("local-model", 5000, args["max_tokens"]).complete()
            return {"success": True}

    result = Service().reason({"max_tokens": 1024, "execution_budget": {}})
    assert result["success"] is True
    assert result["execution_budget"]["limits"]["max_output_tokens"] == 1024
    assert result["execution_budget"]["usage"]["output_tokens"] == 1024
    assert result["execution_budget"]["usage"]["input_tokens"] == 5000
    limited = Service().reason({"max_tokens": 1024, "execution_budget": {"max_input_tokens_per_call": 2048}})
    assert limited["budget_reason"] == "input_tokens_per_call"


def test_default_reason_and_review_outputs_are_not_truncated_by_cpu_profile():
    config = {"hardware": {"profile": "cpu"}}
    for action, expected in (("delegate", 4096), ("reason", 4096),
                             ("review", 8192), ("second_opinion", 4096), ("vision", 1200)):
        ledger = ExecutionBudget.from_request(config, action=action)
        ledger.reserve("local-model", 100, expected).complete()
        assert ledger.snapshot()["usage"]["output_tokens"] == expected
        limited = ExecutionBudget.from_request(config, {"execution_budget": {"max_output_tokens": 64}}, action=action)
        with pytest.raises(BudgetExceededError, match="output_tokens"):
            limited.reserve("local-model", 100, expected)


def test_vision_cold_load_uses_server_deadline_and_explicit_limit_wins():
    config = {"hardware": {"profile": "cpu"}, "server": {"request_timeout_seconds": 90}}
    assert ExecutionBudget.from_request(config, action="vision").limits["timeout_seconds"] == 90
    explicit = ExecutionBudget.from_request(
        config, {"execution_budget": {"timeout_seconds": 10}}, action="vision",
    )
    assert explicit.limits["timeout_seconds"] == 10


def test_text_workflow_explicit_budget_allows_fallback_without_starting_one():
    config = {"hardware": {"profile": "cpu"}, "server": {"request_timeout_seconds": 90}}
    ledger = ExecutionBudget.from_request(config, {"execution_budget": {
        "max_model_calls": 2, "max_output_tokens": 8192, "max_retries": 1, "max_model_switches": 1,
    }}, action="reason")
    assert ledger.limits["timeout_seconds"] == 90
    assert ledger.snapshot()["usage"]["model_calls"] == 0
    ledger.reserve("first", 100, 4096).complete()
    ledger.reserve("second", 100, 4096, retry=True).complete()
    with pytest.raises(BudgetExceededError):
        ledger.reserve("third", 100, 4096, retry=True)
    explicit = ExecutionBudget.from_request(
        config, {"execution_budget": {"max_model_calls": 1}}, action="reason",
    )
    explicit.reserve("first", 100, 4096).complete()
    with pytest.raises(BudgetExceededError):
        explicit.reserve("second", 100, 4096, retry=True)


def test_synchronous_fallback_allowance_does_not_expand_durable_attempts():
    config = {"hardware": {"profile": "cpu"}, "resilience": {"max_model_fallbacks": 1}}
    synchronous = ExecutionBudget.from_request(config, action="reason")
    durable = ExecutionBudget.from_request(config, action="reason", durable=True)
    assert synchronous.limits["max_model_calls"] == 2
    assert durable.limits["max_model_calls"] == 1
    synchronous.reserve("first", 100, 4096).complete()
    synchronous.reserve("second", 100, 4096, retry=True).complete()
    with pytest.raises(BudgetExceededError):
        synchronous.reserve("third", 100, 4096, retry=True)


def test_mcp_zero_output_sentinel_uses_workflow_default():
    config = {"hardware": {"profile": "cpu"}, "resilience": {"max_model_fallbacks": 1}}
    omitted = ExecutionBudget.from_request(config, action="delegate")
    sentinel = ExecutionBudget.from_request(config, {"max_tokens": 0}, action="delegate")
    assert sentinel.limits == omitted.limits
    sentinel.reserve("model", 100, 4096).complete()


def test_rooted_profile_budget_covers_configured_tool_steps():
    config = {"hardware": {"profile": "cpu"}, "server": {"request_timeout_seconds": 90},
              "local_tools": {"max_steps": 3},
              "ollama_subagents": {"profiles": {"critic": {"max_steps": 3, "max_tokens": 8192}}}}
    ledger = ExecutionBudget.from_request(config, {"profile": "critic", "root": "fixture", "max_tokens": 0},
                                          action="delegate")
    assert ledger.limits["timeout_seconds"] == 90
    assert ledger.limits["max_model_calls"] == 3
    for _ in range(3):
        ledger.reserve("model", 100, 8192).complete()
    with pytest.raises(BudgetExceededError):
        ledger.reserve("model", 100, 8192)
    explicit = ExecutionBudget.from_request(config, {"profile": "critic", "root": "fixture",
        "execution_budget": {"max_model_calls": 1}}, action="delegate")
    assert explicit.limits["max_model_calls"] == 1


def test_direct_generation_admission_accepts_positional_output_ceiling():
    from local_ai_hub.execution_admission import request_budgeted

    class Service:
        config = {"hardware": {"profile": "cpu"}, "_execution_manifest": {}}

        @request_budgeted
        def generate(self, model, prompt, max_tokens, execution_budget=None):
            current_execution_budget().reserve(model, 100, max_tokens).complete()
            return {"success": True}

    result = Service().generate("local-model", "fixture", 1024, execution_budget={})
    assert result["success"] is True
    assert result["execution_budget"]["usage"]["output_tokens"] == 1024


def test_review_diff_admission_allows_bounded_segment_workflow():
    from local_ai_hub.execution_admission import request_budgeted

    class Service:
        config = {"hardware": {"profile": "cpu"}, "_execution_manifest": {},
                  "execution_budget": {"limits": {"max_model_calls": 4}}}

        @request_budgeted
        def review_diff(self, args):
            ledger = current_execution_budget()
            for _ in range(3):
                ledger.reserve("local-model", 3000, 1000).complete()
            return {"success": True}

    result = Service().review_diff({"max_tokens": 1000, "execution_budget": {}})
    assert result["success"] is True
    assert result["execution_budget"]["limits"]["max_model_calls"] == 4
    assert result["execution_budget"]["usage"]["model_calls"] == 3
    limited = Service().review_diff({"max_tokens": 1000, "execution_budget": {"max_model_calls": 1}})
    assert limited["error_code"] == "execution_budget_exceeded"


def test_review_budget_includes_explicit_consensus_and_async_segments():
    config = {"hardware": {"profile": "cpu"}, "review": {"max_async_chunks": 16}}
    sync = ExecutionBudget.from_request(config, {"consensus": True}, action="review_diff")
    asynchronous = ExecutionBudget.from_request(
        config, {"consensus": True, "_async_job": True}, action="review_diff",
    )
    assert sync.limits["max_model_calls"] == 26
    assert asynchronous.limits["max_model_calls"] == 50
    assert asynchronous.limits["max_retries"] == 49
    assert asynchronous.limits["max_output_tokens"] == 50 * 1800
    capped = ExecutionBudget.from_request(
        {**config, "execution_budget": {"limits": {"max_model_calls": 12}}},
        {"consensus": True, "_async_job": True}, action="review_diff",
    )
    assert capped.limits["max_model_calls"] == 12
    assert sync.limits["timeout_seconds"] == 300


def test_effective_detected_profile_and_fractional_timeout_are_honored():
    ledger = ExecutionBudget.from_request({"hardware": {"profile": "auto"}, "_hardware": {"profile": "high"}})
    assert ledger.limits["max_model_calls"] == 3
    assert budget(timeout_seconds=0.25).limits["timeout_seconds"] == 0.25


def test_rag_index_has_separate_bounded_bulk_auxiliary_budget():
    config = {"hardware": {"profile": "high"}, "server": {"request_timeout_seconds": 300},
              "execution_budget": {"limits": {"max_auxiliary_calls": 64, "max_auxiliary_input_tokens": 262144}}}
    index = ExecutionBudget.from_request(config, action="rag_index")
    interactive = ExecutionBudget.from_request(config)
    assert index.limits["max_auxiliary_calls"] == 8192
    assert index.limits["max_auxiliary_input_tokens"] == 134217728
    assert interactive.limits["max_auxiliary_calls"] == 8
    assert index.limits["timeout_seconds"] == 3600
    assert interactive.limits["timeout_seconds"] <= 300
    config["async_jobs"] = {"rag_index_max_auxiliary_calls": 12, "rag_index_max_auxiliary_input_tokens": 1000}
    limited = ExecutionBudget.from_request(config, action="rag_index")
    assert limited.limits["max_auxiliary_calls"] == 12
    with pytest.raises(ValueError, match="server limit"):
        ExecutionBudget.from_request(config, {"execution_budget": {"max_auxiliary_calls": 13}}, action="rag_index")
    config["async_jobs"]["rag_index_timeout_seconds"] = 1800
    assert ExecutionBudget.from_request(config, {"execution_budget": {"timeout_seconds": 600}},
                                        action="rag_index").limits["timeout_seconds"] == 600
    config["async_jobs"]["rag_index_timeout_seconds"] = 14401
    with pytest.raises(ValueError, match="14400"):
        ExecutionBudget.from_request(config, action="rag_index")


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


def test_absent_optional_budget_matches_omitted_budget():
    from local_ai_hub.request_budget import ExecutionBudget

    assert ExecutionBudget.from_request({}, {"execution_budget": None}).limits == ExecutionBudget.from_request({}).limits
    with pytest.raises(ValueError, match="execution_budget must be an object"):
        ExecutionBudget.from_request({}, {"execution_budget": []})


def test_task_benchmark_budget_covers_distinct_configured_models():
    config = {"hardware": {"profile": "cpu"},
              "models": {"fast_code": "a", "heavy_code": "b",
                         "reasoning": "c", "general": "d"}}
    config["server"] = {"request_timeout_seconds": 123}
    budget = ExecutionBudget.from_request(config, action="benchmark")
    assert budget.limits["timeout_seconds"] == 123
    for model in ("a", "b", "c", "d"):
        budget.reserve(model, 10, 8)
    assert budget.snapshot()["usage"]["model_calls"] == 4
    config["models"]["general"] = "a"
    assert ExecutionBudget.from_request(config, action="benchmark").limits["max_model_calls"] == 3
    config["execution_budget"] = {"limits": {"max_model_calls": 2}}
    assert ExecutionBudget.from_request(config, action="benchmark").limits["max_model_calls"] == 2

def test_batch_budget_covers_all_bounded_items_and_keeps_operator_caps():
    config = {"hardware": {"profile": "cpu"}, "resilience": {"max_model_fallbacks": 2}}
    payload = {"tasks": [{"task": "independent", "max_tokens": 4096} for _ in range(16)]}
    ledger = ExecutionBudget.from_request(config, payload, action="batch_delegate")
    assert ledger.limits["max_model_calls"] == 48
    assert ledger.limits["max_output_tokens"] == 48 * 4096
    assert ledger.limits["max_retries"] == 47
    capped = ExecutionBudget.from_request(
        {**config, "execution_budget": {"limits": {"max_model_calls": 5}}},
        payload, action="batch_delegate",
    )
    assert capped.limits["max_model_calls"] == 5

def test_compression_budget_covers_long_map_reduce_with_explicit_cap():
    config = {"token_saving": {"compression_chunk_tokens": 4800}}
    payload = {"text": "word " * 200000, "target_tokens": 900}
    ledger = ExecutionBudget.from_request(config, payload, action="compress")
    assert ledger.limits["max_model_calls"] > 32
    assert ledger.limits["max_retries"] == ledger.limits["max_model_calls"] - 1
    capped = ExecutionBudget.from_request(
        {**config, "execution_budget": {"limits": {"max_model_calls": 4}}},
        payload, action="compress",
    )
    assert capped.limits["max_model_calls"] == 4


def test_solve_budget_covers_configured_pipeline_and_preserves_operator_limits():
    config = {"local_pipeline": {"worker_max_tokens": 12000},
              "local_tools": {"max_steps": 3}}
    ledger = ExecutionBudget.from_request(config, {"max_tokens": 4096}, action="solve_repo")
    assert ledger.limits["max_output_tokens"] > 32768
    assert ledger.limits["max_input_tokens"] == (
        ledger.limits["max_model_calls"] * ledger.limits["max_input_tokens_per_call"]
    )
    capped = ExecutionBudget.from_request(
        {**config, "execution_budget": {"limits": {"max_output_tokens": 1000, "max_input_tokens": 2000}}},
        {"max_tokens": 4096}, action="solve_repo",
    )
    assert capped.limits["max_output_tokens"] == 1000
    assert capped.limits["max_input_tokens"] == 2000


def test_narrowed_timeout_reaches_active_transport_deadline():
    from local_ai_hub.monotonic_deadline import current_deadline
    from local_ai_hub.request_budget import execution_budget_scope

    ledger = budget(timeout_seconds=60)
    with execution_budget_scope(ledger):
        transport_deadline = current_deadline()
        assert transport_deadline is not None
        original = transport_deadline.deadline
        ledger.narrow({"timeout_seconds": 1})
        assert transport_deadline.deadline < original
        assert transport_deadline.deadline == ledger.deadline.deadline
        shortened = transport_deadline.deadline
        ledger.narrow({"timeout_seconds": 30})
        assert transport_deadline.deadline == shortened
