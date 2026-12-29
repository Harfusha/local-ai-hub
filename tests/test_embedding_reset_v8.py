from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from tools.embedding_reset import (
    EmbeddingResetMigrationError, apply_embedding_reset,
    restore_embedding_reset_backup, verify_embedding_reset,
)


def _db(path: Path, ddl: str, rows: str) -> None:
    with closing(sqlite3.connect(path)) as con:
        con.executescript(ddl)
        con.executescript(rows)
        con.commit()


def _make_store(path, value):
    with closing(sqlite3.connect(path)) as con:
        con.execute("CREATE TABLE example (value TEXT)")
        con.execute("INSERT INTO example VALUES (?)", (value,))
        con.commit()


def _value(path):
    with closing(sqlite3.connect(path)) as con:
        return con.execute("SELECT value FROM example").fetchone()[0]


def _restore_pair(tmp_path):
    state = tmp_path / "state"
    backup = tmp_path / "state.embedding-reset-v8.0-123"
    state.mkdir()
    backup.mkdir()
    names = ["rag.sqlite3", "cache.sqlite3"]
    (backup / "manifest.json").write_text(
        json.dumps({"format": 1, "migration": "8.0", "databases": names}),
        encoding="utf-8",
    )
    for name in names:
        _make_store(state / name, "live")
        _make_store(backup / name, "old")
    return state, backup, names


@pytest.mark.parametrize("missing", [False, True])
def test_restore_rolls_back_late_publish_error(tmp_path, monkeypatch, missing):
    state, backup, names = _restore_pair(tmp_path)
    first, second = [state / name for name in names]
    if missing:
        first.unlink()
    else:
        first.with_name(first.name + "-shm").write_bytes(b"original")
    replace = os.replace

    def fail_second(source, target):
        if target == second and "staged" in source.parts:
            assert _value(first) == "old"
            raise OSError("second publish failed")
        replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_second)
        with pytest.raises(OSError, match="second publish failed"):
            restore_embedding_reset_backup(state, backup)
    if missing:
        assert not first.exists()
    else:
        assert first.with_name(first.name + "-shm").read_bytes() == b"original"
        assert _value(first) == "live"
    assert _value(second) == "live"
    assert [_value(backup / name) for name in names] == ["old", "old"]
    restore_embedding_reset_backup(state, backup)
    assert [_value(state / name) for name in names] == ["old", "old"]
    assert set(tmp_path.iterdir()) == {state, backup}


def test_retry_interrupted_restore(tmp_path, monkeypatch):
    state, backup, names = _restore_pair(tmp_path)
    child = """
import os, sys
from pathlib import Path
from tools.embedding_reset import restore_embedding_reset_backup
state = Path(sys.argv[1])
replace = os.replace
def interrupt(source, target):
    replace(source, target)
    if target == state / 'rag.sqlite3' and 'staged' in source.parts:
        os._exit(73)
os.replace = interrupt
restore_embedding_reset_backup(state, sys.argv[2])
"""
    result = subprocess.run(
        [sys.executable, "-c", child, str(state), str(backup)],
        cwd=Path(__file__).resolve().parents[1], timeout=30,
    )
    assert result.returncode == 73
    assert [_value(state / name) for name in names] == ["old", "live"]
    recovery, = set(tmp_path.iterdir()) - {state, backup}
    assert _value(recovery / "original" / names[0]) == "live"
    unrelated = recovery / "keep.txt"
    unrelated.write_text("keep", encoding="utf-8")

    def fail_restage(*args):
        raise OSError("retry failed")

    with monkeypatch.context() as patch:
        patch.setattr("tools.embedding_reset._restore_database", fail_restage)
        with pytest.raises(OSError, match="retry failed"):
            restore_embedding_reset_backup(state, backup)
    assert [_value(state / name) for name in names] == ["live", "live"]
    restore_embedding_reset_backup(state, backup)
    assert [_value(state / name) for name in names] == ["old", "old"]
    assert [_value(backup / name) for name in names] == ["old", "old"]
    assert unrelated.read_text(encoding="utf-8") == "keep"


def test_restore_retains_originals_on_rollback_failure(tmp_path, monkeypatch):
    state, backup, names = _restore_pair(tmp_path)
    replace = os.replace

    def fail_publish_and_rollback(source, target):
        if target == state / names[1] and "staged" in source.parts:
            raise OSError("publish failed")
        if target == state / names[0] and "original" in source.parts:
            raise OSError("rollback failed")
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail_publish_and_rollback)
    with pytest.raises(RuntimeError, match="rollback failed") as error:
        restore_embedding_reset_backup(state, backup)
    recovery, = set(tmp_path.iterdir()) - {state, backup}
    assert str(recovery) in str(error.value)
    assert "publish failed" in str(error.value)
    assert _value(recovery / "original" / names[0]) == "live"
    assert _value(state / names[1]) == "live"
    assert [_value(backup / name) for name in names] == ["old", "old"]


def _state(root: Path) -> None:
    _db(root / "rag.sqlite3", """
        CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER,content_hash TEXT,text TEXT,embedding TEXT NOT NULL,embedding_space TEXT NOT NULL);
        CREATE TABLE content_rag_chunks(content_hash TEXT,embedding_space TEXT,chunk_index INTEGER,chunk_text TEXT,embedding_blob BLOB NOT NULL,created_at REAL);
        CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE files(workspace TEXT,path TEXT,mtime_ns INTEGER,size INTEGER,content_hash TEXT);
        CREATE TABLE project_file_owners(workspace TEXT,root TEXT,path TEXT);
    """, """
        INSERT INTO chunks VALUES('w','a.py',0,'h','preserve text','[0.1,0.2]','old-space');
        INSERT INTO content_rag_chunks VALUES('h','old-space',0,'preserve content',X'010203',1);
        INSERT INTO content_rag_chunks VALUES('h','other-space',0,'preserve content',X'040506',1);
        INSERT INTO rag_meta VALUES('index_fingerprint','old-fingerprint');
        INSERT INTO rag_meta VALUES('workspace_embedding_space:w','old-space');
        INSERT INTO rag_meta VALUES('workspace_reindex_target:w','older-space');
        INSERT INTO files VALUES('w','a.py',1,14,'h');
        INSERT INTO project_file_owners VALUES('w','C:/repo','a.py');
    """)
    _db(root / "cache.sqlite", "CREATE TABLE cache_entries(namespace TEXT,cache_key TEXT,value_json TEXT,created_at REAL,accessed_at REAL,hits INTEGER);", """
        INSERT INTO cache_entries VALUES('7.0.0:embeddings','e','[0.1,0.2]',1,1,0);
        INSERT INTO cache_entries VALUES('7.0.0:commands','keep','{\"ok\":true}',1,1,0);
    """)
    _db(root / "semantic-cache.sqlite3", "CREATE TABLE semantic_entries(id INTEGER PRIMARY KEY,scope_key TEXT,query_hash TEXT,query_text TEXT,vector_blob BLOB NOT NULL,value_json TEXT,created_at REAL,accessed_at REAL,hits INTEGER);", """
        INSERT INTO semantic_entries VALUES(1,'s','q','query',X'010203','{\"answer\":1}',1,1,0);
    """)
    _db(root / "agent_state.sqlite", "CREATE TABLE agent_memory_records(id TEXT PRIMARY KEY,content TEXT); CREATE TABLE agent_memory_embeddings(record_id TEXT,embedding BLOB,created_at REAL,embedding_space_id TEXT,model_name TEXT,dimension INTEGER);", """
        INSERT INTO agent_memory_records VALUES('m','preserve memory');
        INSERT INTO agent_memory_embeddings VALUES('m',X'010203',1,'old-space','fixed-model',2);
    """)


def _preprocess_state(root: Path) -> None:
    _db(root / "preprocess.sqlite3", """
        CREATE TABLE file_refs(root TEXT,path TEXT,rag_hash TEXT);
        CREATE TABLE hot_query_state(root TEXT,query TEXT,revision_hash TEXT,updated_at REAL);
        CREATE TABLE task_capsules(root TEXT,query TEXT,revision_hash TEXT,capsule_json TEXT,updated_at REAL);
        CREATE TABLE projects(root TEXT PRIMARY KEY,phase TEXT,status TEXT,paused INTEGER,retry_after REAL,next_check_at REAL,updated_at REAL);
    """, """
        INSERT INTO file_refs VALUES('repo','a.py','content-hash');
        INSERT INTO hot_query_state VALUES('repo','q','rev',1);
        INSERT INTO task_capsules VALUES('repo','q','rev','{}',1);
        INSERT INTO projects VALUES('repo','complete','complete',0,50,60,1);
    """)


def test_embedding_reset_clears_vectors_preserves_records_and_is_idempotent(tmp_path: Path) -> None:
    _state(tmp_path)
    _preprocess_state(tmp_path)
    archived = tmp_path / "recovery" / "rag-before-upgrade" / "rag.sqlite3"
    archived.parent.mkdir(parents=True)
    _db(archived, "CREATE TABLE chunks(embedding TEXT NOT NULL,embedding_space TEXT NOT NULL); CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);", "INSERT INTO chunks VALUES('[0.4,0.5]','retired-space');")
    archived_preprocess = archived.parent / "preprocess.sqlite3"
    _db(archived_preprocess, "CREATE TABLE file_refs(rag_hash TEXT);", "INSERT INTO file_refs VALUES('historical-hash');")
    legacy_cache = tmp_path / "recovery" / "rag-before-upgrade" / "cache.sqlite3"
    _db(legacy_cache, "CREATE TABLE cache_entries(namespace TEXT,cache_key TEXT,value_json TEXT,created_at REAL,accessed_at REAL,hits INTEGER);", "INSERT INTO cache_entries VALUES('embeddings','old','[0.4,0.5]',1,1,0);")

    first = apply_embedding_reset(tmp_path, index_fingerprint="a" * 64)
    second = apply_embedding_reset(tmp_path, index_fingerprint="a" * 64)

    assert first["status"] == "migrated"
    assert second["status"] == "already_applied"
    assert verify_embedding_reset(tmp_path)
    with closing(sqlite3.connect(Path(first["backup"]) / "preprocess.sqlite3")) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone() == ("content-hash",)
    with closing(sqlite3.connect(tmp_path / "rag.sqlite3")) as con:
        assert con.execute("SELECT text,embedding,embedding_space FROM chunks").fetchone() == ("preserve text", "[]", "")
        assert con.execute("SELECT COUNT(*) FROM content_rag_chunks WHERE chunk_text='preserve content' AND embedding_blob=X''").fetchone() == (2,)
        assert con.execute("SELECT value FROM rag_meta WHERE key='workspace_embedding_space:w'").fetchone() is None
        assert con.execute("SELECT value FROM rag_meta WHERE key='workspace_reindex_target:w'").fetchone() is None
        assert con.execute("SELECT path FROM files").fetchone() == ("a.py",)
        assert con.execute("SELECT path FROM project_file_owners").fetchone() == ("a.py",)
    with closing(sqlite3.connect(tmp_path / "cache.sqlite")) as con:
        assert con.execute("SELECT namespace FROM cache_entries").fetchall() == [("7.0.0:commands",)]
    with closing(sqlite3.connect(tmp_path / "semantic-cache.sqlite3")) as con:
        assert con.execute("SELECT vector_blob,value_json FROM semantic_entries").fetchone() == (b"", '{"answer":1}')
    with closing(sqlite3.connect(tmp_path / "agent_state.sqlite")) as con:
        assert con.execute("SELECT content FROM agent_memory_records").fetchone() == ("preserve memory",)
        assert con.execute("SELECT COUNT(*) FROM agent_memory_embeddings").fetchone() == (0,)
    with closing(sqlite3.connect(tmp_path / "rag.sqlite3")) as con:
        assert con.execute("SELECT value FROM rag_meta WHERE key='index_fingerprint'").fetchone() == ("a" * 64,)
    with closing(sqlite3.connect(tmp_path / "preprocess.sqlite3")) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone() == (None,)
        assert con.execute("SELECT COUNT(*) FROM hot_query_state").fetchone() == (0,)
        assert con.execute("SELECT COUNT(*) FROM task_capsules").fetchone() == (0,)
        assert con.execute("SELECT phase,status FROM projects").fetchone() == ("rag", "waiting")
    with closing(sqlite3.connect(archived)) as con:
        assert con.execute("SELECT embedding,embedding_space FROM chunks").fetchone() == ("[]", "")
    with closing(sqlite3.connect(legacy_cache)) as con:
        assert con.execute("SELECT COUNT(*) FROM cache_entries").fetchone() == (0,)
    with closing(sqlite3.connect(archived_preprocess)) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone() == ("historical-hash",)


def test_embedding_reset_backup_restores_only_affected_database_files(tmp_path: Path) -> None:
    _state(tmp_path)
    archived = tmp_path / "recovery" / "upgrade-7.0" / "rag.sqlite3"
    archived.parent.mkdir(parents=True)
    _db(archived, "CREATE TABLE chunks(embedding TEXT NOT NULL,embedding_space TEXT NOT NULL);", "INSERT INTO chunks VALUES('[0.4,0.5]','old-space');")
    unrelated = tmp_path / "unrelated.txt"
    unrelated.write_text("untouched", encoding="utf-8")

    result = apply_embedding_reset(tmp_path, index_fingerprint="a" * 64)
    backup = Path(result["backup"])
    unrelated.write_text("changed after reset", encoding="utf-8")
    restore_embedding_reset_backup(tmp_path, backup)

    with closing(sqlite3.connect(tmp_path / "rag.sqlite3")) as con:
        assert con.execute("SELECT embedding FROM chunks").fetchone() == ("[0.1,0.2]",)
    with closing(sqlite3.connect(archived)) as con:
        assert con.execute("SELECT embedding,embedding_space FROM chunks").fetchone() == ("[0.4,0.5]", "old-space")
    assert unrelated.read_text(encoding="utf-8") == "changed after reset"


def test_embedding_reset_always_creates_backup(tmp_path: Path) -> None:
    _state(tmp_path)

    result = apply_embedding_reset(tmp_path, index_fingerprint="a" * 64)

    assert result["status"] == "migrated"
    assert result["backup"]
    assert Path(result["backup"]).is_dir()
    assert verify_embedding_reset(tmp_path)


def test_embedding_reset_refuses_missing_index_fingerprint_without_writing(tmp_path: Path) -> None:
    _state(tmp_path)
    database = tmp_path / "rag.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("DELETE FROM rag_meta WHERE key='index_fingerprint'")
        con.commit()
    before = database.read_bytes()

    with pytest.raises(RuntimeError, match="missing its index fingerprint"):
        apply_embedding_reset(tmp_path, index_fingerprint="a" * 64)

    assert database.read_bytes() == before
    assert not list(tmp_path.parent.glob(f"{tmp_path.name}.embedding-reset-v8.0-*"))


def test_embedding_reset_rolls_back_rag_when_preprocess_schema_is_incomplete(tmp_path: Path) -> None:
    _state(tmp_path)
    _preprocess_state(tmp_path)
    with closing(sqlite3.connect(tmp_path / "preprocess.sqlite3")) as con:
        con.execute("DROP TABLE hot_query_state")
        con.commit()

    with pytest.raises(EmbeddingResetMigrationError):
        apply_embedding_reset(tmp_path, index_fingerprint="a" * 64)

    with closing(sqlite3.connect(tmp_path / "rag.sqlite3")) as con:
        assert con.execute("SELECT embedding FROM chunks").fetchone() == ("[0.1,0.2]",)
        assert con.execute("SELECT value FROM rag_meta WHERE key='index_fingerprint'").fetchone() == ("old-fingerprint",)
    with closing(sqlite3.connect(tmp_path / "preprocess.sqlite3")) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone() == ("content-hash",)


def test_forward_reset_clears_active_vectors_and_recovery_caches(tmp_path: Path) -> None:
    snapshot = tmp_path / "state-snapshot"
    snapshot.mkdir()
    _state(snapshot)
    archived = snapshot / "rag-recovery-before-upgrade" / "rag.sqlite3"
    archived.parent.mkdir()
    _db(archived, "CREATE TABLE chunks(embedding TEXT NOT NULL,embedding_space TEXT NOT NULL);", "INSERT INTO chunks VALUES('[0.8,0.9]','old');")

    result = apply_embedding_reset(snapshot, index_fingerprint="a" * 64)
    assert result["status"] == "migrated"
    assert verify_embedding_reset(snapshot)
    with closing(sqlite3.connect(snapshot / "rag.sqlite3")) as con:
        assert con.execute("SELECT COUNT(*) FROM chunks WHERE embedding<>'[]' OR embedding_space<>''").fetchone() == (0,)
    with closing(sqlite3.connect(archived)) as con:
        assert con.execute("SELECT COUNT(*) FROM chunks WHERE embedding<>'[]' OR embedding_space<>''").fetchone() == (0,)


def test_offline_reset_finalizes_fingerprint_and_runtime_never_adopts_marker(tmp_path: Path) -> None:
    from local_ai_hub.rag import RAGStore

    config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "fixed-model", "embedding_backend": "sentence-transformers", "embedding_device": "cpu"},
        "cpu_retrieval": {},
        "rag": {},
        "workspace_cache": {},
        "resilience": {},
    }
    first = RAGStore(config)
    current = first.index_fingerprint
    with closing(first._connect()) as con:
        con.execute("UPDATE rag_meta SET value='old-fingerprint' WHERE key='index_fingerprint'")
        con.execute("INSERT INTO chunks VALUES('w','a.py',0,'h','source','[0.2]','old-space')")
        con.commit()

    stale = RAGStore(config)
    assert stale.index_fingerprint_mismatch is True
    apply_embedding_reset(tmp_path, index_fingerprint=current)

    reset = RAGStore(config)
    assert reset.index_fingerprint_mismatch is False
    assert reset.index_reset is False
    with closing(reset._connect()) as con:
        assert con.execute("SELECT value FROM rag_meta WHERE key='index_fingerprint'").fetchone() == (current,)
        assert con.execute("SELECT value FROM rag_meta WHERE key='embedding_reset_version'").fetchone() == ("8.0",)
        con.execute("INSERT INTO chunks VALUES('w','new.py',0,'new-hash','new source','[0.3]','current-space')")
        con.commit()
    again = apply_embedding_reset(tmp_path, index_fingerprint=current)
    assert again["status"] == "already_applied"
    with closing(reset._connect()) as con:
        assert con.execute("SELECT embedding FROM chunks WHERE path='new.py'").fetchone() == ("[0.3]",)

    with closing(reset._connect()) as con:
        con.execute("UPDATE rag_meta SET value='old-fingerprint' WHERE key='index_fingerprint'")
        con.commit()
    stale_after_marker = RAGStore(config)
    assert stale_after_marker.index_fingerprint_mismatch is True
    with closing(stale_after_marker._connect()) as con:
        assert con.execute("SELECT value FROM rag_meta WHERE key='index_fingerprint'").fetchone() == ("old-fingerprint",)


def test_indexed_paths_marks_vectorless_files_as_missing_after_embedding_reset(tmp_path: Path) -> None:
    from local_ai_hub.rag import RAGStore

    config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "fixed-model", "embedding_backend": "sentence-transformers", "embedding_device": "cpu"},
        "cpu_retrieval": {},
        "rag": {},
        "workspace_cache": {},
        "resilience": {},
    }
    rag = RAGStore(config)
    with closing(rag._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash) VALUES('w','a.py',1,14,'h')"
        )
        con.execute("INSERT INTO chunks VALUES('w','a.py',0,'h','source','[]','')")
        con.commit()

    assert rag.indexed_paths(workspace="w", paths=["a.py"]) == set()


def test_v8_embedding_migration_is_release_gated() -> None:
    from tools.update_install import _release_crosses_embedding_reset_boundary

    assert _release_crosses_embedding_reset_boundary("7.9.9", "7.9.9") is False
    assert _release_crosses_embedding_reset_boundary("7.9.9", "8.0.0") is True
    assert _release_crosses_embedding_reset_boundary("8.0.0", "8.0.1") is False


def test_embedding_reset_opt_out_skips_database_backup(tmp_path):
    _state(tmp_path)

    result = apply_embedding_reset(tmp_path, index_fingerprint="a" * 64, create_backup=False)

    assert result == {"status": "migrated", "backup": None}
    assert not list(tmp_path.parent.glob("state.embedding-reset-v8-*"))
    assert verify_embedding_reset(tmp_path)
