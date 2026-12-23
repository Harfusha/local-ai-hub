import sqlite3
import threading
from contextlib import closing

from local_ai_hub.code_index_files import CodeIndexFileMixin
from local_ai_hub.code_index_maintenance import CodeIndexMaintenanceMixin


class MaintenanceIndex(CodeIndexFileMixin, CodeIndexMaintenanceMixin):
    def __init__(self, path):
        self.db_path = path
        self._lock = threading.RLock()
        self.max_index_bytes = path.stat().st_size + 8192
        self._read_only = False
        self._active_roots_provider = None

    def _connect(self):
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con


def make_index(tmp_path):
    path = tmp_path / "index.sqlite3"
    with closing(sqlite3.connect(path)) as con:
        con.execute("PRAGMA auto_vacuum=INCREMENTAL")
        con.execute("CREATE TABLE files (root TEXT, path TEXT, updated_at REAL)")
        con.execute("CREATE TABLE file_usage (root TEXT, path TEXT, use_count INTEGER, last_used_at REAL)")
        con.execute("CREATE TABLE payload (data BLOB)")
        con.execute("INSERT INTO files VALUES (?, ?, ?)", (str(tmp_path), "keep.py", 1.0))
        con.executemany("INSERT INTO payload VALUES (?)", [(b"x" * 4096,)] * 512)
        con.execute("DELETE FROM payload WHERE rowid <= 384")
        con.commit()
    return MaintenanceIndex(path)


def test_reclaim_free_pages_before_full_vacuum_or_eviction(tmp_path):
    index = make_index(tmp_path)
    before = index.measure_storage()
    assert before["reusable_bytes"] > 65536
    target = before["physical_bytes"] - 65536
    result = index.enforce_size_limit(max_bytes=target, max_files=1)
    assert result["vacuum"]["method"] == "incremental_vacuum"
    assert result["within_budget"] is True
    assert result["evicted_paths"] == []
    with closing(index._connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM payload").fetchone()[0] == 128
        assert con.execute("SELECT path FROM files").fetchone()[0] == "keep.py"


def test_write_reservation_reclaims_headroom_without_eviction(tmp_path):
    index = make_index(tmp_path)
    result = index._reserve_write_budget(str(tmp_path), 65536)
    assert result["success"] is True
    assert result["eviction"]["vacuum"]["method"] == "incremental_vacuum"
    assert result["eviction"]["evicted_paths"] == []
    assert result["after"]["physical_bytes"] + 65536 <= index.max_index_bytes


def test_write_reservation_remains_blocked_if_reclamation_does_not_shrink(tmp_path, monkeypatch):
    index = make_index(tmp_path)
    monkeypatch.setattr("local_ai_hub.code_index_maintenance.incremental_vacuum",
                        lambda *args, **kwargs: {"success": True})
    result = index._reserve_write_budget(str(tmp_path), 65536)
    assert result["success"] is False
    assert result["budget_limited"] is True
    assert result["eviction"]["evicted_paths"] == []
    with closing(index._connect()) as con:
        assert con.execute("SELECT path FROM files").fetchone()[0] == "keep.py"


def test_busy_wal_reader_does_not_admit_over_budget_write(tmp_path):
    index = make_index(tmp_path)
    with closing(sqlite3.connect(index.db_path)) as writer, closing(sqlite3.connect(index.db_path)) as reader:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        reader.execute("BEGIN")
        assert reader.execute("SELECT COUNT(*) FROM payload").fetchone()[0] == 128
        index.max_index_bytes = index._physical_storage_bytes() + 8192
        result = index._reserve_write_budget(str(tmp_path), 65536)
        assert result["success"] is False
        assert result["budget_limited"] is True
        assert result["eviction"]["evicted_paths"] == []
        assert reader.execute("SELECT path FROM files").fetchone()[0] == "keep.py"
        reader.rollback()
