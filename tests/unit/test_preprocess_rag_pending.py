import hashlib
import sqlite3
import threading
from contextlib import closing, contextmanager

import pytest

import local_ai_hub.preprocess as preprocess_module
from local_ai_hub import preprocess_lexical
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_cards import _is_safe_vram_budget_admission_rejection


def _seed_source_fts(con, rows):
    con.commit()
    preprocess_lexical.initialize_fts_rows(con, allow_create=True)
    preprocess_lexical.insert_fts_rows(con, rows)


def _create_business_logic_tables(con):
    con.execute("CREATE TABLE project_business_logic_pages(root TEXT NOT NULL, path TEXT NOT NULL, input_digest TEXT NOT NULL, draft_json TEXT NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY(root,path,input_digest))")
    con.execute("CREATE TABLE project_business_logic_terms(root TEXT NOT NULL, term TEXT NOT NULL, path TEXT NOT NULL, input_digest TEXT NOT NULL, PRIMARY KEY(root,term,path,input_digest))")


def test_retryable_vram_budget_rejection_allows_bounded_model_fallback():
    result = {
        "success": False,
        "model": "qwen2.5-coder:7b-instruct-q4_K_M",
        "error": "model preparation admission rejected: vram_budget_after_unload",
        "retryable": True,
    }

    assert _is_safe_vram_budget_admission_rejection(result) is True


@pytest.mark.parametrize("unsafe", [
    {"terminal": True},
    {"outcome_unknown": True},
    {"cleanup_unconfirmed": True},
    {"retryable": False},
])
def test_vram_budget_fallback_never_bypasses_unknown_or_terminal_outcomes(unsafe):
    result = {
        "error": "model preparation admission rejected: vram_budget_after_unload",
        "retryable": True,
        **unsafe,
    }

    assert _is_safe_vram_budget_admission_rejection(result) is False


def test_unrelated_retryable_model_error_does_not_expand_fallback_policy():
    assert _is_safe_vram_budget_admission_rejection({
        "error": "local model inference failed",
        "retryable": True,
    }) is False


def test_rag_pending_batch_does_not_enumerate_entire_inventory(tmp_path):
    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL DEFAULT 0, centrality_score REAL DEFAULT 0.0)")
        con.execute("INSERT INTO file_refs VALUES(?, 'pending.py', 'abc', 0, NULL, 0, 10, 0, 0.0)", (str(tmp_path),))
        con.commit()
    statements = []

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        con.set_trace_callback(statements.append)
        return con

    class StopAfterSelection:
        def semantic_needed(self, root, path):
            raise RuntimeError("selected pending file")

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._connect = connect
    pre._yield = lambda: False
    pre.cfg = {"rag_files_per_step": 1}
    pre.rag = type("EmptyRag", (), {"paths_needing_reindex": lambda *_args, **_kwargs: []})()
    pre.deterministic = StopAfterSelection()

    with pytest.raises(RuntimeError, match="selected pending file"):
        pre._step_rag({"root": str(tmp_path), "workspace": "fixture"})

    assert not any("SELECT path FROM file_refs WHERE root=" in sql for sql in statements)


def test_real_rag_refresh_before_receipt_keeps_new_version_pending(tmp_path, monkeypatch):
    from local_ai_hub.rag import RAGStore

    root = tmp_path / "repo"
    root.mkdir()
    source = root / "file.py"
    old = b"def value(): return 1\n"
    new = b"def value(): return 2\n"
    old_hash = hashlib.sha256(old).hexdigest()
    new_hash = hashlib.sha256(new).hexdigest()
    source.write_bytes(old)
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *args, **kwargs: None)
    workspace = store.workspace_id(str(root))
    row = {"root": str(root), "workspace": workspace}

    def connect():
        con = sqlite3.connect(tmp_path / "pending.sqlite")
        con.row_factory = sqlite3.Row
        return con

    with closing(connect()) as con:
        con.execute("""CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER,
                       rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL)""")
        con.execute("""CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT,
                       text TEXT, text_origin TEXT)""")
        con.execute("INSERT INTO file_refs VALUES(?, 'file.py', ?, 0, NULL, 0, ?, 0, 0)",
                    (str(root), old_hash, len(old)))
        con.execute("INSERT INTO source_index VALUES(?, 'file.py', ?, ?, 'source')",
                    (str(root), old_hash, old.decode()))
        con.commit()

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._stats = {"rag_steps": 0}
    pre._connect, pre._yield = connect, lambda: False
    progress = []
    pre._record_progress = lambda root, count: progress.append(count)
    pre.cfg, pre.deterministic, pre.rag = {"rag_files_per_step": 1}, None, store
    publish = store.index_paths_step

    def refresh_before_receipt(*args, **kwargs):
        result = publish(*args, **kwargs)
        assert result["processed_source_sha256"] == {source.name: old_hash}
        source.write_bytes(new)
        with closing(connect()) as con:
            con.execute("UPDATE file_refs SET content_hash=?", (new_hash,))
            con.execute("UPDATE source_index SET content_hash=?, text=?", (new_hash, new.decode()))
            con.commit()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(store, "index_paths_step", refresh_before_receipt)
        assert pre._step_rag(row)
    with closing(connect()) as con:
        assert tuple(con.execute("SELECT content_hash, rag_hash FROM file_refs").fetchone()) == (new_hash, None)
    assert progress == []
    assert pre._step_rag(row)
    assert progress == [1]
    with closing(connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] == new_hash
    with closing(store._connect()) as con:
        chunk = con.execute("SELECT text FROM chunks WHERE workspace=? AND path=?", (workspace, source.name))
        assert chunk.fetchone()[0].strip() == new.decode().strip()


@pytest.mark.parametrize("change", ["content_hash='new'", "needs_hash=1"])
def test_rag_completion_does_not_mark_a_new_version_as_indexed(tmp_path, change):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "file.py").write_text("new", encoding="utf-8")
    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL DEFAULT 0.0)")
        con.execute("CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT, text TEXT, text_origin TEXT NOT NULL DEFAULT 'unknown')")
        con.execute("INSERT INTO file_refs VALUES(?, 'file.py', 'old', 0, NULL, 0, 3, 0, 0.0)", (str(root),))
        con.execute("INSERT INTO source_index(root, path, content_hash, text) VALUES(?, 'file.py', 'old', 'old')", (str(root),))
        con.commit()

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    class Rag:
        def index_paths_step(self, root, *, workspace, paths, should_yield, content_overrides):
            assert content_overrides == {"file.py": "old"}
            with closing(connect()) as con:
                con.execute(f"UPDATE file_refs SET {change} WHERE root=? AND path='file.py'", (root,))
                con.commit()
            return {"success": True, "processed_paths": paths}

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._stats = {"rag_steps": 0}
    pre._connect, pre._yield = connect, lambda: False
    pre._record_progress = lambda *args: None
    pre.cfg, pre.deterministic, pre.rag = {"rag_files_per_step": 1}, None, Rag()
    assert pre._step_rag({"root": str(root), "workspace": "fixture"})
    with closing(connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] is None


@pytest.mark.parametrize("donor_origin", ["source", "projection", "unknown"])
def test_rag_uses_current_text_and_only_reuses_source_text_from_other_roots(tmp_path, donor_origin):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "file.py").write_text("new", encoding="utf-8")
    digest = hashlib.sha256((root / "file.py").read_bytes()).hexdigest()
    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL DEFAULT 0.0)")
        con.execute("CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT, text TEXT, text_origin TEXT)")
        con.execute("INSERT INTO file_refs VALUES(?, 'file.py', ?, 0, NULL, 0, 3, 0, 0.0)", (str(root), digest))
        con.execute("INSERT INTO source_index VALUES(?, 'file.py', 'old', 'old', 'source')", (str(root),))
        con.execute("INSERT INTO source_index VALUES('donor', 'file.py', ?, 'new', ?)", (digest, donor_origin))
        con.commit()

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    class Rag:
        def index_paths_step(self, root, *, workspace, paths, should_yield, content_overrides):
            expected = {"file.py": "new"} if donor_origin == "source" else None
            assert content_overrides == expected
            return {"preempted": True}

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._stats = {"rag_steps": 0}
    pre._connect, pre._yield = connect, lambda: False
    pre.cfg, pre.deterministic, pre.rag = {"rag_files_per_step": 1}, None, Rag()
    assert pre._step_rag({"root": str(root), "workspace": "fixture"}) is False


@pytest.mark.parametrize("recreate", [True, False, "directory"])
def test_recreated_file_is_not_removed_by_old_rag_batch(tmp_path, recreate):
    root = tmp_path / "repo"
    root.mkdir()
    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL DEFAULT 0.0)")
        con.execute("CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT, text TEXT, text_origin TEXT NOT NULL DEFAULT 'unknown')")
        _create_business_logic_tables(con)
        con.execute("INSERT INTO file_refs VALUES(?, 'file.py', 'old', 0, NULL, 0, 3, 0, 0.0)", (str(root),))
        con.execute("INSERT INTO source_index(root, path, content_hash, text) VALUES(?, 'file.py', 'old', 'old')", (str(root),))
        _seed_source_fts(con, [(str(root), "file.py", "old")])
        con.commit()

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    class Rag:
        def index_paths_step(self, *args, **kwargs):
            if kwargs.get("deleted_paths"):
                assert kwargs["deleted_paths"] == ["file.py"]
                if recreate == "directory":
                    (root / "file.py").mkdir()
                elif recreate:
                    (root / "file.py").write_text("new", encoding="utf-8")
                    with closing(connect()) as con:
                        con.execute("UPDATE file_refs SET content_hash='new', needs_hash=0 WHERE root=?", (str(root),))
                        con.commit()
                if recreate:
                    return {"success": False, "retryable": True, "error_code": "deleted_path_changed_before_publish"}
            return {"success": True, "processed_paths": []}

        def remove_paths(self, **kwargs):
            raise AssertionError("unguarded deletion must not be used for missing files")

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._stats = {"rag_steps": 0}
    pre._connect, pre._yield = connect, lambda: False
    pre._record_progress = lambda *args: None
    pre.cfg, pre.deterministic, pre.rag = {"rag_files_per_step": 1}, None, Rag()
    finished = pre._step_rag({"root": str(root), "workspace": "fixture"})
    assert finished is (not bool(recreate))
    with closing(connect()) as con:
        row = con.execute("SELECT content_hash,needs_hash,rag_hash FROM file_refs").fetchone()
        if recreate:
            assert tuple(row) == (("new", 0, None) if recreate is True else ("old", 1, None))
            assert con.execute("SELECT COUNT(*) FROM source_index").fetchone()[0] == 1
        else:
            assert row is None
            assert con.execute("SELECT COUNT(*) FROM source_index").fetchone()[0] == 0


def test_reference_cleanup_rechecks_reappeared_source(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "file.py").write_text("new content", encoding="utf-8")
    db = tmp_path / "refs.sqlite"
    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    with closing(connect()) as con:
        con.execute("CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,needs_hash INTEGER,rag_hash TEXT)")
        con.execute("CREATE TABLE source_index(root TEXT,path TEXT,content_hash TEXT,text TEXT, text_origin TEXT NOT NULL DEFAULT 'unknown')")
        con.execute("INSERT INTO file_refs VALUES(?, 'file.py', 'old', 0, 'old')", (str(root),))
        con.execute("INSERT INTO source_index(root, path, content_hash, text) VALUES(?, 'file.py', 'old', 'old')", (str(root),))
        con.commit()
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep._db_lock = threading.RLock()
    prep._connect = connect
    prep._reconcile_missing_reference_rows(
        root=str(root), missing=["file.py"], existence={"file.py": "missing"}, pending_hashes={"file.py": "old"},
    )
    with closing(connect()) as con:
        assert tuple(con.execute("SELECT content_hash,needs_hash,rag_hash FROM file_refs").fetchone()) == ("old", 1, None)
        assert con.execute("SELECT 1 FROM source_index WHERE path='file.py'").fetchone()


def test_stale_rag_refs_are_invalidated_in_bounded_write_batches(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    old_hash = hashlib.sha256(b"old").hexdigest()
    new_hash = hashlib.sha256(b"new").hexdigest()
    count = 17
    names = [f"file_{index:02}.py" for index in range(count)]
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("new", encoding="utf-8")
    assert preprocess_module.checked_relative_source(root, names[0]) == "inside_regular_file"
    assert hashlib.sha256((root / names[0]).read_bytes()).hexdigest() != old_hash

    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL DEFAULT 0.0)")
        con.execute("CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT, text TEXT, text_origin TEXT NOT NULL DEFAULT 'unknown')")
        con.executemany(
            "INSERT INTO file_refs VALUES(?, ?, ?, 0, ?, 0, 3, 0, 0.0)",
            [(str(root), name, old_hash, None) for name in names],
        )
        con.executemany(
            "INSERT INTO source_index(root, path, content_hash, text) VALUES(?, ?, ?, 'old')",
            [(str(root), name, old_hash) for name in names],
        )
        _seed_source_fts(con, [(str(root), name, "old") for name in names])
        con.commit()

    statements = []

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        con.set_trace_callback(statements.append)
        return con

    class Rag:
        def index_paths_step(self, *args, **kwargs):
            return {"success": True, "processed_paths": []}

        def remove_paths(self, **kwargs):
            return None

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._stats = {"rag_steps": 0}
    pre._connect, pre._yield = connect, lambda: False
    pre._record_progress = lambda *args: None
    pre.repo_tools = type("RepoTools", (), {"_read_snapshot": lambda self, path: (new_hash, None)})()
    pre.cfg, pre.deterministic, pre.rag = {"rag_files_per_step": count}, None, Rag()
    pre._audit_rag_sync_batch = lambda *args, **kwargs: None

    with closing(connect()) as con:
        pending_count = con.execute(
            "SELECT COUNT(*) FROM file_refs WHERE root=? AND needs_hash=0 "
            "AND content_hash<>'' AND COALESCE(rag_hash,'')<>content_hash",
            (str(root),),
        ).fetchone()[0]
    assert pending_count == count

    batch_sizes = []
    write_transaction = preprocess_module.write_transaction

    @contextmanager
    def track_write_transaction(con, **kwargs):
        start = len(statements)
        with write_transaction(con, **kwargs) as active_con:
            yield active_con
        if kwargs.get("rollback_label") == "preprocessor stale unwatched refs":
            batch_sizes.append(sum("UPDATE file_refs SET needs_hash=1" in sql for sql in statements[start:]))

    monkeypatch.setattr(preprocess_module, "write_transaction", track_write_transaction)

    assert pre._step_rag({"root": str(root), "workspace": "fixture"})
    with closing(connect()) as con:
        refs = con.execute("SELECT needs_hash,rag_hash FROM file_refs ORDER BY path").fetchall()
        assert [tuple(row) for row in refs] == [(1, None)] * count
        assert con.execute("SELECT COUNT(*) FROM source_index").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM source_fts").fetchone()[0] == 0
    assert batch_sizes == [8, 8, 1]


def test_checked_relative_source_classifications(tmp_path):
    from local_ai_hub.preprocess import checked_relative_source

    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    (root / "regular.py").write_text("code", encoding="utf-8")
    (root / "subdir").mkdir()

    # Regular file
    assert checked_relative_source(root, "regular.py") == "inside_regular_file"
    # Missing file
    assert checked_relative_source(root, "nonexistent.py") == "missing"
    # Directory
    assert checked_relative_source(root, "subdir") == "directory"
    # Rooted / parent escapes
    assert checked_relative_source(root, "../outside/secret.txt") == "escaped"
    assert checked_relative_source(root, str(outside / "secret.txt")) == "escaped"

    # Symlink pointing outside root
    symlink_out = root / "symlink_out.py"
    try:
        symlink_out.symlink_to(outside / "secret.txt")
        assert checked_relative_source(root, "symlink_out.py") == "escaped"
    except OSError:
        pass


def test_rag_cleanup_escaped_path_removes_ref_safely(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("secret", encoding="utf-8")

    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL DEFAULT 0.0)")
        con.execute("CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT, text TEXT, text_origin TEXT NOT NULL DEFAULT 'unknown')")
        _create_business_logic_tables(con)
        con.execute("INSERT INTO file_refs VALUES(?, 'escaped.py', 'old', 0, NULL, 0, 3, 0, 0.0)", (str(root),))
        con.execute("INSERT INTO source_index(root, path, content_hash, text) VALUES(?, 'escaped.py', 'old', 'old')", (str(root),))
        _seed_source_fts(con, [(str(root), "escaped.py", "old")])
        con.commit()

    symlink_escaped = root / "escaped.py"
    try:
        symlink_escaped.symlink_to(secret)
    except OSError:
        pass

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    class Rag:
        def index_paths_step(self, *args, **kwargs):
            return {"success": True, "processed_paths": []}

        def remove_paths(self, **kwargs):
            pass

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._stats = {"rag_steps": 0}
    pre._connect, pre._yield = connect, lambda: False
    pre._record_progress = lambda *args: None
    pre.cfg, pre.deterministic, pre.rag = {"rag_files_per_step": 1}, None, Rag()
    assert pre._step_rag({"root": str(root), "workspace": "fixture"})
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM file_refs").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM source_index").fetchone()[0] == 0


def connect_idle_rag(db):
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return con


def test_rag_idle_skips_full_inventory_scan_when_digest_matches(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL DEFAULT 0.0)")
        con.execute("CREATE TABLE file_refs_revision(root TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0)")
        con.execute("CREATE TABLE projects(root TEXT, phase TEXT, status TEXT, updated_at REAL)")
        con.execute("INSERT INTO file_refs VALUES(?, 'a.py', 'h1', 0, 'h1', 0, 10, 0, 0.0)", (str(root),))
        con.execute("INSERT INTO file_refs_revision VALUES(?, 1)", (str(root),))
        con.execute("INSERT INTO projects VALUES(?, 'rag', 'running', 0)", (str(root),))
        con.commit()

    prune_calls = []

    class MockRag:
        coverage_observed = True
        generation = 1

        def workspace_stats(self, workspaces, *, include_vector_coverage=True):
            if self.coverage_observed:
                return {workspaces[0]: {
                    "coverage_observed": True, "files": 1, "chunks": 1,
                    "chunked_files": 1, "index_generation": self.generation,
                }}
            return {workspaces[0]: {"coverage_observed": False, "index_generation": 0}}

        def indexed_paths(self, workspace, paths):
            return set(paths)

        def prune_missing(self, root, workspace, all_paths, **_kwargs):
            prune_calls.append(len(all_paths))
            return 0

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._stats_lock = threading.RLock()
    pre._stats = {}
    pre._rag_inventory_digests = {}
    pre._connect = lambda: connect_idle_rag(db)
    pre._yield = lambda: False
    pre.cfg = {"rag_idle_audit_cadence_seconds": 300.0}
    pre.deterministic = None
    pre.rag = MockRag()
    pre._set_project = lambda r, **kwargs: None

    # First call: no pending files, runs full audit and records digest
    assert pre._step_rag({"root": str(root), "workspace": "ws"})
    assert len(prune_calls) == 1
    assert prune_calls[0] == 1

    # Second call: digest unchanged, cadence fresh -> skips full audit/prune
    assert pre._step_rag({"root": str(root), "workspace": "ws"})
    assert len(prune_calls) == 1  # No additional prune call

    # Third call: bump revision -> full audit triggers
    with closing(sqlite3.connect(db)) as con:
        con.execute("UPDATE file_refs_revision SET revision=2 WHERE root=?", (str(root),))
        con.commit()
    assert pre._step_rag({"root": str(root), "workspace": "ws"})
    assert len(prune_calls) == 2

    # Fourth call: force_refresh -> full audit triggers
    assert pre._step_rag({"root": str(root), "workspace": "ws", "force_refresh": 1})
    assert len(prune_calls) == 3

    # Unknown generation cannot be cached as measured zero to skip an idle audit.
    pre.rag.generation = None
    assert pre._step_rag({"root": str(root), "workspace": "ws"})
    assert len(prune_calls) == 4
    assert pre._step_rag({"root": str(root), "workspace": "ws"})
    assert len(prune_calls) == 5

    # Unknown RAG coverage cannot be cached as measured zero to skip an idle audit.
    pre.rag.coverage_observed = False
    assert pre._step_rag({"root": str(root), "workspace": "ws"})
    assert len(prune_calls) == 6
    assert pre._step_rag({"root": str(root), "workspace": "ws"})
    assert len(prune_calls) == 7



@pytest.mark.parametrize("change", [
    "workspace", "registered_at", "db_path", "index_fingerprint",
    "generation", "inventory_completed_generation", "inventory_request_generation",
])
def test_idle_rag_audit_does_not_cross_index_identity(tmp_path, change):
    root = str(tmp_path)
    db = tmp_path / "references.sqlite"
    with closing(connect_idle_rag(db)) as con, con:
        con.execute("CREATE TABLE file_refs(root, path, content_hash, needs_hash, rag_hash, "
                    "last_accessed_at, size, updated_at, centrality_score)")
        con.execute("CREATE TABLE file_refs_revision(root, revision)")
        con.execute("INSERT INTO file_refs_revision VALUES(?,1)", (root,))
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, workspace TEXT, registered_at REAL, "
                    "generation INTEGER, inventory_completed_generation INTEGER, phase TEXT, "
                    "status TEXT, paused INTEGER, retry_after REAL, updated_at REAL)")
        con.execute("INSERT INTO projects VALUES(?, 'ws', 1, 1, 1, 'rag', 'running', 0, 0, 0)", (root,))
        con.execute("ALTER TABLE projects ADD COLUMN inventory_request_generation INTEGER DEFAULT 1")
        con.executemany("INSERT INTO file_refs VALUES(?,?,'h',0,'h',0,1,0,0)",
                        [(root, f"{i:03}.py") for i in range(129)])

    audited = []
    pruned = []

    class Store:
        db_path = "first.sqlite"
        index_fingerprint = "initial"

        def indexed_paths(self, *, workspace, paths):
            audited.append((workspace, paths[0]))
            return set(paths)

        def workspace_stats(self, workspaces):
            return {workspaces[0]: {"coverage_observed": True, "files": 129, "chunks": 129,
                                    "chunked_files": 129, "index_generation": 1}}

        def prune_missing(self, root, workspace, paths, **kwargs):
            pruned.append(workspace)
            return 0

    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep._db_lock = threading.RLock()
    prep._connect = lambda: connect_idle_rag(db)
    prep._yield = lambda: False
    prep._set_project = lambda *args, **kwargs: None
    prep.cfg = {"rag_idle_audit_cadence_seconds": 300.0}
    prep.deterministic = None
    prep.rag = Store()

    def audit_step():
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET phase='rag' WHERE phase='files'")
            row = dict(con.execute("SELECT * FROM projects WHERE root=?", (root,)).fetchone())
        assert prep._step_rag(row)
        return row

    for _ in range(3):
        row = audit_step()
    assert pruned == ["ws"]
    assert audited[-1] == ("ws", "000.py")
    if change in row:
        with closing(prep._connect()) as con, con:
            con.execute(f"UPDATE projects SET {change}=? WHERE root=?",
                        ("new" if change == "workspace" else 2, root))
    else:
        setattr(prep.rag, change, "changed")
    audited.clear()
    for _ in range(4):
        row = audit_step()
    if change == "inventory_request_generation":
        assert audited[0] == ("ws", "128.py")
        assert pruned == ["ws"]
    else:
        assert audited[0] == (row["workspace"], "000.py")
        assert pruned == ["ws", row["workspace"]]


def test_rag_idle_detects_lost_chunk_inventory_inside_audit_cadence(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL)")
        con.execute("CREATE TABLE file_refs_revision(root TEXT PRIMARY KEY, revision INTEGER)")
        con.execute("INSERT INTO file_refs VALUES(?, 'a.py', 'h1', 0, 'h1', 0, 10, 0, 0)", (str(root),))
        con.execute("INSERT INTO file_refs_revision VALUES(?, 1)", (str(root),))
        con.commit()

    class Rag:
        def __init__(self):
            self.chunks = 2
            self.prune_calls = 0

        def workspace_stats(self, workspaces, *, include_vector_coverage=True):
            return {workspaces[0]: {"coverage_observed": True,
                                    "files": 1 if self.chunks else 0, "chunks": self.chunks,
                                        "chunked_files": 1 if self.chunks else 0,
                                        "index_generation": 1 if self.chunks else 2}}

        def indexed_paths(self, *, workspace, paths):
            return set(paths) if self.chunks else set()

        def prune_missing(self, root, workspace, all_paths, **_kwargs):
            self.prune_calls += 1
            return 0

        def index_paths_step(self, *_args, **_kwargs):
            return {"preempted": True}

    rag = Rag()
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep._db_lock = threading.RLock()
    prep._stats_lock = threading.RLock()
    prep._stats = {"rag_steps": 0}
    prep._rag_inventory_digests = {}
    prep._connect = lambda: connect_idle_rag(db)
    prep._yield = lambda: False
    prep.cfg = {"rag_idle_audit_cadence_seconds": 300.0}
    prep.deterministic = None
    prep.rag = rag
    prep._set_project = lambda *args, **kwargs: None
    assert prep._step_rag({"root": str(root), "workspace": "ws"})
    assert rag.prune_calls == 1
    assert prep._step_rag({"root": str(root), "workspace": "ws"})
    assert rag.prune_calls == 1
    rag.chunks = 0
    assert prep._step_rag({"root": str(root), "workspace": "ws"}) is False
    assert rag.prune_calls == 1  # Missing index triggers rag_hash invalidation instead of false DONE.
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] is None


def test_rag_marks_policy_excluded_paths_complete_to_avoid_retry_loop(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "excluded.py").write_text("excluded", encoding="utf-8")
    digest = hashlib.sha256((root / "excluded.py").read_bytes()).hexdigest()
    db = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(db)) as con:
        con.execute(
            "CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER, "
            "rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL, centrality_score REAL DEFAULT 0.0)"
        )
        con.execute("CREATE TABLE source_index(root TEXT, path TEXT, content_hash TEXT, text TEXT, text_origin TEXT)")
        con.execute(
            "INSERT INTO file_refs VALUES(?, 'excluded.py', ?, 0, NULL, 0, 8, 0, 0.0)",
            (str(root), digest),
        )
        con.commit()

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    class Rag:
        def index_paths_step(self, _root, *, workspace, paths, **_kwargs):
            return {"success": True, "processed_paths": [], "policy_deleted_paths": paths}

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock, pre._stats_lock = threading.RLock(), threading.RLock()
    pre._stats = {"rag_steps": 0}
    pre._connect, pre._yield = connect, lambda: False
    pre._record_progress = lambda *_args: None
    pre.cfg, pre.deterministic, pre.rag = {"rag_files_per_step": 1}, None, Rag()

    assert pre._step_rag({"root": str(root), "workspace": "fixture"})
    with closing(connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] == digest
