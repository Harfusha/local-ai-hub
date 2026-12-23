from __future__ import annotations

import time
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, current_thread

import local_ai_hub.cache as cache_module


def _tiered_cache(tmp_path: Path, monkeypatch, name: str):
    wall_clock = [1000.0]
    monkeypatch.setattr(cache_module.time, "time", lambda: wall_clock[0])
    l2 = cache_module.SQLiteCache(
        tmp_path / f"{name}.sqlite3", name, ttl_seconds=10, max_entries=16,
    )
    return wall_clock, l2, cache_module.TieredCache(
        l2, l1_entries=16, l1_ttl_seconds=10,
    )


def test_direct_writes_respect_shorter_sqlite_lifetime(tmp_path: Path, monkeypatch) -> None:
    now = 100.0
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    for l1_ttl in (0, 60):
        l2 = cache_module.SQLiteCache(tmp_path / "ttl.sqlite", f"direct-{l1_ttl}", ttl_seconds=10)
        cache = cache_module.TieredCache(l2, l1_ttl_seconds=l1_ttl)
        cache.set("single", 1)
        cache.set_many({"batch": 2})
        now += 9
        assert cache.get("single") == 1
        assert cache.get_many(["batch"]) == {"batch": 2}
        now += 1
        assert cache.get("single") is None
        assert cache.get_many(["batch"]) == {}


def test_l2_single_entry_promotion_preserves_remaining_ttl(tmp_path: Path, monkeypatch) -> None:
    wall_clock, l2, cache = _tiered_cache(tmp_path, monkeypatch, "single")
    cache.set("key", {"value": "cached"})

    wall_clock[0] = 1009.5
    cache.l1.delete("key")
    assert cache.get("key") == {"value": "cached"}

    # L2 expires 0.5 seconds after promotion. L1 must inherit that remaining TTL.
    time.sleep(0.6)
    wall_clock[0] = 1011.0
    assert l2.get("key") is None
    assert cache.get("key") is None


def test_l2_batch_promotion_preserves_each_remaining_ttl(tmp_path: Path, monkeypatch) -> None:
    wall_clock, l2, cache = _tiered_cache(tmp_path, monkeypatch, "batch")
    cache.set_many({"key": {"value": "cached"}})

    wall_clock[0] = 1009.5
    cache.l1.delete("key")
    assert cache.get_many(["key"]) == {"key": {"value": "cached"}}

    time.sleep(0.6)
    wall_clock[0] = 1011.0
    assert l2.get_many(["key"]) == {}
    assert cache.get_many(["key"]) == {}


def test_slow_concurrent_l2_promotion_cannot_extend_shared_l1_expiry(
    tmp_path: Path, monkeypatch,
) -> None:
    wall_clock, l2, cache = _tiered_cache(tmp_path, monkeypatch, "concurrent")
    cache.set("key", {"value": "cached"})
    wall_clock[0] = 1009.5
    cache.l1.delete("key")

    slow_read_started = Event()
    release_slow_read = Event()
    get_with_expiry = l2.get_with_expiry

    def delay_slow_reader(key: str):
        result = get_with_expiry(key)
        if current_thread().name.endswith("_0"):
            slow_read_started.set()
            if not release_slow_read.wait(10):
                raise TimeoutError("slow L2 reader was not released")
        return result

    monkeypatch.setattr(l2, "get_with_expiry", delay_slow_reader)
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="ttl") as pool:
        slow = pool.submit(cache.get, "key")
        assert slow_read_started.wait(10)
        time.sleep(0.6)
        wall_clock[0] = 1010.1
        release_slow_read.set()
        assert slow.result(timeout=10) == {"value": "cached"}

    assert l2.get("key") is None
    assert cache.get("key") is None


def test_stale_l2_reader_cannot_overwrite_concurrent_update(tmp_path: Path, monkeypatch) -> None:
    _wall_clock, l2, cache = _tiered_cache(tmp_path, monkeypatch, "concurrent-write")
    cache.set("key", {"value": "old"})
    cache.l1.delete("key")

    slow_read_started = Event()
    release_slow_read = Event()
    get_with_expiry = l2.get_with_expiry

    def delay_slow_reader(key: str):
        result = get_with_expiry(key)
        if current_thread().name.endswith("_0"):
            slow_read_started.set()
            if not release_slow_read.wait(10):
                raise TimeoutError("slow L2 reader was not released")
        return result

    monkeypatch.setattr(l2, "get_with_expiry", delay_slow_reader)
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="ttl") as pool:
        slow = pool.submit(cache.get, "key")
        assert slow_read_started.wait(10)
        update = pool.submit(cache.set, "key", {"value": "new"})
        time.sleep(0.05)
        release_slow_read.set()
        assert slow.result(timeout=10) == {"value": "old"}
        update.result(timeout=2)

    assert cache.get("key") == {"value": "new"}


def test_new_l1_write_clears_an_inherited_l2_expiry_override(
    tmp_path: Path, monkeypatch,
) -> None:
    wall_clock, l2, cache = _tiered_cache(tmp_path, monkeypatch, "new-write")
    monotonic_clock = [50.0]
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: monotonic_clock[0])
    cache.set("key", {"value": "old"})

    wall_clock[0] = 1009.5
    monotonic_clock[0] = 60.0
    cache.l1.delete("key")
    assert cache.get("key") == {"value": "old"}

    cache.set("key", {"value": "new"})
    l2.delete("key")
    wall_clock[0] = 1011.0
    monotonic_clock[0] = 61.0
    assert cache.get("key") == {"value": "new"}
