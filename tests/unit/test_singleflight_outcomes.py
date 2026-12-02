from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache


def _coalesced_results(monkeypatch, cache, outcome):
    flight = SingleFlightCache(cache)
    started, release, waiting = (threading.Event() for _ in range(3))

    def compute():
        started.set()
        assert release.wait(3)
        return outcome

    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(flight.get_or_compute, "same", compute)
        try:
            assert started.wait(3)
            event = flight._inflight["same"]
            original_wait = event.wait

            def wait(timeout=None):
                waiting.set()
                return original_wait(timeout)

            monkeypatch.setattr(event, "wait", wait)
            waiter = pool.submit(flight.get_or_compute, "same", compute)
            assert waiting.wait(3)
        finally:
            release.set()
        return owner.result(timeout=3), waiter.result(timeout=3), flight


@pytest.mark.parametrize("outcome", [
    {"success": False, "error": "still executing", "outcome_unknown": True,
     "terminal": False, "retryable": False, "job_id": 17},
    {"success": False, "error": "cancelled", "cancelled": True,
     "terminal": True, "retryable": False},
    {"success": False, "error": "queue full", "retryable": True,
     "retry_after_seconds": 2, "error_code": "queue_full"},
])
def test_waiter_preserves_complete_failure_contract(monkeypatch, outcome):
    cache = MemoryLRUCache()
    owner, waiter, flight = _coalesced_results(monkeypatch, cache, outcome)

    assert owner == (outcome, False, False)
    assert waiter == (outcome, False, True)
    assert cache.get("same") is None
    assert flight.stats()["inflight"] == 0


def test_fresh_shared_result_is_coalesced_until_an_actual_cache_read(monkeypatch):
    outcome = {"success": True, "value": 42}
    owner, waiter, flight = _coalesced_results(monkeypatch, MemoryLRUCache(), outcome)

    assert owner == (outcome, False, False)
    assert waiter == (outcome, False, True)
    stats = flight.stats()
    assert (stats["hits"], stats["misses"], stats["coalesced_waiters"]) == (0, 1, 1)

    assert flight.get_or_compute("same", lambda: pytest.fail("cached work was repeated")) == (
        outcome, True, False,
    )
    stats = flight.stats()
    assert (stats["hits"], stats["misses"], stats["coalesced_waiters"]) == (1, 1, 1)


@pytest.mark.parametrize("publication", ["drop", "raise"])
def test_cache_publication_failure_does_not_discard_completed_work(monkeypatch, publication):
    class UnavailableCache(MemoryLRUCache):
        def set(self, key, value):
            if publication == "raise":
                raise OSError("cache storage unavailable")

    outcome = {"success": True, "value": 42}
    owner, waiter, flight = _coalesced_results(monkeypatch, UnavailableCache(), outcome)

    assert owner == (outcome, False, False)
    assert waiter == (outcome, False, True)
    stats = flight.stats()
    assert (stats["hits"], stats["misses"], stats["coalesced_waiters"]) == (0, 1, 1)

    recomputed = {"success": True, "value": 43}
    assert flight.get_or_compute("same", lambda: recomputed) == (recomputed, False, False)
    stats = flight.stats()
    assert (stats["hits"], stats["misses"], stats["coalesced_waiters"]) == (0, 2, 1)


def test_waiter_receives_its_flight_outcome_after_a_later_flight_finishes(monkeypatch):
    cache = MemoryLRUCache()
    flight = SingleFlightCache(cache)
    started, release_owner, waiting, completed, release_waiter = (
        threading.Event() for _ in range(5)
    )
    old = {"success": True, "version": 1}
    new = {"success": True, "version": 2}

    def compute():
        started.set()
        assert release_owner.wait(3)
        return old

    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(flight.get_or_compute, "same", compute)
        try:
            assert started.wait(3)
            event = flight._inflight["same"]
            original_wait = event.wait

            def wait(timeout=None):
                waiting.set()
                result = original_wait(timeout)
                completed.set()
                assert release_waiter.wait(3)
                return result

            monkeypatch.setattr(event, "wait", wait)
            waiter = pool.submit(flight.get_or_compute, "same", compute)
            assert waiting.wait(3)
            release_owner.set()
            assert completed.wait(3)
            assert owner.result(timeout=3)[0] == old
            cache.clear()
            assert flight.get_or_compute("same", lambda: new)[0] == new
        finally:
            release_owner.set()
            release_waiter.set()
        assert waiter.result(timeout=3)[0] == old


def test_late_cache_miss_does_not_start_duplicate_computation():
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

    cache = DelayedMissCache()
    flight = SingleFlightCache(cache)
    calls = []
    outcome = {"success": True, "value": 1}

    def compute():
        calls.append("computed")
        return outcome

    with ThreadPoolExecutor(max_workers=1) as pool:
        delayed = pool.submit(flight.get_or_compute, "same", compute)
        try:
            assert missed.wait(3)
            assert flight.get_or_compute("same", compute) == (outcome, False, False)
        finally:
            release_miss.set()
        assert delayed.result(timeout=3) == (outcome, True, False)

    assert calls == ["computed"]
    stats = flight.stats()
    assert (stats["hits"], stats["misses"], stats["coalesced_waiters"]) == (1, 1, 0)
