from __future__ import annotations

import sqlite3
from contextlib import closing
import time

import pytest
from local_ai_hub.sqlite_support import compact_sqlite_database, incremental_vacuum, optimize_db


def _make_fragmented_database(path, *, incremental=True):
    connection = sqlite3.connect(path)
    if incremental:
        connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
    connection.execute("CREATE TABLE records(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    connection.executemany(
        "INSERT INTO records(payload) VALUES(?)",
        [(f"{index:08d}" + "x" * 4000,) for index in range(5000)],
    )
    connection.commit()
    connection.execute("DELETE FROM records WHERE id > 100")
    connection.commit()
    connection.close()


def test_compaction_dry_run_measures_reclaimable_pages_without_writes(tmp_path):
    path = tmp_path / "code-index.sqlite3"
    _make_fragmented_database(path)
    before = path.stat().st_size

    result = compact_sqlite_database(path, dry_run=True)

    assert result["success"] is True
    assert result["dry_run"] is True
    assert result["before"]["freelist_pages"] > 0
    assert result["estimated_reclaimable_bytes"] == (
        result["before"]["freelist_pages"] * result["before"]["page_size"]
    )
    assert path.stat().st_size == before


@pytest.mark.parametrize("incremental", [True, False])
def test_compaction_vacuums_and_verifies_database_content(tmp_path, incremental):
    path = tmp_path / "code-index.sqlite3"
    _make_fragmented_database(path, incremental=incremental)
    before = path.stat().st_size

    result = compact_sqlite_database(path, dry_run=False, timeout_seconds=30, offline_confirmed=True)

    assert result["success"] is True
    assert result["verified"] is True
    assert result["row_counts_before"] == result["row_counts_after"] == {"records": 100}
    assert result["physical_bytes_released"] > before // 2
    assert result["after"]["physical_bytes"] < before // 2
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("PRAGMA auto_vacuum").fetchone() == (2,)
        assert con.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def test_compaction_rejects_invalid_controls(tmp_path):
    path = tmp_path / "missing.sqlite3"

    assert compact_sqlite_database(path, dry_run=1)["success"] is False
    assert compact_sqlite_database(path, dry_run=False, timeout_seconds=0)["success"] is False


def test_compaction_requires_offline_confirmation(tmp_path):
    path = tmp_path / "code-index.sqlite3"
    _make_fragmented_database(path)

    result = compact_sqlite_database(path, dry_run=False)

    assert result["success"] is False
    assert result["error"] == "offline_confirmation_required"


def test_incremental_vacuum_consumes_the_bounded_page_batch(tmp_path):
    path = tmp_path / "derived-index.sqlite3"
    _make_fragmented_database(path)
    with closing(sqlite3.connect(path)) as con:
        freelist_before = con.execute("PRAGMA freelist_count").fetchone()[0]

    result = incremental_vacuum(path, pages=8)

    assert result["success"] is True
    assert 0 < result["pages_freed"] <= 8
    assert result["freelist_count"] == freelist_before
    assert result["freelist_count_after"] == freelist_before - 8
    with closing(sqlite3.connect(path)) as con:
        remaining = con.execute("PRAGMA freelist_count").fetchone()[0]
        assert result["freelist_count"] - remaining == result["pages_freed"]
        assert con.execute("SELECT count(*) FROM records").fetchone() == (100,)
    assert result["pages_freed"] == 8


def test_incremental_vacuum_does_not_run_below_freelist_threshold(tmp_path):
    path = tmp_path / "below-threshold.sqlite3"
    _make_fragmented_database(path)
    with closing(sqlite3.connect(path)) as con:
        freelist_before = con.execute("PRAGMA freelist_count").fetchone()[0]

    result = incremental_vacuum(path, pages=8, freelist_threshold=freelist_before + 1)

    assert result["success"] is True
    assert result["pages_freed"] == 0
    assert result["freelist_count"] == freelist_before
    assert result["freelist_count_after"] == freelist_before
    assert result["vacuumed"] is False


def test_incremental_vacuum_reports_zero_freelist_without_running(tmp_path):
    path = tmp_path / "empty-freelist.sqlite3"
    with closing(sqlite3.connect(path)) as con:
        con.execute("PRAGMA auto_vacuum=INCREMENTAL")
        con.execute("CREATE TABLE records(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
        con.execute("INSERT INTO records(payload) VALUES('retained')")
        con.commit()

    result = incremental_vacuum(path, pages=8)

    assert result["success"] is True
    assert result["freelist_count"] == result["freelist_count_after"] == 0
    assert result["pages_freed"] == 0
    assert result["vacuumed"] is False


def test_incremental_vacuum_lock_wait_stays_within_timeout(tmp_path):
    path = tmp_path / "contended.sqlite3"
    _make_fragmented_database(path)
    with closing(sqlite3.connect(path, timeout=1)) as con:
        freelist_before = con.execute("PRAGMA freelist_count").fetchone()[0]
        con.execute("BEGIN IMMEDIATE")
        started = time.monotonic()

        result = incremental_vacuum(path, pages=8, timeout_seconds=0.1)

        elapsed = time.monotonic() - started
        con.rollback()

    assert result["success"] is False
    assert "locked" in result["error"].lower() or "busy" in result["error"].lower()
    assert elapsed < 2.0
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("PRAGMA freelist_count").fetchone()[0] == freelist_before


def test_optimize_db_reclaims_up_to_the_bounded_page_batch(tmp_path):
    path = tmp_path / "derived-index.sqlite3"
    _make_fragmented_database(path)

    result = optimize_db(path, incremental_vacuum_pages=8)

    assert result["success"] is True
    with closing(sqlite3.connect(path)) as con:
        after = con.execute("PRAGMA freelist_count").fetchone()[0]
        assert con.execute("SELECT COUNT(*) FROM records").fetchone() == (100,)
    pages_freed = result["freelist_pages"] - after
    assert 0 < pages_freed <= 8
    assert pages_freed == 8
