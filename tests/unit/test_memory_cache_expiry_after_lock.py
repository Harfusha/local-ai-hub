from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import cache as cache_module
from local_ai_hub.cache import MemoryLRUCache, TieredCache


class _DelayedAcquisition:
    """Advance a virtual clock as the reader acquires an ordinary shard lock."""

    def __init__(self, lock, clock, acquired_at):
        self.lock = lock
        self.clock = clock
        self.acquired_at = acquired_at

    def __enter__(self):
        self.lock.acquire()
        self.clock[0] = max(self.clock[0], self.acquired_at)
        return self

    def __exit__(self, *_args):
        self.lock.release()


class MemoryCacheExpiryAfterLockTests(unittest.TestCase):
    def test_single_lookup_uses_clock_after_acquisition(self):
        for absolute, acquired_at, expected in (
            (False, 15.0, "value"),  # Relative expiry retains the existing > boundary.
            (False, 15.1, None),
            (True, 15.0, None),  # Absolute expiry retains the existing >= boundary.
            (True, 14.9, "value"),
        ):
            with self.subTest(absolute=absolute, acquired_at=acquired_at):
                clock = [10.0]
                with patch.object(cache_module, "time", SimpleNamespace(monotonic=lambda: clock[0])):
                    cache = MemoryLRUCache(max_entries=4, ttl_seconds=5, shards=1)
                    if absolute:
                        cache.set_until("key", "value", 15.0)
                    else:
                        cache.set("key", "value")
                    cache._locks[0] = _DelayedAcquisition(cache._locks[0], clock, acquired_at)
                    self.assertEqual(cache.get("key"), expected)
                    self.assertEqual((cache.hits, cache.misses), (int(expected is not None), int(expected is None)))
                    self.assertEqual("key" in cache._items, expected is not None)

    def test_batch_reads_each_shard_at_acquisition(self):
        clock = [10.0]
        with patch.object(cache_module, "time", SimpleNamespace(monotonic=lambda: clock[0])):
            cache = MemoryLRUCache(max_entries=8, ttl_seconds=0, shards=2)
            # Fixed synthetic shard mapping makes this independent of hash randomization.
            cache._shard_idx = lambda key: int(key.startswith("late"))
            cache.set_many_until({
                "early": ("first", 15.0),
                "late-expiring": ("old", 15.0),
                "late-fresh": ("new", 20.0),
                "late-none": (None, 20.0),
            })
            cache._locks[0] = _DelayedAcquisition(cache._locks[0], clock, 14.0)
            cache._locks[1] = _DelayedAcquisition(cache._locks[1], clock, 15.0)
            result = cache.get_many([
                "early", "late-expiring", "late-fresh", "late-expiring",
                "late-none", "late-missing",
            ])
            self.assertEqual(list(result.items()), [("early", "first"), ("late-fresh", "new")])
            self.assertEqual((cache.hits, cache.misses), (3, 3))
            self.assertNotIn("late-expiring", cache._items)

    def test_expired_l1_falls_through_to_existing_l2_lookup(self):
        clock = [10.0]
        reads = []

        class L2:
            def get_with_expiry(self, key):
                reads.append(key)
                return "new", 20.0

        with patch.object(cache_module, "time", SimpleNamespace(monotonic=lambda: clock[0])):
            cache = TieredCache(L2(), l1_entries=4, l1_ttl_seconds=5)
            cache.l1.set_until("key", "old", 15.0)
            index = cache.l1._shard_idx("key")
            cache.l1._locks[index] = _DelayedAcquisition(cache.l1._locks[index], clock, 15.0)
            self.assertEqual(cache.get_checked("key"), ("new", True))
            self.assertEqual(reads, ["key"])
            self.assertEqual((cache.l1_hits, cache.l2_hits, cache.misses), (0, 1, 0))
            self.assertEqual(cache.get_checked("key"), ("new", True))
            self.assertEqual(reads, ["key"])
