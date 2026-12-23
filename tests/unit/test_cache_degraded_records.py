from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub import cache as cache_module
from local_ai_hub.cache import SQLiteCache


@pytest.mark.parametrize("created_at", [
    pytest.param("invalid-timestamp", id="malformed"),
    pytest.param("NaN", id="nan"),
    pytest.param(float("inf"), id="positive-infinity"),
    pytest.param(float("-inf"), id="negative-infinity"),
])
@pytest.mark.parametrize("ttl_seconds", [0, 60])
def test_get_removes_only_the_entry_with_an_invalid_timestamp(tmp_path, created_at, ttl_seconds):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "reads", ttl_seconds=ttl_seconds)
    other = SQLiteCache(cache.path, "other")
    cache.set_many({"invalid": {"old": True}, "healthy": {"value": 1}})
    other.set("invalid", {"other": True})
    with closing(sqlite3.connect(cache.path)) as con:
        con.execute(
            "UPDATE cache_entries SET created_at=? WHERE namespace=? AND cache_key=?",
            (created_at, cache.namespace, "invalid"),
        )
        con.commit()

    assert cache.get("invalid") is None
    assert cache.get("healthy") == {"value": 1}
    assert other.get("invalid") == {"other": True}
    with closing(sqlite3.connect(cache.path)) as con:
        assert set(con.execute("SELECT namespace, cache_key FROM cache_entries")) == {
            (cache.namespace, "healthy"), (other.namespace, "invalid"),
        }
    cache.set("invalid", {"recomputed": True})
    assert cache.get("invalid") == {"recomputed": True}


@pytest.mark.parametrize("ttl_seconds", [0, 60])
def test_get_many_preserves_healthy_entries_across_corrupt_rows_and_query_chunks(tmp_path, ttl_seconds):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "batch", ttl_seconds=ttl_seconds, max_entries=1000)
    other = SQLiteCache(cache.path, "other")
    healthy = {f"healthy-{index}": {"value": index} for index in range(401)}
    invalid = {
        "bad-text": "invalid-timestamp", "bad-nan": "NaN",
        "bad-infinity": float("inf"), "bad-negative-infinity": float("-inf"),
    }
    cache.set_many({**healthy, **dict.fromkeys(invalid, "discard"), "unrequested": "untouched"})
    other.set_many(dict.fromkeys(invalid, "other namespace"))
    with closing(sqlite3.connect(cache.path)) as con:
        con.executemany(
            "UPDATE cache_entries SET created_at=? WHERE namespace=? AND cache_key=?",
            [(value, cache.namespace, key) for key, value in invalid.items()]
            + [("invalid-timestamp", cache.namespace, "unrequested")],
        )
        con.commit()

    keys = ["bad-text", *healthy, *invalid, "missing"]
    assert cache.get_many(keys) == healthy
    assert other.get_many(list(invalid)) == dict.fromkeys(invalid, "other namespace")
    with closing(sqlite3.connect(cache.path)) as con:
        assert set(con.execute("SELECT namespace, cache_key FROM cache_entries")) == {
            *((cache.namespace, key) for key in healthy),
            (cache.namespace, "unrequested"),
            *((other.namespace, key) for key in invalid),
        }


def test_batch_pruning_does_not_promote_evicted_entries(tmp_path):
    l2 = SQLiteCache(tmp_path / "cache.sqlite", "generation", max_entries=2)
    cache = cache_module.TieredCache(l2)
    cache.set_many({"old": 1, "middle": 2, "new": 3})
    assert l2.get_many(["old", "middle", "new"]) == {"middle": 2, "new": 3}
    assert cache.get_many(["old", "middle", "new"]) == {"middle": 2, "new": 3}


def test_pruning_removes_previously_cached_entries(tmp_path):
    l2 = SQLiteCache(tmp_path / "cache.sqlite", "generation", max_entries=2)
    cache = cache_module.TieredCache(l2)
    cache.set_many({"old": 1, "middle": 2})
    cache.set_many({"new": 3, "newest": 4})
    assert cache.get_many(["old", "middle", "new", "newest"]) == {"new": 3, "newest": 4}


@pytest.mark.parametrize("batch", [False, True])
def test_busy_write_does_not_publish_uncommitted_ram_values(tmp_path, batch):
    l2 = SQLiteCache(tmp_path / "cache.sqlite", "generation", busy_timeout_seconds=0.02)
    cache = cache_module.TieredCache(l2)
    cache.set("key", "committed")
    with closing(sqlite3.connect(l2.path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        if batch:
            cache.set_many({"key": "uncommitted", "new": "uncommitted"})
        else:
            cache.set("key", "uncommitted")
        assert cache.get("key") == "committed"
        assert cache.get("new") is None
    assert l2.get("key") == "committed"


def test_busy_recency_update_does_not_trigger_recomputation(tmp_path):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "generation", busy_timeout_seconds=0.02, busy_retries=1)
    original = {"success": True, "text": "committed"}
    cache.set("key", original)
    flight = cache_module.SingleFlightCache(cache_module.TieredCache(cache))
    compute = Mock(return_value={"success": True, "text": "unexpected recomputation"})
    with closing(sqlite3.connect(cache.path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        result, hit, shared = flight.get_or_compute("key", compute)
    assert (result, hit, shared) == (original, True, False)
    compute.assert_not_called()
    assert cache.busy_fallbacks == 1
    assert cache.get("key") == original
    assert cache.stats()["hits"] == 1


def test_busy_batch_cleanup_keeps_healthy_vectors_and_retries_cleanup_on_next_read(tmp_path):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "embeddings", busy_timeout_seconds=0.02, busy_retries=1)
    cache.set_many({"broken": [], "valid": [0.1, 0.9]})
    with closing(sqlite3.connect(cache.path)) as writer:
        writer.execute("UPDATE cache_entries SET value_json='{' WHERE cache_key='broken'")
        writer.commit()
        writer.execute("BEGIN IMMEDIATE")
        assert cache.get_many(["broken", "valid"]) == {"valid": [0.1, 0.9]}
    assert cache.busy_fallbacks == 1
    assert cache.get_many(["broken", "valid"]) == {"valid": [0.1, 0.9]}
    assert cache.stats()["entries"] == 1


def test_cleanup_never_deletes_a_concurrently_repaired_value(tmp_path, monkeypatch):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "generation")
    cache.set("key", "initial")
    with closing(sqlite3.connect(cache.path)) as writer:
        writer.execute("UPDATE cache_entries SET value_json='{' WHERE cache_key='key'")
        writer.commit()
        decode = cache_module.json_loads

        def repair_during_decode(payload):
            if payload == "{":
                writer.execute("UPDATE cache_entries SET value_json=? WHERE cache_key='key'", ('"repaired"',))
                writer.commit()
            return decode(payload)

        monkeypatch.setattr(cache_module, "json_loads", repair_during_decode)
        assert cache.get("key") is None
        assert cache.get("key") == "repaired"


def test_stats_without_a_snapshot_reports_current_busy_fallbacks_as_degraded(tmp_path, monkeypatch):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "stats", busy_retries=1)
    with monkeypatch.context() as busy:
        busy.setattr(cache, "_connect", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        for expected_busy in (1, 2):
            result = cache.stats()
            assert result["degraded"] is True
            assert result["stale"] is False
            assert result["entries"] is None and result["hits"] is None
            assert result["busy_fallbacks"] == cache.busy_fallbacks == expected_busy
            assert type(result["busy_fallbacks"]) is int

    recovered = cache.stats()
    assert recovered.get("degraded", False) is False
    assert recovered.get("stale", False) is False
    assert recovered["busy_fallbacks"] == 2


def test_stats_fallback_preserves_last_good_snapshot_without_refreshing_it(tmp_path, monkeypatch):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "stats", busy_retries=1)
    cache.set("kept", {"value": 1})
    assert cache.get("kept") == {"value": 1}
    tick = [0.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(time=time.time, monotonic=lambda: tick[0]))
    original = cache.stats()
    assert original["entries"] == original["hits"] == 1
    tick[0] = 4.0

    with monkeypatch.context() as busy:
        busy.setattr(cache, "_connect", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        for expected_busy in (1, 2):
            result = cache.stats()
            assert result["degraded"] is True
            assert result["stale"] is True
            assert result["busy_fallbacks"] == cache.busy_fallbacks == expected_busy
            for key in ("entries", "hits", "oldest_created_at", "latest_accessed_at"):
                assert result[key] == original[key]

    recovered = cache.stats()
    assert recovered.get("degraded", False) is False
    assert recovered.get("stale", False) is False
    assert recovered["entries"] == recovered["hits"] == 1
    assert recovered["busy_fallbacks"] == 2


def test_cached_stats_update_busy_counter_without_an_extra_database_read(tmp_path, monkeypatch):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "stats", busy_retries=1)
    cache.set("kept", {"value": 1})
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(time=time.time, monotonic=lambda: 10.0))
    original = cache.stats()
    blocked_connect = Mock(side_effect=sqlite3.OperationalError("database is locked"))
    monkeypatch.setattr(cache, "_connect", blocked_connect)
    assert cache.get("kept") is None

    result = cache.stats()

    blocked_connect.assert_called_once()
    assert result["busy_fallbacks"] == cache.busy_fallbacks == 1
    assert result["entries"] == original["entries"] == 1
    assert result["hits"] == original["hits"] == 0


def test_stats_caller_cannot_corrupt_a_shared_successful_snapshot(tmp_path, monkeypatch):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "stats", busy_retries=1)
    cache.set("kept", {"value": 1})
    tick = [0.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(time=time.time, monotonic=lambda: tick[0]))
    first = cache.stats()
    first["entries"] = 999
    first["degraded"] = True

    cached = cache.stats()
    assert cached["entries"] == 1
    assert cached.get("degraded", False) is False

    tick[0] = 4.0
    monkeypatch.setattr(cache, "_connect", Mock(side_effect=sqlite3.OperationalError("database is locked")))
    unavailable = cache.stats()
    assert unavailable["entries"] == 1
    assert unavailable["degraded"] is True
    assert unavailable["stale"] is True


@pytest.mark.parametrize("column", ["created_at", "accessed_at"])
@pytest.mark.parametrize("timestamp", ["invalid-timestamp", "NaN", float("inf")])
@pytest.mark.parametrize("has_snapshot", [False, True])
def test_stats_with_invalid_aggregate_timestamps_degrade_without_recovering_database(
    tmp_path, monkeypatch, column, timestamp, has_snapshot,
):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "stats")
    cache.set("kept", {"value": 1})
    tick = [0.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(time=time.time, monotonic=lambda: tick[0]))
    original = cache.stats() if has_snapshot else None
    tick[0] = 4.0
    recovery = Mock(side_effect=AssertionError("malformed derived metadata must not recover the database"))
    monkeypatch.setattr(cache, "_recover", recovery)
    with closing(sqlite3.connect(cache.path)) as con:
        con.execute(
            f"UPDATE cache_entries SET {column}=? WHERE namespace=? AND cache_key=?",
            (timestamp, cache.namespace, "kept"),
        )
        con.commit()

    result = cache.stats()

    assert result["degraded"] is True
    assert result["stale"] is has_snapshot
    assert result["busy_fallbacks"] == 0
    assert result["entries"] == (1 if has_snapshot else None)
    assert result["hits"] == (0 if has_snapshot else None)
    if original is not None:
        assert result["oldest_created_at"] == original["oldest_created_at"]
        assert result["latest_accessed_at"] == original["latest_accessed_at"]
    recovery.assert_not_called()
    with closing(sqlite3.connect(cache.path)) as con:
        assert con.execute("SELECT namespace, cache_key FROM cache_entries").fetchall() == [
            (cache.namespace, "kept"),
        ]

    cache.set("kept", {"recomputed": True})
    recovered = cache.stats()
    assert recovered.get("degraded", False) is False
    assert recovered.get("stale", False) is False
    assert recovered["entries"] == 1


@pytest.mark.parametrize("operation", ["get", "get_many", "stats"])
def test_cache_does_not_hide_unrelated_value_errors(tmp_path, monkeypatch, operation):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "failures")
    monkeypatch.setattr(cache, "_connect", Mock(side_effect=ValueError("unexpected connection bug")))

    with pytest.raises(ValueError, match="unexpected connection bug"):
        getattr(cache, operation)(*({"get": ["key"], "get_many": [["key"]], "stats": []}[operation]))
