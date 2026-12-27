"""RAG repository-root binding contract."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.rag import RAGStore
from local_ai_hub.process_utils import canonical_workspace_id


def _store(tmp_path, *, files=(), chunks=(), rag_documents=(), project_file_owners=(), binding=None):
    db_path = tmp_path / "rag.sqlite3"
    with closing(sqlite3.connect(db_path)) as con, con:
        con.executescript(
            "CREATE TABLE rag_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
            "CREATE TABLE files (workspace TEXT NOT NULL, path TEXT NOT NULL);"
            "CREATE TABLE chunks (workspace TEXT NOT NULL, path TEXT NOT NULL);"
            "CREATE TABLE rag_documents (workspace TEXT NOT NULL, path TEXT NOT NULL);"
            "CREATE TABLE project_file_owners (workspace TEXT NOT NULL, root TEXT NOT NULL, path TEXT NOT NULL);"
        )
        if binding is not None:
            con.execute("INSERT INTO rag_meta(key,value) VALUES(?,?)", binding)
        con.executemany("INSERT INTO files(workspace,path) VALUES(?,?)", files)
        con.executemany("INSERT INTO chunks(workspace,path) VALUES(?,?)", chunks)
        con.executemany("INSERT INTO rag_documents(workspace,path) VALUES(?,?)", rag_documents)
        con.executemany(
            "INSERT INTO project_file_owners(workspace,root,path) VALUES(?,?,?)", project_file_owners,
        )
    store = RAGStore.__new__(RAGStore)
    store._connect = lambda: sqlite3.connect(db_path)
    store.project_context = lambda _root: None
    store.config = {"rag": {"max_file_bytes": 100_000}}
    return store, db_path


def test_passive_metadata_requires_existing_exact_binding_without_mutation(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    workspace = canonical_workspace_id(str(root))
    store, db_path = _store(tmp_path)
    store.db_path = db_path
    store.project_context = lambda _root: pytest.fail("passive read must not load project context")
    original = db_path.read_bytes()
    with pytest.raises(ValueError, match="no repository binding"):
        store.require_workspace_root_metadata(workspace=workspace, root=str(root))
    assert db_path.read_bytes() == original

    with closing(sqlite3.connect(db_path)) as con, con:
        con.execute("INSERT INTO rag_meta VALUES(?, ?)", (
            store._workspace_root_identity_key(workspace), store._project_root_identity(root),
        ))
    original = db_path.read_bytes()
    store.require_workspace_root_metadata(workspace=workspace, root=str(root))
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="already bound"):
        store.require_workspace_root_metadata(workspace=workspace, root=str(other))
    assert db_path.read_bytes() == original


def test_empty_unbound_workspace_allows_read_without_persisting_binding(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    workspace = canonical_workspace_id(str(root))
    store, db_path = _store(tmp_path)
    store.project_context = lambda _root: pytest.fail("empty workspace must not load project context")
    store._set_workspace_repository_id(workspace, "stale-binding")

    store.require_workspace_root(workspace=workspace, root=str(root))

    assert store._get_workspace_repository_id(workspace) == ""
    with closing(sqlite3.connect(db_path)) as con, con:
        assert con.execute("SELECT COUNT(*) FROM rag_meta").fetchone()[0] == 0


def test_bound_workspace_rejects_a_different_stored_repository_root(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    workspace = canonical_workspace_id(str(root))
    store, _db_path = _store(
        tmp_path,
        binding=(
            RAGStore._workspace_root_identity_key(workspace),
            "wrong-root-identity",
        ),
    )

    with pytest.raises(ValueError, match="already bound"):
        store.require_workspace_root(workspace=workspace, root=str(root))


@pytest.mark.parametrize("populated_table", ["files", "chunks", "rag_documents", "project_file_owners"])
def test_populated_unbound_workspace_requires_new_workspace_rebuild(tmp_path, populated_table):
    root = tmp_path / "repo"
    root.mkdir()
    workspace = canonical_workspace_id(str(root))
    rows = ((workspace, "a.py"),)
    owner_rows = ((workspace, str(root), "a.py"),)
    store, db_path = _store(tmp_path, **{
        populated_table: owner_rows if populated_table == "project_file_owners" else rows,
    })

    with pytest.raises(ValueError, match="index the repository under a new workspace"):
        store.require_workspace_root(workspace=workspace, root=str(root))

    with closing(sqlite3.connect(db_path)) as con, con:
        count = con.execute(f"SELECT COUNT(*) FROM {populated_table}").fetchone()[0]
    assert count == 1


def test_custom_workspace_label_is_preserved_but_root_binding_is_exact(tmp_path):
    root = tmp_path / "repo"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    workspace = "explicit-project-workspace"
    store, _db_path = _store(
        tmp_path,
        binding=(
            RAGStore._workspace_root_identity_key(workspace),
            RAGStore._project_root_identity(root),
        ),
    )

    store.project_context = lambda _root: SimpleNamespace(coordination_id="current-project")
    store.require_workspace_root(workspace=workspace, root=str(root))
    assert store._get_workspace_repository_id(workspace) == "current-project"
    store.project_context = lambda _root: pytest.fail("rejected workspace must not load project context")
    with pytest.raises(ValueError, match="already bound"):
        store.require_workspace_root(workspace=workspace, root=str(other))


def test_file_symlinks_are_not_indexed_outside_repository_root(tmp_path):
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "inside.txt").write_text("inside", encoding="utf-8")
    target = outside / "secret.txt"
    target.write_text("outside", encoding="utf-8")
    link = root / "linked.txt"
    try:
        link.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"file symlinks unavailable in this environment: {exc}")

    store = RAGStore.__new__(RAGStore)
    store.config = {"rag": {"extensions": [".txt"]}}

    assert list(store._iter_files(root)) == [root / "inside.txt"]


def test_document_ingest_rejects_workspace_bound_to_another_root_before_writes(tmp_path):
    from local_ai_hub.http_server import _api_result_http_response

    root = tmp_path / "repo"
    other = tmp_path / "other"
    root.mkdir()
    other.mkdir()
    workspace = "explicit-project-workspace"
    store, db_path = _store(
        tmp_path,
        binding=(
            RAGStore._workspace_root_identity_key(workspace),
            RAGStore._project_root_identity(other),
        ),
    )

    result = store.ingest_document(
        root=str(root), workspace=workspace, content="must not be indexed"
    )

    assert result["success"] is False
    assert "different repository root" in result["error"]
    assert result["error_code"] == "rag_workspace_binding_conflict"
    assert result["status_code"] == 409
    assert result["retryable"] is False
    assert _api_result_http_response(result)[0] == 409
    with closing(sqlite3.connect(db_path)) as con, con:
        assert con.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0


def test_document_ingest_reports_workspace_busy_as_retryable(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    store, _db_path = _store(tmp_path)

    def raise_busy(**_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "_prepare_ingest_workspace", raise_busy)
    result = store.ingest_document(
        root=str(root), workspace="workspace", content="deferred while busy"
    )

    assert result["success"] is False
    assert result["error_code"] == "rag_workspace_busy"
    assert result["status_code"] == 503
    assert result["retryable"] is True
    assert result["retry_after_seconds"] == 5


def test_document_ingest_maps_workspace_permission_denial_without_path_details(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    store, _db_path = _store(tmp_path)

    def deny(**_kwargs):
        raise PermissionError("private path detail")

    monkeypatch.setattr(store, "_prepare_ingest_workspace", deny)
    result = store.ingest_document(
        root=str(root), workspace="workspace", content="denied"
    )

    assert result["success"] is False
    assert result["error_code"] == "permission_denied"
    assert result["status_code"] == 403
    assert result["error"] == "RAG workspace access denied"
    assert "private path detail" not in str(result)


def test_document_ingest_sanitizes_unexpected_workspace_prepare_error(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    store, _db_path = _store(tmp_path)

    def fail(**_kwargs):
        raise RuntimeError("private path detail")

    monkeypatch.setattr(store, "_prepare_ingest_workspace", fail)
    result = store.ingest_document(
        root=str(root), workspace="workspace", content="failed"
    )

    assert result["success"] is False
    assert result["error_code"] == "rag_workspace_prepare_failed"
    assert result["status_code"] == 500
    assert result["retryable"] is False
    assert result["failure_kind"] == "RuntimeError"
    assert result["error"] == "RAG workspace preparation failed"
    assert "private path detail" not in str(result)


def test_diagram_ingest_rejects_paths_outside_authorized_root(tmp_path):
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    external_image = outside / "architecture.png"
    external_image.write_bytes(b"not-read")
    workspace = "explicit-project-workspace"
    store, db_path = _store(tmp_path)

    result = store.ingest_diagram(
        root=str(root), workspace=workspace, image_path=str(external_image)
    )

    assert result["success"] is False
    assert "inside the authorized repository root" in result["error"]
    with closing(sqlite3.connect(db_path)) as con, con:
        assert con.execute("SELECT COUNT(*) FROM rag_meta").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 0
