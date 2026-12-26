import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError


def test_completed_reference_is_requeued_when_rag_rows_are_missing(tmp_path):
    database = tmp_path / "preprocess.sqlite"

    def connect():
        connection = sqlite3.connect(database)
        connection.row_factory = sqlite3.Row
        return connection

    with closing(connect()) as connection:
        connection.execute("""CREATE TABLE file_refs (
            root, path, content_hash, needs_hash, rag_hash, updated_at,
            last_accessed_at, centrality_score, size)""")
        connection.execute(
            "INSERT INTO file_refs VALUES ('root','a.py','hash',0,'hash',0,0,0,1)"
        )
        connection.commit()
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.cfg = {"rag_files_per_step": 1}
    pre._db_lock = threading.RLock()
    pre._stats_lock = threading.Lock()
    pre._stats = {"rag_steps": 0}
    pre._connect = connect
    pre._yield = lambda: False
    pre.deterministic = None
    pre._rag_reindex_paths = lambda *args, **kwargs: []
    pre.rag = SimpleNamespace(
        indexed_paths=lambda **kwargs: set(),
        indexed_lexical_paths=lambda **kwargs: set(),
        index_paths_step=lambda *args, **kwargs: {"success": False, "retryable": True},
    )
    with pytest.raises(_RetryablePreprocessingError):
        pre._step_rag({"root": "root", "workspace": "workspace"})
    with closing(connect()) as connection:
        assert connection.execute("SELECT rag_hash FROM file_refs").fetchone()[0] is None


def test_audit_visits_every_page_before_finishing(tmp_path):
    database = tmp_path / "preprocess.sqlite"

    def connect():
        connection = sqlite3.connect(database)
        connection.row_factory = sqlite3.Row
        return connection

    with closing(connect()) as connection:
        connection.execute("""CREATE TABLE file_refs (
            root, path, content_hash, needs_hash, rag_hash, updated_at)""")
        connection.executemany(
            "INSERT INTO file_refs VALUES ('root',?,'hash',0,'hash',0)",
            [("a.py",), ("b.py",), ("c.py",)],
        )
        connection.commit()
    visited = []
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.cfg = {}
    pre._db_lock = threading.RLock()
    pre._connect = connect
    pre.deterministic = None
    pre.rag = SimpleNamespace(
        indexed_paths=lambda *, paths, **kwargs: visited.extend(paths) or set(paths),
        indexed_lexical_paths=lambda **kwargs: set(),
    )
    original = pre.rag.indexed_paths
    def failed_read(**kwargs):
        raise RuntimeError("RAG unavailable")
    pre.rag.indexed_paths = failed_read
    with pytest.raises(RuntimeError, match="RAG unavailable"):
        pre._audit_rag_sync_batch("root", "workspace", limit=2)
    pre.rag.indexed_paths = original
    assert pre._audit_rag_sync_batch("root", "workspace", limit=2)
    assert not pre._audit_rag_sync_batch("root", "workspace", limit=2)
    assert visited == ["a.py", "b.py", "c.py"]
