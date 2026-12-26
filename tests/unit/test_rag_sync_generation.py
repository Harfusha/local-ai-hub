import sqlite3
import threading
from contextlib import closing

import pytest

from local_ai_hub.preprocess_storage import PreprocessStorageMixin


class Registry(PreprocessStorageMixin):
    def __init__(self, path):
        self.path = path
        self._db_lock = threading.RLock()
        self.fail = False

    def _connect(self):
        return sqlite3.connect(self.path)

    def _rebalance_processing_slots(self, con):
        if self.fail:
            raise RuntimeError("interrupted")


def registry(tmp_path):
    path = tmp_path / "registry.sqlite3"
    with closing(sqlite3.connect(path)) as con, con:
        con.executescript("""
            CREATE TABLE file_refs(root TEXT, rag_hash TEXT);
            CREATE TABLE hot_query_state(root TEXT);
            CREATE TABLE task_capsules(root TEXT);
            CREATE TABLE projects(root TEXT, paused INTEGER, phase TEXT, status TEXT,
                retry_after INTEGER, next_check_at INTEGER, updated_at REAL);
            CREATE TABLE structural_rag_routes(root TEXT, active_profile TEXT);
            INSERT INTO structural_rag_routes VALUES ('managed', 'structural_e5');
            INSERT INTO file_refs VALUES ('legacy', 'old'), ('managed', 'keep');
            INSERT INTO projects VALUES ('legacy', 0, 'complete', 'complete', 0, 0, 0);
        """)
    return Registry(path)


def hashes(reg):
    with closing(sqlite3.connect(reg.path)) as con:
        return dict(con.execute("SELECT root, rag_hash FROM file_refs"))


def test_reset_once_per_effective_generation(tmp_path):
    reg = registry(tmp_path)
    reg._invalidate_rag_sync_state(legacy_only=True, fingerprint="B", reset_required=True)
    assert hashes(reg) == {"legacy": None, "managed": "keep"}
    with closing(sqlite3.connect(reg.path)) as con, con:
        con.execute("UPDATE file_refs SET rag_hash='new' WHERE root='legacy'")
    reg._invalidate_rag_sync_state(legacy_only=True, fingerprint="B", reset_required=True)
    assert hashes(reg)["legacy"] == "new"
    reg._invalidate_rag_sync_state(legacy_only=True, fingerprint="A", reset_required=False)
    assert hashes(reg)["legacy"] is None


def test_failed_reset_does_not_acknowledge_generation(tmp_path):
    reg = registry(tmp_path)
    reg.fail = True
    with pytest.raises(RuntimeError, match="interrupted"):
        reg._invalidate_rag_sync_state(legacy_only=True, fingerprint="B", reset_required=True)
    assert hashes(reg)["legacy"] == "old"
    reg.fail = False
    reg._invalidate_rag_sync_state(legacy_only=True, fingerprint="B", reset_required=True)
    assert hashes(reg)["legacy"] is None


def test_matching_initial_generation_preserves_sync(tmp_path):
    reg = registry(tmp_path)
    reg._invalidate_rag_sync_state(legacy_only=True, fingerprint="A", reset_required=False)
    assert hashes(reg) == {"legacy": "old", "managed": "keep"}
