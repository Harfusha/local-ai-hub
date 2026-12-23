import threading

import pytest

from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache


@pytest.mark.parametrize("enabled", [False, True])
def test_cancelled_subscription_never_computes(enabled):
    cache = SingleFlightCache(MemoryLRUCache(), enabled=enabled)
    stop = threading.Event()
    stop.set()
    result, hit, coalesced = cache.get_or_compute(
        "key", lambda: pytest.fail("cancelled work dispatched"), cancel_event=stop
    )
    assert result["cancelled"] is True
    assert (hit, coalesced) == (False, False)


def test_cancel_during_cache_lookup_releases_flight():
    stop = threading.Event()

    class SlowCache:
        def get(self, key):
            stop.set()
            return None

        def set(self, key, value):
            pytest.fail("cancelled work cached")

    cache = SingleFlightCache(SlowCache())
    result, _, _ = cache.get_or_compute(
        "key", lambda: pytest.fail("cancelled work dispatched"), cancel_event=stop
    )
    assert result["cancelled"] is True
    assert not cache._inflight


def test_cache_read_failure_does_not_prevent_computation():
    class UnavailableCache:
        def get(self, key):
            raise OSError("cache unavailable")

        def set(self, key, value):
            raise OSError("cache unavailable")

    cache = SingleFlightCache(UnavailableCache())
    calls = []

    def compute():
        calls.append(1)
        return {"success": True, "value": 42}

    result, hit, coalesced = cache.get_or_compute("key", compute)
    assert result == {"success": True, "value": 42}
    assert (hit, coalesced) == (False, False)
    assert calls == [1]


@pytest.mark.parametrize("cached,expected_calls", [
    ({"success": False, "error": "failed"}, 1),
    ({"success": False, "outcome_unknown": True}, 0),
    ({"success": True, "value": 7}, 0),
])
def test_legacy_cache_entries_do_not_masquerade_as_completed(cached, expected_calls):
    storage = MemoryLRUCache()
    storage.set("key", cached)
    cache = SingleFlightCache(storage)
    calls = []

    def compute():
        calls.append(1)
        return {"success": True, "value": 42}

    result, hit, _ = cache.get_or_compute("key", compute)
    assert len(calls) == expected_calls
    if cached.get("outcome_unknown"):
        assert result["outcome_unknown"] is True and not hit
    elif expected_calls:
        assert result["value"] == 42 and not hit
    else:
        assert result["value"] == 7 and hit
