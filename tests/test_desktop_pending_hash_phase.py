import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor


def _preprocessor(db_path, root, *, rows):
    with closing(sqlite3.connect(db_path)) as con:
        con.execute(
            """CREATE TABLE file_refs(
                root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER,
                rag_hash TEXT, last_accessed_at REAL DEFAULT 0,
                size INTEGER DEFAULT 1, updated_at REAL DEFAULT 0,
                centrality_score REAL DEFAULT 0
            )"""
        )
        con.execute("CREATE TABLE file_refs_revision(root TEXT, revision INTEGER)")
        con.executemany(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash) VALUES(?,?,?,?,?)",
            [(root, path, content_hash, needs_hash, rag_hash)
             for path, content_hash, needs_hash, rag_hash in rows],
        )
        con.execute("INSERT INTO file_refs_revision VALUES(?, 1)", (root,))
        con.commit()

    def connect():
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        return con

    projects = []
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._connect = connect
    pre._yield = lambda: False
    pre.cfg = {"rag_files_per_step": 8}
    pre._learned_priority_paths = lambda _root: ()
    pre._rag_reindex_paths = lambda *_args, **_kwargs: []
    pre._set_project = lambda project_root, **changes: projects.append((project_root, changes))
    pre.rag = SimpleNamespace(indexed_paths=lambda *, paths, **_kwargs: set(paths),
                              indexed_lexical_paths=lambda **_kwargs: set())
    pre._audit_rag_sync_batch = lambda *_args, **_kwargs: False
    pre.deterministic = None
    pre._rag_inventory_digests = {}
    pre._rag_batch_limits = {root: 2}
    pre._rag_batch_successes = {root: 3}
    return pre, projects


def test_rag_no_pending_batch_resumes_hash_phase_for_unhashed_refs(tmp_path):
    root = str(tmp_path / "repo")
    db_path = tmp_path / "index.sqlite"
    pre, projects = _preprocessor(
        db_path,
        root,
        rows=[
            (f"src/{index}.py", f"old-{index}", 1, None)
            for index in range(736)
        ] + [
            (f"done/{index}.py", f"hash-{index}", 0, f"hash-{index}")
            for index in range(684)
        ],
    )

    assert pre._step_rag({"root": root, "workspace": "workspace"}) is True

    assert projects == [(root, {"phase": "hash"})]
    assert pre._rag_batch_limits == {}
    assert pre._rag_batch_successes == {}


def test_rag_no_pending_batch_does_not_rehash_empty_hash_rows(tmp_path):
    root = str(tmp_path / "repo")
    db_path = tmp_path / "index.sqlite"
    pre, projects = _preprocessor(
        db_path,
        root,
        rows=[("unreadable.py", "", 0, None)],
    )
    pre._stats_lock = threading.RLock()
    pre.rag = type("EmptyRag", (), {"prune_missing": lambda *_args, **_kwargs: 0})()

    assert pre._step_rag({"root": root, "workspace": "workspace"}) is True

    assert all(changes.get("phase") != "hash" for _, changes in projects)


def test_file_card_phases_resume_hash_before_processing_cards(tmp_path):
    db_path = tmp_path / "index.sqlite"
    root = str(tmp_path / "repo")
    with closing(sqlite3.connect(db_path)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, needs_hash INTEGER)")
        con.execute("INSERT INTO file_refs VALUES(?, 1)", (root,))
        con.commit()

    def connect():
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        return con

    for phase, enrich_enabled in (("files", False), ("file_card_enrichment", True)):
        projects = []
        pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
        pre._db_lock = threading.RLock()
        pre._connect = connect
        pre.cfg = {}
        pre.config = {"background_gpu": {"file_batch_size": 16}}
        pre._file_card_enrichment_enabled = lambda enabled=enrich_enabled: enabled
        pre._find_next_files = lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("file-card work ran before pending hashes")
        )
        pre._set_project = lambda project_root, **changes: projects.append((project_root, changes))

        assert pre._step_file_card({"root": root, "phase": phase}) is True
        assert projects == [(root, {"phase": "hash"})]
