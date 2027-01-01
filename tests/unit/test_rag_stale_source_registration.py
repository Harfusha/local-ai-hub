import hashlib
import sqlite3
import threading
from collections import defaultdict
from contextlib import closing
from unittest.mock import Mock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore


@pytest.mark.parametrize("outcome", ["inventory_stale", "read_uncertain"])
def test_late_source_classification_cannot_invalidate_new_registration(tmp_path, monkeypatch, outcome):
    database = tmp_path / "state.sqlite3"
    root, path = str(tmp_path / "project"), "module.py"
    digest = hashlib.sha256(b"same source").hexdigest()
    with closing(sqlite3.connect(database)) as con, con:
        con.executescript("""
            CREATE TABLE projects(root TEXT,workspace TEXT,registered_at REAL,generation INTEGER,
                phase TEXT,inventory_completed_generation INTEGER,paused INTEGER,status TEXT,retry_after REAL);
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,rag_hash TEXT,needs_hash INTEGER,
                last_accessed_at REAL,centrality_score REAL,size INTEGER);
            CREATE TABLE source_index(root TEXT,path TEXT,content_hash TEXT,text TEXT,text_origin TEXT);
        """)
        con.execute("INSERT INTO projects VALUES(?,?,100,1,'rag',1,0,'queued',0)", (root, "old-workspace"))
        con.execute("INSERT INTO file_refs VALUES(?,?,?,NULL,0,0,0,10)", (root, path, digest))
        con.execute("INSERT INTO source_index VALUES(?,?,?,?,?)", (root, path, digest, "same source", "source"))

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    rag = Mock(spec=RAGStore)
    rag.db_path = "synthetic-index"
    rag.index_fingerprint = "synthetic-fingerprint"
    rag._managed_structural_identity = None
    dispatched = []

    def index_paths_step(*args, **kwargs):
        dispatched.append((args, kwargs))
        return {"success": True, "processed_paths": [], "processed_source_sha256": {},
                "inventory_stale_paths": [path] if outcome == "inventory_stale" else [],
                "read_uncertain_paths": [path]}

    rag.index_paths_step.side_effect = index_paths_step
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.rag, prep.ingest_cache, prep.deterministic = rag, None, None
    prep.cfg = {"rag_files_per_step": 1}
    prep._connect = connect
    prep._db_lock = threading.RLock()
    prep._stats_lock = threading.RLock()
    prep._stats = defaultdict(int)
    prep._yield = lambda: False
    prep._audit_rag_sync_batch = lambda *_a, **_kw: False
    prep._rag_reindex_paths = lambda *_a, **_kw: []
    prep._record_progress = Mock()
    checks = []

    def classify(checked_root, checked_path):
        assert dispatched  # The first registration check and the old index result already happened.
        assert (checked_root, checked_path) == (root, path)
        checks.append(True)
        with closing(connect()) as con, con:
            con.execute("UPDATE projects SET workspace='new-workspace',generation=2 WHERE root=?", (root,))
            con.execute("UPDATE file_refs SET rag_hash=content_hash,needs_hash=0 WHERE root=? AND path=?",
                        (root, path))
        return "inside_regular_file" if outcome == "inventory_stale" else "inaccessible"

    monkeypatch.setattr("local_ai_hub.preprocess.checked_relative_source", classify)
    row = {"root": root, "workspace": "old-workspace", "registered_at": 100,
           "generation": 1, "phase": "rag", "inventory_completed_generation": 1}
    assert prep._step_rag(row) is False
    assert len(dispatched) == len(checks) == 1
    assert dispatched[0][1]["expected_source_sha256"] == {path: digest}
    with closing(connect()) as con:
        ref = con.execute("SELECT content_hash,rag_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                          (root, path)).fetchone()
        source = con.execute("SELECT content_hash,text FROM source_index WHERE root=? AND path=?",
                             (root, path)).fetchone()
        assert tuple(ref) == (digest, digest, 0)
        assert tuple(source) == (digest, "same source")
