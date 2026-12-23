from __future__ import annotations

import contextvars
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from local_ai_hub.cache import MemoryLRUCache, SharedComputation, SingleFlightCache, SingleFlightGroup
from local_ai_hub import cache as cache_module


def test_shared_callback_returning_cached_answer_is_not_a_physical_attempt():
    cache = SingleFlightCache(MemoryLRUCache())
    result, _, _ = _shared(cache, "key", lambda _work: {
        "success": True, "text": "reused", "_lah_cache_origin": "semantic",
        "physical_execution_budget": {"usage": {"physical_calls": 0}},
    })
    assert result["shared_work"]["physical_execution"] is False


@pytest.mark.parametrize(("observed", "expected"), [(None, None), (0, False), (1, True)])
def test_physical_execution_requires_observation(observed, expected):
    cache = SingleFlightCache(MemoryLRUCache())
    result, _, _ = _shared(cache, "key", lambda _work: {
        "success": True, "_lah_observed_attempts": observed,
        "physical_execution_budget": {"usage": {"physical_calls": 1}},
    })
    assert result["shared_work"]["physical_execution"] is expected


def test_stale_fallback_can_follow_a_physical_attempt():
    cache = SingleFlightCache(MemoryLRUCache())
    result, _, _ = _shared(cache, "key", lambda _work: {
        "success": True, "_lah_cache_origin": "stale", "_lah_observed_attempts": 1,
    })
    assert result["shared_work"]["physical_execution"] is True


def _wait_for(predicate, seconds=3.0):
    deadline = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("concurrent work did not reach the expected state")
        time.sleep(0.002)


def _shared(cache, key, compute, *, cancel=None, wait=3.0, work=3.0, share=True, on_subscribe=None):
    return cache.get_or_compute_shared(
        key, compute, work_timeout_seconds=work, subscriber_timeout_seconds=wait,
        cancel_event=cancel, share=share, on_subscribe=on_subscribe,
    )


def test_ten_subscribers_keep_one_execution_after_owner_cancel_and_waiter_deadline():
    cache = SingleFlightCache(MemoryLRUCache())
    started, release = threading.Event(), threading.Event()
    stops = [threading.Event() for _ in range(10)]
    physical = []

    def compute(work):
        physical.append(work)
        started.set()
        assert release.wait(3)
        assert not work.cancel_event.is_set()
        return {"success": True, "text": "bounded result", "source": {"digest": "exact"}}

    with ThreadPoolExecutor(max_workers=10) as pool:
        owner = pool.submit(_shared, cache, "same", compute, cancel=stops[0])
        try:
            assert started.wait(3)
            subscribers = [
                pool.submit(_shared, cache, "same", compute, cancel=stops[index],
                            wait=0.15 if index == 1 else 3.0)
                for index in range(1, 10)
            ]
            _wait_for(lambda: cache.coalesced_waiters == 9)
            stops[0].set()
            owner_result = owner.result(timeout=1)[0]
            assert owner_result["cancelled"] is True
            assert owner_result["shared_work"]["role"] == "owner"
            assert owner_result["shared_work"]["state"] == "running"
            expired = subscribers[0].result(timeout=1)[0]
            assert expired["timed_out"] is True
            assert expired["terminal"] is False and expired["retryable"] is False
            assert not physical[0].cancel_event.is_set()
        finally:
            release.set()
        results = [future.result(timeout=3) for future in subscribers[1:]]

    assert len(physical) == 1
    assert all(result[0]["success"] and not result[1] and result[2] for result in results)
    assert {result[0]["shared_work"]["work_id"] for result in results} == {physical[0].work_id}
    assert all(result[0]["shared_work"]["physical_execution"] is False for result in results)
    stats = cache.stats()["shared"]
    assert stats == {
        "inflight": 0, "draining": 0, "logical_calls": 10, "physical_computations": 1,
        "cancelled_subscribers": 1, "timed_out_subscribers": 1,
    }
    cached, hit, coalesced = _shared(cache, "same", lambda _work: pytest.fail("cache result recomputed"))
    assert hit and not coalesced and cached["shared_work"]["role"] == "cache"
    assert cache.stats()["shared"]["physical_computations"] == 1


def test_last_subscriber_cancel_keeps_key_until_worker_actually_finishes():
    cache = SingleFlightCache(MemoryLRUCache())
    started, stopping, release = (threading.Event() for _ in range(3))
    stops = [threading.Event(), threading.Event()]
    calls = []

    def compute(work):
        calls.append(work.work_id)
        started.set()
        assert work.cancel_event.wait(3)
        stopping.set()
        assert release.wait(3)
        return {"success": False, "cancelled": True, "terminal": True, "retryable": False}

    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(_shared, cache, "same", compute, cancel=stops[0])
        try:
            assert started.wait(3)
            waiter = pool.submit(_shared, cache, "same", compute, cancel=stops[1])
            _wait_for(lambda: cache.coalesced_waiters == 1)
            for stop in stops:
                stop.set()
            assert owner.result(timeout=1)[0]["cancelled"]
            assert waiter.result(timeout=1)[0]["cancelled"]
            assert stopping.wait(1)
            pending, hit, coalesced = _shared(cache, "same", compute)
            assert pending["in_progress"] and not pending["retryable"]
            assert pending["shared_work"]["state"] == "draining"
            assert not hit and coalesced
            assert len(calls) == 1
            assert cache.stats()["shared"]["draining"] == 1
        finally:
            release.set()
    _wait_for(lambda: cache.stats()["inflight"] == 0)
    assert cache.cache.get("same") is None
    final, hit, coalesced = _shared(cache, "same", lambda _work: {"success": True, "value": "new"})
    assert final["success"] and not hit and not coalesced


def test_late_subscriber_cannot_extend_admitted_work_deadline():
    cache = SingleFlightCache(MemoryLRUCache())
    started, stopped, drain = (threading.Event() for _ in range(3))
    admitted = []

    def compute(work):
        admitted.append(work)
        started.set()
        assert work.cancel_event.wait(2)
        stopped.set()
        assert drain.wait(3)
        return {"success": False, "cancelled": True}

    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(_shared, cache, "same", compute, work=0.15)
        try:
            assert started.wait(1)
            original_deadline = admitted[0].deadline
            later = pool.submit(_shared, cache, "same", compute, work=100.0)
            _wait_for(lambda: cache.coalesced_waiters == 1)
            owner_result = owner.result(timeout=1)[0]
            later_result = later.result(timeout=1)[0]
            assert owner_result["error_code"] == later_result["error_code"] == "shared_work_timeout"
            assert stopped.wait(1)
            assert len(admitted) == 1 and admitted[0].deadline == original_deadline
        finally:
            drain.set()
    _wait_for(lambda: cache.stats()["inflight"] == 0)


def test_external_scheduler_drain_acknowledgement_controls_key_retirement():
    cache = SingleFlightCache(MemoryLRUCache())
    backend_done = threading.Event()

    def compute(work):
        work.retain_until(backend_done)
        return {
            "success": False, "outcome_unknown": True, "scheduler_job_id": 71,
            "terminal": False, "retryable": False, "error": "worker has not drained",
        }

    first, _, _ = _shared(cache, "same", compute)
    assert first["outcome_unknown"] and first["cleanup_unconfirmed"]
    assert first["shared_work"]["state"] == "draining"
    repeated, hit, coalesced = _shared(cache, "same", lambda _work: pytest.fail("draining work repeated"))
    assert repeated["scheduler_job_id"] == 71
    assert repeated["shared_work"]["work_id"] == first["shared_work"]["work_id"]
    assert coalesced and not hit and cache.stats()["inflight"] == 1
    assert cache.cache.get("same") is None

    backend_done.set()
    result, hit, coalesced = _shared(cache, "same", lambda _work: {"success": True, "value": "recovered"})
    assert result["success"] and not hit and not coalesced
    assert result["shared_work"]["work_id"] != first["shared_work"]["work_id"]


def test_unknown_outcome_without_drain_evidence_is_never_replayed_or_cached():
    cache = SingleFlightCache(MemoryLRUCache())
    unknown = {"success": False, "in_progress": True, "outcome_unknown": True,
               "terminal": False, "retryable": False, "operation_id": "recover-existing"}
    first, _, _ = _shared(cache, "same", lambda _work: unknown)
    repeated, hit, coalesced = _shared(cache, "same", lambda _work: pytest.fail("unknown work repeated"))
    assert repeated["operation_id"] == "recover-existing" and repeated["in_progress"]
    assert repeated["shared_work"]["work_id"] == first["shared_work"]["work_id"]
    assert repeated["shared_work"]["state"] == "outcome_unknown"
    assert coalesced and not hit and cache.cache.get("same") is None
    assert cache.stats()["shared"]["physical_computations"] == 1


def test_independent_assessment_bypasses_cache_and_concurrent_reuse():
    cache = SingleFlightCache(MemoryLRUCache())
    _shared(cache, "same", lambda _work: {"success": True, "value": "cached"})
    entered = threading.Barrier(2)
    calls = []

    def independent(work):
        calls.append(work.work_id)
        entered.wait(timeout=3)
        return {"success": True, "value": work.work_id}

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_shared, cache, "same", independent, share=False) for _ in range(2)]
        results = [future.result(timeout=3) for future in futures]
    assert len(set(calls)) == 2
    assert all(not hit and not coalesced for _, hit, coalesced in results)
    assert len({result["value"] for result, _, _ in results}) == 2
    assert cache.cache.get("same")["value"] == "cached"


def test_shared_callback_has_own_context_and_subscribers_own_nested_projection():
    cache = SingleFlightCache(MemoryLRUCache())
    request_context = contextvars.ContextVar("request_local", default="unset")
    request_context.set("original caller")
    entered, release = threading.Event(), threading.Event()

    def compute(work):
        assert request_context.get() == "unset"
        entered.set()
        assert release.wait(3)
        return {"success": True, "nested": {"values": [1, 2]}}

    with ThreadPoolExecutor(max_workers=2) as pool:
        owner_context = contextvars.copy_context()
        owner = pool.submit(owner_context.run, _shared, cache, "same", compute)
        try:
            assert entered.wait(1)
            waiter = pool.submit(_shared, cache, "same", compute)
            _wait_for(lambda: cache.coalesced_waiters == 1)
        finally:
            release.set()
        owner_result, waiter_result = owner.result(timeout=3)[0], waiter.result(timeout=3)[0]
    owner_result["nested"]["values"].clear()
    assert waiter_result["nested"]["values"] == [1, 2]
    assert cache.cache.get("same")["nested"]["values"] == [1, 2]


def test_shared_computation_keeps_only_first_admitted_trace_identity():
    without_identity = SharedComputation(time.monotonic() + 1)
    without_identity.capture_trace_identity({})
    without_identity.capture_trace_identity({"request_id": "late-request", "trace_id": "late-trace"})
    assert without_identity.trace_identity() == {}

    owned = SharedComputation(time.monotonic() + 1)
    owned.capture_trace_identity({
        "request_id": "owner-request", "trace_id": "owner-trace", "agent": "owner-agent",
        "prompt": "must-not-be-copied",
    })
    owned.capture_trace_identity({"request_id": "late-request", "trace_id": "late-trace", "agent": "late-agent"})
    assert owned.trace_identity() == {
        "request_id": "owner-request", "trace_id": "owner-trace", "agent": "owner-agent",
    }


def test_derived_cache_failure_cannot_discard_shared_completed_result():
    class BrokenCache(MemoryLRUCache):
        def set(self, key, value):
            raise OSError("read-only cache")

    cache = SingleFlightCache(BrokenCache())
    result, hit, coalesced = _shared(cache, "same", lambda _work: {"success": True, "value": 42})
    assert result["success"] and result["value"] == 42
    assert not hit and not coalesced and cache.stats()["inflight"] == 0


@pytest.mark.parametrize("outcome", [
    {"success": False, "error": "failed"},
    {"success": True, "terminal": False},
    {"success": True, "final_response_produced": False},
    {"success": True, "cancelled": True},
    {"success": True, "timed_out": True},
    {"success": True, "_cacheable": False},
])
def test_only_valid_completed_products_enter_shared_cache(outcome):
    cache = SingleFlightCache(MemoryLRUCache())
    _shared(cache, "same", lambda _work: outcome)
    assert cache.cache.get("same") is None


@pytest.mark.parametrize("timeout", [0, -1, True, float("nan"), float("inf"), "1"])
def test_shared_computation_requires_finite_admitted_budget(timeout):
    cache = SingleFlightCache(MemoryLRUCache())
    with pytest.raises(ValueError):
        _shared(cache, "same", lambda _work: pytest.fail("invalid budget executed"), work=timeout)
    with pytest.raises(ValueError):
        _shared(cache, "same", lambda _work: pytest.fail("invalid budget executed"), wait=timeout)


def test_pre_cancelled_subscription_never_reads_or_starts_work():
    class UnavailableCache:
        def get(self, key):
            pytest.fail("cancelled subscriber consulted cache")

    cache = SingleFlightCache(UnavailableCache())
    cancelled = threading.Event()
    cancelled.set()
    result, hit, coalesced = _shared(
        cache, "same", lambda _work: pytest.fail("cancelled subscription executed"), cancel=cancelled,
    )
    assert result["cancelled"] and result["terminal"] and not result["retryable"]
    assert not hit and not coalesced


def test_retained_unknown_work_is_bounded_and_other_keys_resume_after_drain():
    cache = SingleFlightCache(MemoryLRUCache(), max_shared_flights=1)
    drained = threading.Event()

    def unresolved(work):
        work.retain_until(drained)
        return {"success": False, "outcome_unknown": True, "retryable": False}

    _shared(cache, "first", unresolved)
    blocked, _, _ = _shared(cache, "second", lambda _work: pytest.fail("occupied capacity was reused"))
    assert blocked["error_code"] == "shared_work_capacity"
    drained.set()
    result, _, _ = _shared(cache, "second", lambda _work: {"success": True})
    assert result["success"]


def test_logical_budget_hook_runs_in_caller_context_and_skips_cache_hits():
    cache = SingleFlightCache(MemoryLRUCache())
    request_context = contextvars.ContextVar("budget_owner", default="none")
    request_context.set("caller")
    reservations = []

    def reserve(work):
        reservations.append((work.work_id, request_context.get()))

    def compute(work):
        assert reservations == [(work.work_id, "caller")]
        assert request_context.get() == "none"
        return {"success": True, "value": 42}

    first, hit, _ = _shared(cache, "same", compute, on_subscribe=reserve)
    assert first["success"] and not hit and len(reservations) == 1
    cached, hit, _ = _shared(cache, "same", compute, on_subscribe=lambda _work: pytest.fail("hit charged"))
    assert cached["success"] and hit


def test_budget_rejection_does_not_start_execution_or_leave_an_empty_flight():
    cache = SingleFlightCache(MemoryLRUCache())

    def deny(_work):
        raise ValueError("request model-call budget exhausted")

    with pytest.raises(ValueError, match="model-call budget exhausted"):
        _shared(cache, "same", lambda _work: pytest.fail("unadmitted work executed"), on_subscribe=deny)
    assert cache.stats()["inflight"] == 0
    assert cache.stats()["shared"]["physical_computations"] == 0
    result, _, _ = _shared(cache, "same", lambda _work: {"success": True})
    assert result["success"]


def test_rejected_late_subscriber_does_not_cancel_admitted_work():
    cache = SingleFlightCache(MemoryLRUCache())
    started, release = threading.Event(), threading.Event()

    def compute(work):
        started.set()
        assert release.wait(3)
        assert not work.cancel_event.is_set()
        return {"success": True}

    def deny(_work):
        raise ValueError("late subscriber budget exhausted")

    with ThreadPoolExecutor(max_workers=1) as pool:
        owner = pool.submit(_shared, cache, "same", compute)
        try:
            assert started.wait(1)
            with pytest.raises(ValueError, match="budget exhausted"):
                _shared(cache, "same", compute, on_subscribe=deny)
        finally:
            release.set()
        assert owner.result(timeout=3)[0]["success"]
    assert cache.stats()["shared"]["physical_computations"] == 1


def test_cache_published_during_initial_miss_skips_budget_reservation():
    missed, release_miss = threading.Event(), threading.Event()

    class DelayedMissCache(MemoryLRUCache):
        delay_next_read = True

        def get(self, key):
            value = super().get(key)
            if self.delay_next_read:
                self.delay_next_read = False
                missed.set()
                assert release_miss.wait(3)
            return value

    cache = SingleFlightCache(DelayedMissCache())
    with ThreadPoolExecutor(max_workers=1) as pool:
        delayed = pool.submit(
            _shared, cache, "same", lambda _work: pytest.fail("late cache miss repeated work"),
            on_subscribe=lambda _work: pytest.fail("late cache hit charged a logical call"),
        )
        try:
            assert missed.wait(1)
            result, _, _ = _shared(cache, "same", lambda _work: {"success": True, "value": 42})
            assert result["success"]
        finally:
            release_miss.set()
        result, hit, coalesced = delayed.result(timeout=3)
    assert result["success"] and hit and not coalesced
    assert cache.stats()["shared"]["physical_computations"] == 1


def test_group_reuses_owned_lifecycle_without_retaining_a_second_result_cache():
    group = SingleFlightGroup()
    started, release = threading.Event(), threading.Event()
    calls = []

    def compute(work):
        calls.append(work.work_id)
        started.set()
        assert release.wait(3)
        return {"success": True, "vectors": [[1.0, 0.0]]}

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_shared, group, "embedding-key", compute)
        try:
            assert started.wait(1)
            second = pool.submit(_shared, group, "embedding-key", compute)
            _wait_for(lambda: group.coalesced_calls == 1)
        finally:
            release.set()
        assert first.result(timeout=3)[0]["success"]
        assert second.result(timeout=3)[2]
    assert group.total_calls == 2 and len(calls) == 1
    result, hit, _ = _shared(group, "embedding-key", lambda _work: {"success": True, "vectors": [[0.0, 1.0]]})
    assert result["vectors"] == [[0.0, 1.0]] and not hit
    assert group.stats()["shared"]["physical_computations"] == 2


@pytest.mark.parametrize("flag", [
    "in_progress", "outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response",
    "_lah_repetition_loop_detected",
])
def test_legacy_unresolved_cache_is_quarantined_after_cache_eviction(flag):
    cache = SingleFlightCache(MemoryLRUCache())
    pending = {"success": True, flag: True, "error_code": "backend_result_pending",
               "job_id": "existing-job", "request_id": "existing-request", "poll_after_seconds": 0.5}
    cache.cache.set("same", pending)
    result, hit, coalesced = _shared(
        cache, "same", lambda _work: pytest.fail("legacy unresolved work was repeated"),
        on_subscribe=lambda _work: pytest.fail("recovery read consumed model allowance"),
    )
    assert not result["success"] and result["incomplete"] and not hit and not coalesced
    assert result[flag] and result["job_id"] == "existing-job"
    assert result["shared_work"]["state"] == "outcome_unknown"
    cache.cache.delete("same")
    repeated, hit, coalesced = _shared(cache, "same", lambda _work: pytest.fail("eviction authorized replay"))
    assert repeated["request_id"] == "existing-request" and not hit and coalesced
    assert repeated["shared_work"]["work_id"] == result["shared_work"]["work_id"]
    assert cache.stats()["shared"]["physical_computations"] == 0


@pytest.mark.parametrize("initial_miss", [False, True])
def test_unresolved_cache_read_after_subscriber_deadline_preserves_recovery(monkeypatch, initial_miss):
    now = [10.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(monotonic=lambda: now[0]))

    class RecoveryCache(MemoryLRUCache):
        reads = 0

        def get(self, _key):
            self.reads += 1
            if initial_miss and self.reads == 1:
                return None
            now[0] += 3
            return {"success": False, "in_progress": True, "terminal": False,
                    "error_code": "backend_result_pending", "scheduler_job_id": 71,
                    "request_id": "recover-after-deadline", "poll_after_seconds": 0.5}

    cache = SingleFlightCache(RecoveryCache())
    result, hit, _ = _shared(cache, "same", lambda _work: pytest.fail("recovery recomputed"), wait=2, work=30)
    assert result["error_code"] == "backend_result_pending" and result["in_progress"]
    assert result["scheduler_job_id"] == 71 and result["request_id"] == "recover-after-deadline"
    assert result["poll_after_seconds"] == 0.5 and result["subscription_timed_out"]
    assert result["timed_out"] and not result["terminal"] and not hit


@pytest.mark.parametrize("cancelled", [False, True])
def test_published_unresolved_outcome_survives_late_subscriber_stop(monkeypatch, cancelled):
    cache = SingleFlightCache(MemoryLRUCache())
    result, _, _ = _shared(cache, "same", lambda _work: {
        "success": False, "outcome_unknown": True, "terminal": False,
        "error_code": "backend_result_pending", "scheduler_job_id": 72,
    })
    idx = cache._shard("same")
    flight = cache._shared_inflight_shards[idx]["same"]
    cancel = threading.Event()
    if cancelled:
        cancel.set()
    late, hit = cache._wait_shared_computation(idx, flight, time.monotonic() - 1, cancel)
    assert late["scheduler_job_id"] == 72 and late["error_code"] == "backend_result_pending"
    assert late["outcome_unknown"] and not late["terminal"] and not hit
    assert late["subscription_cancelled" if cancelled else "subscription_timed_out"]
    assert "subscription_timed_out" not in result and "subscription_cancelled" not in result


def test_untracked_legacy_recovery_cannot_replay_after_capacity_frees_and_cache_expires():
    cache = SingleFlightCache(MemoryLRUCache(), max_shared_flights=1)
    drained = threading.Event()

    def tracked(work):
        work.retain_until(drained)
        return {"success": False, "outcome_unknown": True, "job_id": "tracked"}

    _shared(cache, "tracked", tracked)
    cache.cache.set("legacy", {"success": False, "outcome_unknown": True, "job_id": "legacy"})
    legacy, hit, _ = _shared(cache, "legacy", lambda _work: pytest.fail("unresolved legacy execution repeated"))
    assert legacy["job_id"] == "legacy" and legacy["outcome_unknown"] and not hit
    cache.cache.delete("legacy")
    drained.set()
    refused, hit, _ = _shared(cache, "legacy", lambda _work: pytest.fail("expiry and unrelated drain authorized replay"))
    assert refused["error_code"] == "shared_recovery_capacity" and refused["operation_not_started"]
    assert not refused["retryable"] and not hit
    assert cache.stats()["inflight"] == 0 and cache.stats()["shared_recovery_overflow"]
    cache.cache.set("completed", {"success": True, "value": "safe completed product"})
    assert _shared(cache, "completed", lambda _work: pytest.fail("completed cache hit blocked"))[1]


def test_shared_worker_interrupt_reaches_subscribers_and_allows_next_attempt():
    cache = SingleFlightCache(MemoryLRUCache())
    started, release = threading.Event(), threading.Event()

    def interrupt(_work):
        started.set()
        assert release.wait(3)
        raise KeyboardInterrupt("cancelled")

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_shared, cache, "interrupt", interrupt)
        assert started.wait(3)
        second = pool.submit(_shared, cache, "interrupt", interrupt)
        _wait_for(lambda: cache.stats()["coalesced_waiters"] >= 1)
        release.set()
        for future in (first, second):
            with pytest.raises(KeyboardInterrupt, match="cancelled"):
                future.result(timeout=3)
    result, _, _ = _shared(cache, "interrupt", lambda _work: {"success": True})
    assert result["success"] is True
