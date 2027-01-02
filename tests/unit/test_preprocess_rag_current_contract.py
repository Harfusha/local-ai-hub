"""Exercise preprocessing against strict current RAG and hybrid call signatures."""

import hashlib
import os
import sqlite3
import subprocess
from pathlib import Path
import threading
import time
from collections import defaultdict
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call, create_autospec

import pytest

from local_ai_hub.preprocess import (
    ProjectPreprocessor,
    _ensure_file_refs_revision_tracking,
    _NonRetryablePreprocessingError,
    _RetryablePreprocessingError,
    initialize_fts_rows,
)
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices


@pytest.fixture
def prep(tmp_path):
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker._sqlite_busy_seconds = 5.0
    state_dir = tmp_path / "hub-state"
    state_dir.mkdir()
    worker.config = {"server": {"state_dir": str(state_dir)}}
    worker.cfg = {"hot_queries": ["architecture"]}
    worker._sqlite_write_retries = 6
    worker.rag = create_autospec(RAGStore, instance=True, spec_set=True)
    worker.rag.indexed_paths.return_value = set()
    worker.rag.indexed_lexical_paths.return_value = set()
    worker.rag.indexed_chunk_paths.return_value = set()
    worker.services = create_autospec(LocalAIServices, instance=True, spec_set=True)
    worker.deterministic = None
    worker.code_index = None
    worker.learner = None
    worker._db_lock = threading.RLock()
    worker._stats_lock = threading.RLock()
    worker._stats = defaultdict(int)
    worker._yield = Mock(return_value=False)
    worker._set_project = Mock()
    worker._record_progress = Mock()
    worker.lookup = Mock(return_value={})
    worker.rag.paths_needing_reindex.return_value = []
    database = tmp_path / "preprocess.sqlite3"

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    worker._connect = connect
    with closing(connect()) as con:
        con.executescript("""
            CREATE TABLE file_refs (
                root TEXT, path TEXT, content_hash TEXT, needs_hash INTEGER,
                rag_hash TEXT, last_accessed_at REAL, size INTEGER, updated_at REAL,
                centrality_score REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE file_refs_revision (root TEXT PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE source_index (root TEXT, path TEXT, content_hash TEXT, text TEXT, text_origin TEXT DEFAULT 'source', updated_at REAL);
            CREATE TABLE content_lexical (content_hash TEXT PRIMARY KEY, text TEXT, updated_at REAL);
            CREATE TABLE project_cards (root TEXT PRIMARY KEY, card_json TEXT);
            CREATE TABLE project_business_logic_pages (root TEXT, path TEXT);
            CREATE TABLE project_business_logic_terms (root TEXT, path TEXT);
            CREATE TABLE hot_query_state (
                root TEXT, query TEXT, revision_hash TEXT, updated_at REAL
            );
            CREATE TABLE task_capsules (
                root TEXT, query TEXT, revision_hash TEXT, capsule_json TEXT, updated_at REAL
            );
        """)
        initialize_fts_rows(con, allow_create=True)
    return worker


CACHED_DIGEST = hashlib.sha256(b"cached text").hexdigest()


def add_pending(prep, root, path, digest=CACHED_DIGEST):
    with closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash,last_accessed_at,size,updated_at) "
            "VALUES(?,?,?,0,'',0,1,0)",
            (root, path, digest),
        )
        con.execute("INSERT INTO source_index(root,path,content_hash,text) VALUES(?,?,?,?)", (root, path, digest, "cached text"))
        con.commit()


def add_completed_project(prep, root, workspace="repo-workspace"):
    with closing(prep._connect()) as con:
        con.execute(
            """CREATE TABLE projects (
                root TEXT PRIMARY KEY, workspace TEXT, status TEXT, phase TEXT,
                paused INTEGER, retry_after REAL, next_check_at REAL, last_error TEXT DEFAULT '',
                updated_at REAL, generation INTEGER, force_refresh INTEGER, registered_at REAL NOT NULL DEFAULT 1,
                last_requested_at REAL, inventory_request_generation INTEGER DEFAULT 0,
                inventory_completed_generation INTEGER DEFAULT 0
            )"""
        )
        con.execute(
            "INSERT INTO projects(root,workspace,status,phase,paused,retry_after,next_check_at,updated_at,"
            "generation,force_refresh,last_requested_at) VALUES(?, ?, 'complete', 'complete', 0, 0, 0, 0, 7, 0, 0)",
            (root, workspace),
        )
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash,last_accessed_at,size,updated_at) "
            "VALUES(?,?,?,0,?,0,1,0)",
            (root, "service.py", "current-hash", "current-hash"),
        )
        con.commit()


def configure_watched_rag_reconciliation(prep):
    prep.cfg.update({"auto_recheck_seconds": 1800})
    prep._watcher_active = True
    with closing(prep._connect()) as con:
        prep._watched_roots = frozenset(str(row[0]) for row in con.execute("SELECT root FROM projects"))
    prep._project_limit = Mock(return_value=6)
    prep._scheduler_order = Mock(return_value=("root ASC", []))
    prep._rebalance_processing_slots = Mock()
    prep._first_unowned_project = lambda rows: rows[0] if rows else None
    prep._project_phase_allowed = Mock(return_value=True)


def test_rag_idle_prunes_current_workspace(prep, tmp_path):
    root = str(tmp_path)
    prep.rag.prune_missing.return_value = 2
    assert prep._step_rag({"root": root, "workspace": "repo-workspace"})
    prep.rag.prune_missing.assert_called_once_with(root, "repo-workspace", [], inventory_path_excluded=ANY)
    prep._set_project.assert_called_once_with(root, phase="files")
    assert prep._stats["rag_deleted_files"] == 2


def test_rag_idle_retires_only_proven_never_indexed_inventory_exclusions(prep, tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text("ignored*.md\ntracked.md\n*.png\n", encoding="utf-8")
    for name in ("ignored-readable.md", "ignored-unreadable.md", "ignored-retained.md", "ignored-changing.md", "tracked.md", "included.md", "unlisted.md", "unsupported.png"):
        (root / name).write_text("synthetic", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-f", "tracked.md"], check=True)
    config = {"server": {"state_dir": str(tmp_path / "rag-state")},
              "rag": {"extensions": [".py", ".md"]}}
    prep.rag = RAGStore(config)
    prep.repo_tools = RepositoryTools(config)
    ws = prep.rag.workspace_id(str(root))
    prep.rag._sync_workspace_project_policy_identity(str(root), ws, prep.rag.project_context(root))
    names = {"absent.py", "ignored-readable.md", "ignored-unreadable.md", "tracked.md",
             "included.md", "unlisted.md", "ignored-retained.md", "ignored-changing.md", "indexed-absent.py", "unsupported.png", "reappeared.py", "*", "../foreign.py"}
    with closing(prep.rag._connect()) as con:
        prep.rag._update_workspace_read_uncertainty(con, ws, uncertain_paths=names)
        con.execute("INSERT INTO files(workspace,path,mtime_ns,size,content_hash) VALUES(?,?,0,1,?)",
                    (ws, "indexed-absent.py", "existing-index-source"))
        con.commit()
    with closing(prep._connect()) as con:
        con.execute("INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash) VALUES(?,?,?,0,NULL)",
                    (str(root), "included.md", ""))
        con.execute("INSERT INTO source_index(root,path,content_hash) VALUES(?,?,?)",
                    (str(root), "ignored-retained.md", "existing-lexical-source"))
        con.commit()
    original_open = Path.open

    def denied(path, *args, **kwargs):
        if path == root / "ignored-unreadable.md":
            raise PermissionError("fixture cannot be read")
        if path == root / "ignored-changing.md":
            with original_open(path, "wb") as stream:
                stream.write(b"changed while exclusion was being checked")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied)
    # Windows path/handle APIs can report different ctime meanings for the
    # same open file. Path-before/path-after ctime must remain unchanged.
    real_fstat = os.fstat
    readable_stat = (root / "ignored-readable.md").lstat()

    def handle_stat(fd):
        info = real_fstat(fd)
        if os.path.samestat(info, readable_stat):
            return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino,
                                   st_size=info.st_size, st_mtime_ns=info.st_mtime_ns,
                                   st_ctime_ns=readable_stat.st_ctime_ns + 5_000_000_000)
        return info

    monkeypatch.setattr(os, "fstat", handle_stat)
    original_absent = prep.rag._uncertainty_path_is_absent

    def reappears(base, rel):
        absent = original_absent(base, rel)
        if absent and rel == "reappeared.py":
            (base / rel).write_text("synthetic", encoding="utf-8")
        return absent

    monkeypatch.setattr(prep.rag, "_uncertainty_path_is_absent", reappears)
    # Ordinary preprocessing audit, no source read/index/model call.
    assert prep._step_rag({"root": str(root), "workspace": ws})
    with closing(prep.rag._connect()) as con:
        assert prep.rag._workspace_read_uncertain_paths(con, ws) == names - {"absent.py", "ignored-readable.md"}


def test_standalone_prune_cannot_retire_read_uncertainty(prep, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    prep.rag = RAGStore({"server": {"state_dir": str(tmp_path / "rag-state")}})
    ws = prep.rag.workspace_id(str(root))
    prep.rag._sync_workspace_project_policy_identity(str(root), ws, prep.rag.project_context(root))
    with closing(prep.rag._connect()) as con:
        prep.rag._update_workspace_read_uncertainty(con, ws, uncertain_paths={"absent.py"})
        con.commit()
    assert prep.rag.prune_missing(str(root), ws, []) == 0
    with closing(prep.rag._connect()) as con:
        assert prep.rag._workspace_read_uncertain_paths(con, ws) == {"absent.py"}


def test_rag_idle_preserves_force_included_git_ignored_marker(prep, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text("forced.md\n", encoding="utf-8")
    (root / ".local-ai.toml").write_text('force_include_paths = ["forced.md"]\n', encoding="utf-8")
    (root / "forced.md").write_text("synthetic", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "rag-state")},
              "rag": {"extensions": [".py", ".md"]}}
    prep.rag = RAGStore(config)
    prep.repo_tools = RepositoryTools(config)
    ws = prep.rag.workspace_id(str(root))
    prep.rag._sync_workspace_project_policy_identity(str(root), ws, prep.rag.project_context(root))
    with closing(prep.rag._connect()) as con:
        prep.rag._update_workspace_read_uncertainty(con, ws, uncertain_paths={"forced.md"})
        con.commit()
    assert prep._step_rag({"root": str(root), "workspace": ws})
    with closing(prep.rag._connect()) as con:
        assert prep.rag._workspace_read_uncertain_paths(con, ws) == {"forced.md"}


def test_rag_idle_requeues_semantic_paths_missing_from_workspace(prep, tmp_path):
    root = str(tmp_path)
    prep.cfg["rag_files_per_step"] = 1
    prep.deterministic = Mock()
    prep.deterministic.semantic_needed.return_value = True
    prep.rag.indexed_paths.return_value = set()
    with closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash,last_accessed_at,size,updated_at) "
            "VALUES(?,?,?,0,?,0,1,0)",
            (root, "service.py", "current-hash", "current-hash"),
        )
        con.commit()

    assert not prep._audit_rag_sync_batch(root, "repo-workspace")

    prep.rag.indexed_paths.assert_called_once_with(
        workspace="repo-workspace", paths=["service.py"],
    )
    prep.rag.prune_missing.assert_not_called()
    prep._set_project.assert_not_called()
    with closing(prep._connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] is None


def test_rag_audit_does_not_requeue_current_lexical_only_path(prep, tmp_path):
    root = str(tmp_path)
    workspace = "repo-workspace"
    prep.rag = RAGStore({"server": {"state_dir": str(tmp_path / "rag-state")}})
    with closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash,last_accessed_at,size,updated_at) "
            "VALUES(?,?,?,0,?,0,14,0)",
            (root, "guide.md", "source-ref-hash", "source-ref-hash"),
        )
        con.commit()
    with closing(prep.rag._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES(?,?,?,?,?,?,NULL,NULL,1)",
            (workspace, "guide.md", 1, 14, "whole-file-route-cache-hash", "raw-source-hash"),
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            (workspace, "guide.md", 0, "per-chunk-hash", "lexical text", "", ""),
        )
        con.commit()

    prep._audit_rag_sync_batch(root, workspace)
    prep._audit_rag_sync_batch(root, workspace)

    with closing(prep._connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs WHERE path='guide.md'").fetchone()[0] == "source-ref-hash"
    assert prep.rag.indexed_paths(workspace=workspace, paths=["guide.md"]) == set()
    assert prep.rag.indexed_lexical_paths(workspace=workspace, paths=["guide.md"]) == {"guide.md"}


def test_rag_audit_queues_language_path_with_missing_route_provenance(prep, tmp_path, monkeypatch):
    root = str(tmp_path)
    workspace = "repo-workspace"
    prep.rag = RAGStore({"server": {"state_dir": str(tmp_path / "rag-state")}})
    route_available = False

    def route(_config, *, operation, language=None, **_kwargs):
        if route_available and operation == "document" and language == "en":
            return {
                "language": language,
                "model": "embedder-v1",
                "backend": "sentence-transformers",
                "device": "cpu",
                "model_digest": "a" * 64,
            }
        return None

    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        route,
    )
    with closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash,last_accessed_at,size,updated_at) "
            "VALUES(?,?,?,0,?,0,1,0)",
            (root, "guide.md", "source-ref-hash", "source-ref-hash"),
        )
        con.commit()
    with closing(prep.rag._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES(?,?,?,?,?,?,?,NULL,1)",
            (workspace, "guide.md", 1, 1, "cache-hash", "source-ref-hash", "en"),
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            (workspace, "guide.md", 0, "chunk-hash", "lexical text", "", ""),
        )
        con.commit()

    with closing(prep._connect()) as con:
        assert con.execute(
            "SELECT rag_hash FROM file_refs WHERE root=? AND path='guide.md'", (root,)
        ).fetchone()[0] == "source-ref-hash"

    prep._audit_rag_sync_batch(root, workspace)
    with closing(prep._connect()) as con:
        assert con.execute(
            "SELECT rag_hash FROM file_refs WHERE root=? AND path='guide.md'", (root,)
        ).fetchone()[0] == "source-ref-hash"
    route_available = True
    prep._audit_rag_sync_batch(root, workspace)

    with closing(prep._connect()) as con:
        assert con.execute(
            "SELECT rag_hash FROM file_refs WHERE root=? AND path='guide.md'", (root,)
        ).fetchone()[0] is None


def test_rag_reconciles_missing_synced_paths_while_other_paths_are_pending(prep, tmp_path):
    root = str(tmp_path)
    prep.cfg["rag_files_per_step"] = 1
    prep.deterministic = Mock()
    prep.deterministic.semantic_needed.return_value = True
    prep.rag.indexed_paths.return_value = set()
    prep.rag.index_paths_step.return_value = {
        "success": True, "processed_paths": ["pending.py"],
        "processed_source_sha256": {"pending.py": CACHED_DIGEST}, "inventory_stale_paths": [],
    }
    (tmp_path / "pending.py").write_text("cached text", encoding="utf-8")
    (tmp_path / "service.py").write_text("def service(): pass\n", encoding="utf-8")
    add_pending(prep, root, "pending.py")
    with closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash,rag_hash,last_accessed_at,size,updated_at) "
            "VALUES(?,?,?,0,?,0,1,0)",
            (root, "service.py", "synced-hash", "synced-hash"),
        )
        con.commit()

    assert prep._step_rag({"root": root, "workspace": "repo-workspace"})

    prep.rag.indexed_paths.assert_called_once_with(
        workspace="repo-workspace", paths=["service.py"],
    )
    with closing(prep._connect()) as con:
        hashes = dict(con.execute("SELECT path,rag_hash FROM file_refs"))
    assert hashes["service.py"] is None
    assert hashes["pending.py"] == CACHED_DIGEST


def test_declarative_skip_removes_stale_paths_and_marks_synced(prep, tmp_path):
    root = str(tmp_path)
    add_pending(prep, root, "settings.json")
    prep.deterministic = Mock()
    prep.deterministic.semantic_needed.return_value = False
    assert prep._step_rag({"root": root, "workspace": "repo-workspace"})
    prep.rag.remove_paths.assert_called_once_with(workspace="repo-workspace", paths=["settings.json"])
    prep.rag.index_paths_step.assert_not_called()
    with closing(prep._connect()) as con:
        assert con.execute("SELECT rag_hash=content_hash FROM file_refs").fetchone()[0] == 1


@pytest.mark.parametrize("exists", [True, False])
def test_indexing_passes_cached_content_and_cleans_missing_paths(prep, tmp_path, exists):
    root = str(tmp_path)
    if exists:
        (tmp_path / "module.py").write_text("cached text", encoding="utf-8")
    add_pending(prep, root, "module.py")
    content_hash = hashlib.sha256(b"cached text").hexdigest()
    with closing(prep._connect()) as con:
        con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path=?", (content_hash, root, "module.py"))
        con.execute("UPDATE source_index SET content_hash=? WHERE root=? AND path=?", (content_hash, root, "module.py"))
        con.commit()
    prep.rag.index_paths_step.return_value = {
        "success": True, "processed_paths": ["module.py"] if exists else [],
        "processed_source_sha256": {"module.py": content_hash} if exists else {},
        "inventory_stale_paths": [],
    }
    assert prep._step_rag({"root": root, "workspace": "repo-workspace"})
    expected_calls = [
        call(
            root, workspace="repo-workspace", paths=["module.py"],
            should_yield=prep._yield, content_overrides={"module.py": "cached text"},
            expected_source_sha256={"module.py": content_hash},
        ),
    ]
    if not exists:
        expected_calls.append(call(
            root, workspace="repo-workspace", paths=[], deleted_paths=["module.py"],
            _invalidated_sources={}, should_yield=prep._yield,
        ))
    assert prep.rag.index_paths_step.call_args_list == expected_calls
    prep.rag.remove_paths.assert_not_called()
    with closing(prep._connect()) as con:
        if exists:
            assert con.execute("SELECT rag_hash=content_hash FROM file_refs").fetchone()[0] == 1
        else:
            assert con.execute("SELECT COUNT(*) FROM file_refs").fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM source_index").fetchone()[0] == 0


def test_removed_embedding_qualification_signal_does_not_create_retry_loop(prep, tmp_path):
    root = str(tmp_path)
    content = "def example(): return 42\n"
    (tmp_path / "module.py").write_text(content, encoding="utf-8")
    add_pending(prep, root, "module.py")
    digest = hashlib.sha256(content.encode()).hexdigest()
    with closing(prep._connect()) as con:
        con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path=?", (digest, root, "module.py"))
        con.execute("UPDATE source_index SET content_hash=? WHERE root=? AND path=?", (digest, root, "module.py"))
        con.commit()
    prep.rag.index_paths_step.return_value = {
        "success": False, "terminal": True, "retryable": False,
        "error_code": "model_task_not_qualified",
        "error": "The requested auxiliary task has no current qualified route.",
        "dependency_wait": "embedding_execution_qualification",
    }

    with pytest.raises(_NonRetryablePreprocessingError, match="no current qualified route"):
        prep._step_rag({"root": root, "workspace": "repo-workspace"})

    prep._set_project.assert_not_called()
    with closing(prep._connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] in ("", None)


def test_nomic_runtime_failure_keeps_typed_details_on_nonretryable_error(prep, tmp_path):
    root = str(tmp_path)
    text = "cached text"
    (tmp_path / "module.py").write_text(text, encoding="utf-8")
    add_pending(prep, root, "module.py")
    digest = hashlib.sha256(text.encode()).hexdigest()
    with closing(prep._connect()) as con:
        con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path=?", (digest, root, "module.py"))
        con.execute("UPDATE source_index SET content_hash=? WHERE root=? AND path=?", (digest, root, "module.py"))
        con.commit()
    prep.rag.index_paths_step.return_value = {
        "success": False,
        "retryable": False,
        "error_code": "nomic_candidate_runtime_failed",
        "error": "Nomic candidate runtime failed.",
        "failure_stage": "owned_session_entry",
        "failure_type": "NomicOwnerError",
        "failure_code": "admitted_session_unavailable",
    }

    with pytest.raises(_NonRetryablePreprocessingError) as raised:
        prep._step_rag({"root": root, "workspace": "repo-workspace"})

    assert raised.value.error_code == "nomic_candidate_runtime_failed"
    assert raised.value.failure_details == {
        "failure_stage": "owned_session_entry",
        "failure_type": "NomicOwnerError",
        "failure_code": "admitted_session_unavailable",
    }
    prep._record_progress.assert_not_called()
    prep._set_project.assert_not_called()


@pytest.mark.parametrize("index_preserved", [True, False])
@pytest.mark.parametrize("retryable", [True, False])
def test_rag_retry_follows_explicit_retryability_not_preserved_index(prep, tmp_path, index_preserved, retryable):
    root = str(tmp_path)
    text = "cached text"
    (tmp_path / "module.py").write_text(text, encoding="utf-8")
    add_pending(prep, root, "module.py")
    digest = hashlib.sha256(text.encode()).hexdigest()
    with closing(prep._connect()) as con:
        con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path=?", (digest, root, "module.py"))
        con.execute("UPDATE source_index SET content_hash=? WHERE root=? AND path=?", (digest, root, "module.py"))
        con.commit()
    prep.rag.index_paths_step.return_value = {
        "success": False, "retryable": retryable, "index_preserved": index_preserved,
        "error_code": "embedding_retrieval_unavailable_index_preserved",
        "error": "semantic embedding evidence is unavailable; existing vector index was preserved",
    }

    expected_error = _RetryablePreprocessingError if retryable else _NonRetryablePreprocessingError
    with pytest.raises(expected_error) as raised:
        prep._step_rag({"root": root, "workspace": "repo-workspace"})

    assert raised.value.error_code == "embedding_retrieval_unavailable_index_preserved"
    if retryable:
        assert raised.value.retry_after_seconds > 0
    prep._record_progress.assert_not_called()
    prep._set_project.assert_not_called()
    with closing(prep._connect()) as con:
        assert not con.execute("SELECT rag_hash=content_hash FROM file_refs WHERE path='module.py'").fetchone()[0]
    if retryable:
        prep.rag.index_paths_step.return_value = {
            "success": True, "processed_paths": ["module.py"],
            "processed_source_sha256": {"module.py": digest},
            "inventory_stale_paths": [],
        }
        assert prep._step_rag({"root": root, "workspace": "repo-workspace"})
        with closing(prep._connect()) as con:
            assert con.execute("SELECT rag_hash=content_hash FROM file_refs WHERE path='module.py'").fetchone()[0]


def test_read_uncertain_paths_rebuild_lexical_cache_before_rag_retry(prep, tmp_path):
    root = str(tmp_path)
    text = "cached text"
    (tmp_path / "module.py").write_text(text, encoding="utf-8")
    add_pending(prep, root, "module.py")
    digest = hashlib.sha256(text.encode()).hexdigest()
    with closing(prep._connect()) as con:
        con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path=?", (digest, root, "module.py"))
        con.execute("UPDATE source_index SET content_hash=? WHERE root=? AND path=?", (digest, root, "module.py"))
        con.commit()
    prep.ingest_cache = Mock()
    prep.repo_tools = Mock()
    prep.rag.index_paths_step.return_value = {
        "success": True,
        "processed_paths": [],
        "processed_source_sha256": {},
        "inventory_stale_paths": [],
        "read_uncertain_paths": ["module.py"],
    }

    assert prep._step_rag({"root": root, "workspace": "repo-workspace"})

    with closing(prep._connect()) as con:
        assert tuple(con.execute(
            "SELECT needs_hash,rag_hash FROM file_refs WHERE root=? AND path=?",
            (root, "module.py"),
        ).fetchone()) == (0, "")
        assert con.execute(
            "SELECT COUNT(*) FROM source_index WHERE root=? AND path=?",
            (root, "module.py"),
        ).fetchone()[0] == 0
    prep.ingest_cache.invalidate.assert_called_once_with("module.py", root=root)
    prep.repo_tools.invalidate_snapshot.assert_called_once()
    prep._record_progress.assert_not_called()
    prep._set_project.assert_called_once_with(root, phase="lexical")

    prep.ingest_cache = None
    prep.repo_tools._read_snapshot.return_value = (digest, [text])
    prep._cpu_pool = Mock()
    prep._cpu_pool.map.side_effect = lambda fn, items: list(map(fn, items))
    assert prep._step_lexical({"root": root})
    with closing(prep._connect()) as con:
        assert con.execute(
            "SELECT text FROM source_index WHERE root=? AND path=?",
            (root, "module.py"),
        ).fetchone()[0] == text


def test_noncanonical_source_hash_is_invalidated_before_rag_publish(prep, tmp_path):
    root = str(tmp_path)
    (tmp_path / "module.py").write_text("actual bytes", encoding="utf-8")
    add_pending(prep, root, "module.py", digest="current-hash")
    prep.repo_tools = Mock()
    prep.repo_tools._read_snapshot.return_value = (hashlib.sha256(b"actual bytes").hexdigest(), None)
    prep.rag.index_paths_step.return_value = {"success": True, "processed_paths": []}

    assert prep._step_rag({"root": root, "workspace": "repo-workspace"})

    prep.rag.index_paths_step.assert_not_called()
    with closing(prep._connect()) as con:
        assert tuple(con.execute(
            "SELECT needs_hash,rag_hash FROM file_refs WHERE root=? AND path=?",
            (root, "module.py"),
        ).fetchone()) == (1, None)
        assert con.execute("SELECT COUNT(*) FROM source_index WHERE root=?", (root,)).fetchone()[0] == 0


def test_existing_preprocess_state_requires_update_for_missing_revision_tracking(prep):
    with closing(prep._connect()) as con:
        con.execute("DROP TABLE file_refs_revision")
        with pytest.raises(RuntimeError, match="update migration required"):
            _ensure_file_refs_revision_tracking(con, allow_create=False)
        assert con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_refs_revision'"
        ).fetchone() is None


def test_rebuild_required_stays_explicit_and_does_not_auto_reindex(prep, tmp_path):
    root = str(tmp_path)
    (tmp_path / "module.py").write_text("cached text", encoding="utf-8")
    add_pending(prep, root, "module.py")
    prep.rag.index_paths_step.return_value = {
        "success": False, "error": "embedding_space_rebuild_required",
        "rebuild_required": True, "retryable": False,
    }

    with pytest.raises(_NonRetryablePreprocessingError, match="embedding_space_rebuild_required"):
        prep._step_rag({"root": root, "workspace": "repo-workspace"})

    prep.rag._request_workspace_reindex.assert_not_called()
    with closing(prep._connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] == ""


def test_embedding_space_reindex_selects_already_synced_paths(prep, tmp_path):
    root = str(tmp_path)
    (tmp_path / "module.py").write_text("cached text", encoding="utf-8")
    add_pending(prep, root, "module.py")
    with closing(prep._connect()) as con:
        con.execute("UPDATE file_refs SET rag_hash=content_hash WHERE root=?", (root,))
        con.commit()
    prep.rag.paths_needing_reindex.return_value = ["module.py"]
    prep.rag.index_paths_step.return_value = {
        "success": True, "processed_paths": ["module.py"],
        "processed_source_sha256": {"module.py": CACHED_DIGEST}, "inventory_stale_paths": [],
    }

    assert prep._step_rag({"root": root, "workspace": "repo-workspace"})

    prep.rag.paths_needing_reindex.assert_called_once_with(
        root, workspace="repo-workspace", limit=128,
    )
    prep.rag.index_paths_step.assert_called_once_with(
        root, workspace="repo-workspace", paths=["module.py"],
        should_yield=prep._yield, content_overrides={"module.py": "cached text"},
        expected_source_sha256={"module.py": CACHED_DIGEST},
    )


@pytest.mark.parametrize("workspace", ["repo-workspace", None])
def test_deleted_project_purge_preserves_live_alias_paths(prep, tmp_path, workspace):
    root = str(tmp_path)
    prep.rag.workspace_id.return_value = "repo-workspace"
    prep._live_workspace_paths = Mock(return_value={"shared.py"})
    assert prep._purge_project_secondary_indexes(root, workspace)
    prep.rag.remove_project.assert_called_once_with(
        root, workspace="repo-workspace", preserve_paths={"shared.py"},
    )


def test_hot_query_uses_current_search_revision_and_hybrid_contracts(prep, tmp_path):
    root = str(tmp_path)
    prep.rag.require_workspace_root.return_value = "legacy"
    prep.rag.revision.return_value = "revision-current"
    prep.rag.search.return_value = {"success": True, "results": [{"path": "module.py"}]}
    prep.services._hybrid_context.return_value = {"evidence": [{"evidence_id": "source-1"}]}
    assert prep._step_hot_query({"root": root, "workspace": "repo-workspace"})
    prep.rag.require_workspace_root.assert_called_once_with(workspace="repo-workspace", root=root)
    prep.rag.revision.assert_called_once_with(workspace="repo-workspace")
    prep.rag.search.assert_called_once()
    search_args, search_kwargs = prep.rag.search.call_args
    assert search_args == ("architecture",)
    assert search_kwargs.keys() == {
        "workspace", "top_k", "source_root", "priority", "deadline",
    }
    assert search_kwargs["workspace"] == "repo-workspace"
    assert search_kwargs["top_k"] == 8
    assert search_kwargs["source_root"] == root
    assert search_kwargs["priority"] == 0
    assert 0 < search_kwargs["deadline"] - time.monotonic() <= 180.0
    prep.services._hybrid_context.assert_called_once_with(
        root, "architecture", workspace="repo-workspace", max_tokens=1800,
        prefetched_rag_result=prep.rag.search.return_value,
    )
    with closing(prep._connect()) as con:
        assert con.execute("SELECT revision_hash FROM hot_query_state").fetchone()[0] == "revision-current"
    assert prep._stats["hot_queries"] == 1


def test_completed_project_requeues_missing_rag_rows_with_watcher_active(prep, tmp_path):
    root = str(tmp_path)
    add_completed_project(prep, root)
    configure_watched_rag_reconciliation(prep)
    prep.rag.indexed_paths.return_value = set()

    row = prep._next_cpu_project()

    assert row is not None
    assert row["root"] == root
    assert row["workspace"] == "repo-workspace"
    assert row["status"] == "queued"
    assert row["phase"] == "rag"
    prep.rag.indexed_paths.assert_called_once_with(
        workspace="repo-workspace", paths=["service.py"],
    )
    with closing(prep._connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] is None


def test_completed_project_rag_check_advances_cadence_when_workspace_is_current(prep, tmp_path):
    root = str(tmp_path)
    add_completed_project(prep, root)
    configure_watched_rag_reconciliation(prep)
    prep.rag.indexed_paths.return_value = {"service.py"}
    prep.rag.indexed_chunk_paths.return_value = {"service.py"}

    assert prep._next_cpu_project() is None

    with closing(prep._connect()) as con:
        project = con.execute(
            "SELECT status,phase,next_check_at FROM projects WHERE root=?", (root,),
        ).fetchone()
    assert project["status"] == "complete"
    assert project["phase"] == "complete"
    assert project["next_check_at"] > 0


def test_completed_project_requeues_existing_rag_rows_when_route_qualifies(prep, tmp_path):
    root = str(tmp_path)
    add_completed_project(prep, root)
    configure_watched_rag_reconciliation(prep)
    prep.rag.indexed_paths.return_value = {"service.py"}
    prep.rag.indexed_chunk_paths.return_value = {"service.py"}
    prep.rag.paths_needing_reindex.return_value = ["service.py"]

    row = prep._next_cpu_project()

    assert (row["status"], row["phase"]) == ("queued", "rag")
    with closing(prep._connect()) as con:
        assert con.execute("SELECT rag_hash FROM file_refs").fetchone()[0] is None


def test_completed_project_rag_check_error_is_deferred_without_stopping_selection(prep, tmp_path):
    root = str(tmp_path)
    add_completed_project(prep, root)
    configure_watched_rag_reconciliation(prep)
    prep.rag.indexed_paths.side_effect = RuntimeError("database locked")

    assert prep._next_cpu_project() is None

    with closing(prep._connect()) as con:
        project = con.execute(
            "SELECT status,phase,next_check_at FROM projects WHERE root=?", (root,),
        ).fetchone()
    assert project["status"] == "complete"
    assert project["phase"] == "complete"
    assert project["next_check_at"] > 0


def test_completed_project_requeues_nonempty_file_when_chunk_rows_are_lost(prep, tmp_path):
    root = str(tmp_path)
    (tmp_path / "service.py").write_text("def service():\n    return 'ready'\n", encoding="utf-8")
    add_completed_project(prep, root)
    configure_watched_rag_reconciliation(prep)
    prep.rag.indexed_paths.return_value = {"service.py"}
    prep.rag.indexed_chunk_paths.return_value = set()

    row = prep._next_cpu_project()

    assert row is not None
    assert row["status"] == "queued"
    assert row["phase"] == "rag"
    prep.rag.indexed_chunk_paths.assert_called_once_with(
        workspace="repo-workspace", paths=["service.py"],
    )


def test_completed_project_keeps_whitespace_file_without_chunk_rows(prep, tmp_path):
    root = str(tmp_path)
    (tmp_path / "service.py").write_text(" \n\t \n", encoding="utf-8")
    add_completed_project(prep, root)
    configure_watched_rag_reconciliation(prep)
    prep.rag.indexed_paths.return_value = {"service.py"}
    prep.rag.indexed_chunk_paths.return_value = set()

    assert prep._next_cpu_project() is None

    prep.rag.indexed_chunk_paths.assert_called_once_with(
        workspace="repo-workspace", paths=["service.py"],
    )


def test_indexed_chunk_paths_reads_chunk_rows_not_file_rows(tmp_path):
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash) VALUES(?,?,?,?,?)",
            ("ws", "missing-chunk.py", 1, 20, "file-hash"),
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            ("ws", "indexed.py", 0, "chunk-hash", "text", "[]", "test-space"),
        )
        con.commit()

    assert store.indexed_chunk_paths(
        workspace="ws", paths=["indexed.py", "missing-chunk.py", "other-workspace.py"],
    ) == {"indexed.py"}


def test_stale_registration_does_not_remove_skipped_rag_paths(prep, tmp_path):
    root = str(tmp_path)
    add_completed_project(prep, root)
    add_pending(prep, root, "settings.toml")
    with closing(prep._connect()) as con:
        con.execute(
            "UPDATE projects SET phase='rag',status='running' WHERE root=?", (root,),
        )
        con.commit()
    prep._audit_rag_sync_batch = Mock(return_value=False)

    def stale_registration_before_remove(*_args):
        with closing(prep._connect()) as con:
            con.execute(
                "UPDATE projects SET workspace=? WHERE root=?",
                ("replacement-workspace", root),
            )
            con.commit()
        return False

    prep.deterministic = SimpleNamespace(semantic_needed=Mock(side_effect=stale_registration_before_remove))
    row = {
        "root": root,
        "workspace": "repo-workspace",
        "registered_at": 1.0,
        "generation": 7,
        "phase": "rag",
        "inventory_completed_generation": 0,
    }

    assert prep._step_rag(row) is False
    prep.deterministic.semantic_needed.assert_called_once()
    prep.rag.remove_paths.assert_not_called()
    with closing(prep._connect()) as con:
        row = con.execute(
            "SELECT rag_hash FROM file_refs WHERE root=? AND path=?", (root, "settings.toml"),
        ).fetchone()
    assert row["rag_hash"] == ""
