import hashlib
import sqlite3
import threading
from contextlib import closing

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError


@pytest.mark.parametrize("raises", [False, True])
def test_rag_timeout_shrinks_next_batch_without_confirming_unpublished_paths(tmp_path, raises):
    root = str(tmp_path)
    old_hash = hashlib.sha256(b"abc").hexdigest()
    new_hash = hashlib.sha256(b"newer").hexdigest()

    def connect():
        db = sqlite3.connect(tmp_path / "inventory.sqlite")
        db.row_factory = sqlite3.Row
        return db

    with closing(connect()) as db:
        db.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, "
                   "rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL)")
        db.execute("CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT, text TEXT, "
                   "text_origin TEXT NOT NULL DEFAULT 'unknown')")
        for path in ("a.py", "b.py"):
            (tmp_path / path).write_text("abc", encoding="utf-8")
            db.execute("INSERT INTO file_refs VALUES(?,?,?,0,NULL,0,3,0,0)", (root, path, old_hash))
            db.execute("INSERT INTO source_index(root,path,content_hash,text) VALUES(?,?,?,'abc')", (root, path, old_hash))
        db.commit()

    batches = []

    class Index:
        def __init__(self):
            self.published = set()

        def indexed_paths(self, *, workspace, paths):
            return self.published.intersection(paths)

        def index_paths_step(self, root, *, paths, **kwargs):
            batches.append(list(paths))
            if len(batches) == 1:
                changed_path = paths[0]
                (tmp_path / changed_path).write_text("newer", encoding="utf-8")
                with closing(connect()) as db:
                    db.execute(
                        "UPDATE file_refs SET content_hash=?, size=5 WHERE root=? AND path=?",
                        (new_hash, root, changed_path),
                    )
                    db.execute(
                        "UPDATE source_index SET content_hash=?, text=? WHERE root=? AND path=?",
                        (new_hash, "newer", root, changed_path),
                    )
                    db.commit()
                if raises:
                    raise TimeoutError("publication timeout")
                return {"success": False, "partial": True, "processed_paths": paths[:1],
                        "retryable": True, "error_code": "TimeoutError", "retry_after_seconds": 5}
            self.published.update(paths)
            return {"success": True, "processed_paths": paths}

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._stats = {"rag_steps": 0}
    pre._connect, pre._yield = connect, lambda: False
    pre._learned_priority_paths = lambda root: ()
    progress = []
    pre._record_progress = lambda root, count: progress.append(count)
    pre.cfg, pre.deterministic, pre.rag = {"rag_files_per_step": 2}, None, Index()
    project = {"root": root, "workspace": "fixture"}
    with pytest.raises(TimeoutError if raises else _RetryablePreprocessingError) as first_error:
        pre._step_rag(project)
    if not raises:
        assert first_error.value.retry_after_seconds == 5
        assert first_error.value.error_code == "TimeoutError"
    assert not progress
    with closing(connect()) as db:
        assert db.execute("SELECT COUNT(*) FROM file_refs WHERE rag_hash IS NULL").fetchone()[0] == 2
        query = "SELECT content_hash, rag_hash FROM file_refs WHERE root=? AND path=?"
        changed = (root, batches[0][0])
        assert tuple(db.execute(query, changed).fetchone()) == (new_hash, None)
    assert pre._step_rag(project)
    assert pre._step_rag(project)
    with closing(connect()) as db:
        assert tuple(db.execute(query, changed).fetchone()) == (new_hash, new_hash)
    assert [len(paths) for paths in batches] == [2, 1, 1]
    assert sorted(batches[1] + batches[2]) == ["a.py", "b.py"]
    assert progress == [1, 1]
