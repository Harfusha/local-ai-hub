import sqlite3

import pytest

from local_ai_hub.cache import SQLiteCache


def test_unavailable_stats_do_not_claim_an_empty_cache(tmp_path, monkeypatch):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "test")

    def unavailable(**kwargs):
        raise sqlite3.OperationalError("storage unavailable")

    monkeypatch.setattr(cache, "_connect", unavailable)
    stats = cache.stats()
    assert stats["degraded"] is True
    assert stats["stale"] is False
    assert stats["entries"] is None
    assert stats["hits"] is None


def test_explicit_clear_does_not_report_success_when_storage_is_unavailable(tmp_path, monkeypatch):
    cache = SQLiteCache(tmp_path / "cache.sqlite", "test", busy_retries=1)
    cache.set("key", "value")

    def unavailable(**kwargs):
        raise sqlite3.OperationalError("storage unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(cache, "_connect", unavailable)
        with pytest.raises(sqlite3.OperationalError):
            cache.clear()
    assert cache.get("key") == "value"
    assert cache.clear() == 1
    assert cache.get("key") is None
