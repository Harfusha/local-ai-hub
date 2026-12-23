from __future__ import annotations

import inspect
import math
import json
import os
import statistics
import sqlite3
import struct
import subprocess
import sys
import time
from contextlib import closing
from types import ModuleType, SimpleNamespace

import pytest
from local_ai_hub import mcp_server
from local_ai_hub import rag as rag_module
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.rag import RAGStore
from local_ai_hub import reranker as reranker_module
from local_ai_hub.model_capability_matrix import RERANKER_EVALUATION_ID, RERANKER_PURPOSE, host_fingerprint
from local_ai_hub.reranker import Reranker


def test_rag_import_does_not_require_unowned_policy_adapter():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = os.environ.copy()
    env["PYTHONPATH"] = os.path.join(root, "src")
    code = (
        "import sys; "
        "sys.modules['local_ai_hub.project_policy_adapter'] = None; "
        "from local_ai_hub.rag import RAGStore"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr


def test_rag_publish_budget_error_identifies_overrun_stage(monkeypatch):
    monkeypatch.setattr(rag_module.time, "monotonic", lambda: 15.25)

    with pytest.raises(TimeoutError, match=r"stage=insert_fts.*elapsed_ms=5250.*budget_ms=5000"):
        rag_module._check_rag_publish_budget(
            started_at=10.0,
            stage="insert_fts",
            budget_seconds=5.0,
        )


def test_rag_batch_publish_budget_failure_reports_stage_and_rolls_back(tmp_path, monkeypatch):
    store = _store(tmp_path)
    (tmp_path / "sample.py").write_text("def sample():\n    return 1\n", encoding="utf-8")

    class _Services:
        def embed(self, texts, **_kwargs):
            batch = list(texts)
            return {
                "success": True,
                "embedding_space_id": "batch-publish-budget-test-space",
                "embeddings": [[1.0, 0.0] for _ in batch],
            }

    _install_test_embedding_route(store, _Services())
    observed_stages = []

    def _check_budget(*, started_at, stage, budget_seconds):
        observed_stages.append(stage)
        if stage == "insert_chunks":
            raise TimeoutError(
                "RAG publish budget exceeded: stage=insert_chunks elapsed_ms=5250 budget_ms=5000"
            )

    monkeypatch.setattr(rag_module, "_check_rag_publish_budget", _check_budget)
    result = store.index_paths_step(
        str(tmp_path), workspace="batch-publish-budget", paths=["sample.py"],
    )

    assert result["success"] is False
    assert result["error"] == "publish_failed"
    assert result["error_detail"] == (
        "RAG publish budget exceeded: stage=insert_chunks elapsed_ms=5250 budget_ms=5000"
    )
    assert observed_stages == ["inspect_fts", "delete_old_rows", "insert_chunks"]
    files, chunks, fts, *_ = _rag_snapshot(store, "batch-publish-budget")
    assert files == []
    assert chunks == []
    assert fts == []


def _store(tmp_path):
    return RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {},
            "cpu_retrieval": {},
            "workspace_cache": {},
            "rag": {"extensions": [".py", ".md", ".svg"], "ignore_dirs": []},
            "resilience": {"singleflight_wait_timeout_seconds": 2},
            "features": {"reranker": True},
        }
    )


_TEST_EMBEDDING_ROUTE = {
    "language": "en", "model": "t11-fixture-embedding", "backend": "test", "device": "cpu",
    "model_digest": "e" * 64, "receipt_id": "t11-qualified-fixture-route",
    "host_fingerprint": "t11-test-host", "runtime_fingerprint": "f" * 64,
    "artifact_attestation": {
        "artifact_digest": "e" * 64, "pin_mode": "immutable_digest",
        "attestation_id": "t11-fixture-attestation",
    },
}


def _install_test_embedding_route(store, services):
    """Exercise downstream RAG contracts with a synthetic qualified English route."""
    store._embedding_retrieval_route = lambda operation, *, language=None: (
        _TEST_EMBEDDING_ROUTE if operation in {"document", "query"} and language == "en" else None
    )

    class _QualifiedTestServices:
        def embed(self, texts, **kwargs):
            result = services.embed(texts, **kwargs)
            if not isinstance(result, dict):
                return result
            result = dict(result)
            result.update({key: _TEST_EMBEDDING_ROUTE[key] for key in (
                "model", "backend", "device", "model_digest",
            )})
            result.setdefault("embedding_space_id", "t11-qualified-test-space")
            return result

        def __getattr__(self, name):
            return getattr(services, name)

    store.services = _QualifiedTestServices()


def _decode_embedding(raw):
    if isinstance(raw, (bytes, memoryview)):
        assert len(raw) % 4 == 0
        return list(struct.unpack(f"={len(raw) // 4}f", bytes(raw)))
    return json.loads(raw)


def _chunk_text(store, workspace: str, path: str) -> str:
    with closing(store._connect()) as con:
        row = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no LIMIT 1",
            (workspace, path),
        ).fetchone()
    return str(row[0]) if row else ""


def _rag_snapshot(store, workspace: str):
    with closing(store._connect()) as con:
        files = con.execute(
            "SELECT path,mtime_ns,size,content_hash FROM files WHERE workspace=? ORDER BY path",
            (workspace,),
        ).fetchall()
        chunks = con.execute(
            "SELECT path,chunk_no,content_hash,text,embedding,embedding_space FROM chunks "
            "WHERE workspace=? ORDER BY path,chunk_no",
            (workspace,),
        ).fetchall()
        fts = con.execute(
            "SELECT path,chunk_no,text FROM chunk_fts WHERE workspace=? ORDER BY path,chunk_no",
            (workspace,),
        ).fetchall()
        embedding_space = store._stored_workspace_embedding_space(con, workspace)
        generation = store._workspace_index_generation(con, workspace)
    return files, chunks, fts, embedding_space, generation


def _inject_sqlite_write_failure(
    store, monkeypatch, sql_prefix, *, max_failures=1, error_message="injected sqlite write failure"
):
    connect = store._connect
    state = {"attempts": 0}

    class _FailingConnection:
        def __init__(self, connection):
            self._connection = connection

        def _fail_if_requested(self, sql):
            if str(sql).lstrip().startswith(sql_prefix):
                state["attempts"] += 1
                if max_failures is None or state["attempts"] <= max_failures:
                    raise sqlite3.OperationalError(error_message)

        def execute(self, sql, *args):
            self._fail_if_requested(sql)
            return self._connection.execute(sql, *args)

        def executemany(self, sql, rows):
            self._fail_if_requested(sql)
            return self._connection.executemany(sql, rows)

        def close(self):
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    monkeypatch.setattr(store, "_connect", lambda: _FailingConnection(connect()))
    return state


def test_document_ingest_embeds_title_metadata_and_content(tmp_path):
    store = _store(tmp_path)
    embedded_texts = []

    class _RecordingServices:
        def embed(self, texts, **_kwargs):
            batch = list(texts)
            embedded_texts.extend(batch)
            return {
                "success": True,
                "embedding_space_id": "document-ingestion-test-space",
                "embeddings": [[1.0, 0.0] for _ in batch],
            }

    _install_test_embedding_route(store, _RecordingServices())
    result = store.ingest_document(root=str(tmp_path),  title="Credential Rotation Plan", metadata={"language": "en", "owner": "identity-team", "revision": 7}, workspace="specs", content="The system rotates service credentials weekly.")

    assert result["success"] is True
    embedded_text = "\n".join(embedded_texts)
    assert "Title: Credential Rotation Plan" in embedded_text
    assert '"owner":"identity-team"' in embedded_text
    assert '"revision":7' in embedded_text
    assert "Content:\nThe system rotates service credentials weekly." in embedded_text


def test_document_ingest_indexes_title_and_metadata(tmp_path):
    store = _store(tmp_path)

    result = store.ingest_document(root=str(tmp_path),  title="Credential Rotation Plan", metadata={"owner": "identity-team", "revision": 7}, workspace="specs", content="The system rotates service credentials weekly.")

    assert result["success"] is True
    assert result["embedded"] is False
    assert result["embedding_status"] == "degraded"
    assert result["degraded"] is True
    indexed = _chunk_text(store, "specs", "doc:Credential Rotation Plan")
    assert "Title: Credential Rotation Plan" in indexed
    assert '"owner":"identity-team"' in indexed
    assert '"revision":7' in indexed
    assert "Content:\nThe system rotates service credentials weekly." in indexed


def test_document_ingest_keeps_lexical_content_on_incomplete_embedding_batch(tmp_path):
    store = _store(tmp_path)

    class _OneVectorServices:
        def embed(self, texts, **_kwargs):
            return {"success": True, "embeddings": [[0.1, 0.2]]}

    _install_test_embedding_route(store, _OneVectorServices())
    result = store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title="Long document", workspace="specs", content="x" * 1200)

    assert result["success"] and result["degraded"] and not result["embedded"]
    assert result["fallback"] == "embedding_count_mismatch"
    assert result["embedding_retryable"] is True
    files, chunks, fts, *_ = _rag_snapshot(store, "specs")
    assert files and chunks and all(not row[4] for row in chunks)


def test_document_ingest_reports_real_embedding_success(tmp_path):
    store = _store(tmp_path)

    class _VectorServices:
        def embed(self, texts, **_kwargs):
            return {"success": True, "embeddings": [[0.1, 0.2] for _ in texts]}

    _install_test_embedding_route(store, _VectorServices())
    result = store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title="Embedded", workspace="specs", content="A fully embedded document.")

    assert result["success"] is True
    assert result["embedded"] is True
    assert result["embedded_chunks"] == result["chunks_ingested"]
    assert result["embedding_status"] == "embedded"
    assert result["degraded"] is False
    found = store.search("embedded", workspace="specs", language="en", use_reranker=False, semantic_only=True)
    assert found["success"] is True
    assert found.get("degraded") is not True
    assert found["results"][0]["path"] == "doc:Embedded"


@pytest.mark.parametrize("stored_version", [None, "obsolete-chunker"])
def test_document_ingest_does_not_relabel_existing_stale_workspace(tmp_path, stored_version):
    store = _store(tmp_path)
    workspace = "specs"
    assert store.ingest_document(root=str(tmp_path), title="Old", workspace=workspace, content="old content")["success"] is True
    key = store._workspace_chunker_version_key(workspace)
    with closing(store._connect()) as con, con:
        con.execute("DELETE FROM rag_meta WHERE key=?", (key,))
        if stored_version is not None:
            con.execute("INSERT INTO rag_meta(key,value) VALUES(?,?)", (key,stored_version))

    assert store.ingest_document(root=str(tmp_path), title="New", workspace=workspace, content="new content")["success"] is True

    with closing(store._connect()) as con:
        assert store._stored_workspace_chunker_version(con, workspace) == stored_version
        assert not store._workspace_chunker_index_is_current(con, workspace)


def test_document_ingest_replay_replaces_one_stable_document_snapshot(tmp_path):
    store = _store(tmp_path)
    content = "repeatable section " * 90

    first = store.ingest_document(root=str(tmp_path),  title="Replay Safe", workspace="specs", content=content)
    second = store.ingest_document(root=str(tmp_path),  title="Replay Safe", workspace="specs", content=content)

    assert first["success"] is True
    assert second["success"] is True
    assert first["chunks_ingested"] == second["chunks_ingested"]
    with closing(store._connect()) as con:
        files = con.execute(
            "SELECT COUNT(*) FROM files WHERE workspace=? AND path=?",
            ("specs", "doc:Replay Safe"),
        ).fetchone()[0]
        chunks = con.execute(
            "SELECT COUNT(*) FROM chunks WHERE workspace=? AND path=?",
            ("specs", "doc:Replay Safe"),
        ).fetchone()[0]

    assert files == 1
    assert chunks == second["chunks_ingested"]


def test_document_ingest_retries_publish_busy_without_reembedding(tmp_path, monkeypatch):
    store = _store(tmp_path)

    class _CountingServices:
        def __init__(self):
            self.calls = 0

        def embed(self, texts, **_kwargs):
            self.calls += 1
            return {"success": True, "embeddings": [[0.1, 0.2] for _ in texts]}

    services = _CountingServices()
    _install_test_embedding_route(store, services)
    state = {"failures": 1, "begins": 0}

    class _FlakyConnection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            if sql == "BEGIN IMMEDIATE":
                state["begins"] += 1
                if state["failures"]:
                    state["failures"] -= 1
                    raise sqlite3.OperationalError("database is locked")
            return self._connection.execute(sql, *args)

        def close(self):
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    connect = store._connect
    monkeypatch.setattr(store, "_connect", lambda: _FlakyConnection(connect()))

    result = store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title="Busy", workspace="specs", content="retryable publication")

    assert result["success"] is True
    # One transaction binds the empty workspace to its physical root before
    # the two publication attempts (one busy, one successful).
    assert state["begins"] == 3
    assert services.calls == 1


def test_document_ingest_disk_full_keeps_previous_snapshot(tmp_path, monkeypatch):
    store = _store(tmp_path)
    title = "Atomic Document"
    assert store.ingest_document(root=str(tmp_path),  title=title, workspace="specs", content="old content")["success"] is True

    class _DiskFullConnection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            return self._connection.execute(sql, *args)

        def executemany(self, sql, rows):
            if sql.startswith("INSERT INTO chunks"):
                raise sqlite3.OperationalError("database or disk is full")
            return self._connection.executemany(sql, rows)

        def close(self):
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    connect = store._connect
    monkeypatch.setattr(store, "_connect", lambda: _DiskFullConnection(connect()))

    result = store.ingest_document(root=str(tmp_path),  title=title, workspace="specs", content="new content")
    monkeypatch.setattr(store, "_connect", connect)

    assert result["success"] is False
    assert "old content" in _chunk_text(store, "specs", f"doc:{title}")
    assert "new content" not in _chunk_text(store, "specs", f"doc:{title}")


@pytest.mark.parametrize("failed_statement", ["INSERT INTO chunk_fts", "DELETE FROM chunk_fts"])
def test_incremental_index_fts_write_failure_keeps_previous_snapshot(
    tmp_path, monkeypatch, failed_statement
):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    path = root / "module.py"
    path.write_text("before = 'old snapshot'\n", encoding="utf-8")

    class _VectorServices:
        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "embedding_space_id": "atomic-index-test-space",
                "embeddings": [[0.25, 0.75] for _ in texts],
            }

    _install_test_embedding_route(store, _VectorServices())
    workspace = "atomic-index-workspace"
    assert store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])["success"] is True
    previous = _rag_snapshot(store, workspace)

    path.write_text("after = 'new snapshot'\n", encoding="utf-8")
    injected = _inject_sqlite_write_failure(store, monkeypatch, failed_statement)
    result = store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])

    assert result["success"] is False
    assert result["retryable"] is False
    assert injected["attempts"] == 1
    assert _rag_snapshot(store, workspace) == previous


def test_incremental_index_updates_only_changed_project_file_owners(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    first = root / "first.py"
    second = root / "second.py"
    first.write_text("first = 1\n", encoding="utf-8")
    second.write_text("second = 2\n", encoding="utf-8")

    class _VectorServices:
        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "embedding_space_id": "owner-row-incremental-test-space",
                "embeddings": [[0.25, 0.75] for _ in texts],
            }

    _install_test_embedding_route(store, _VectorServices())
    workspace = "owner-row-incremental-workspace"
    assert store.index(root=str(root), document_languages={"first.py": "en", "second.py": "en"},  workspace=workspace)["success"] is True

    first.write_text("first = 3\n", encoding="utf-8")
    owner_statements = []
    connect = store._connect

    class _ObservedConnection:
        def __init__(self, connection):
            self._connection = connection
            self._connection.set_trace_callback(
                lambda sql: owner_statements.append(sql)
                if "project_file_owners" in sql
                else None
            )

        def close(self):
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    monkeypatch.setattr(store, "_connect", lambda: _ObservedConnection(connect()))
    result = store.index(root=str(root), document_languages={"first.py": "en", "second.py": "en"},  workspace=workspace)

    assert result["success"] is True
    owner_deletes = [
        sql for sql in owner_statements if sql.startswith("DELETE FROM project_file_owners")
    ]
    owner_inserts = [
        sql for sql in owner_statements if sql.startswith("INSERT OR IGNORE INTO project_file_owners")
    ]
    assert len(owner_deletes) == 1
    assert "AND path='first.py'" in owner_deletes[0]
    assert len(owner_inserts) == 1
    assert "'first.py'" in owner_inserts[0]
    with closing(connect()) as con:
        owners = con.execute(
            "SELECT root,path FROM project_file_owners WHERE workspace=? ORDER BY path",
            (workspace,),
        ).fetchall()
    assert [(row[0], row[1]) for row in owners] == [
        (str(root), "first.py"),
        (str(root), "second.py"),
    ]


@pytest.mark.parametrize("failed_statement", ["INSERT INTO chunk_fts", "DELETE FROM chunk_fts"])
def test_full_index_fts_write_failure_keeps_previous_snapshot(
    tmp_path, monkeypatch, failed_statement
):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    path = root / "module.py"
    path.write_text("before = 'old snapshot'\n", encoding="utf-8")

    class _VectorServices:
        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "embedding_space_id": "atomic-full-index-test-space",
                "embeddings": [[0.25, 0.75] for _ in texts],
            }

    _install_test_embedding_route(store, _VectorServices())
    workspace = "atomic-full-index-workspace"
    assert store.index(root=str(root), document_languages={"module.py": "en"},  workspace=workspace)["success"] is True
    previous = _rag_snapshot(store, workspace)

    path.write_text("after = 'new snapshot'\n", encoding="utf-8")
    injected = _inject_sqlite_write_failure(store, monkeypatch, failed_statement)
    result = store.index(root=str(root), document_languages={"module.py": "en"},  workspace=workspace)

    assert result["success"] is False
    assert result["retryable"] is False
    assert injected["attempts"] == 1
    assert _rag_snapshot(store, workspace) == previous


@pytest.mark.parametrize("failed_statement", ["INSERT INTO chunk_fts", "DELETE FROM chunk_fts"])
def test_document_ingest_fts_write_failure_keeps_previous_snapshot(
    tmp_path, monkeypatch, failed_statement
):
    store = _store(tmp_path)
    class _VectorServices:
        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "embedding_space_id": "atomic-document-test-space",
                "embeddings": [[0.25, 0.75] for _ in texts],
            }

    _install_test_embedding_route(store, _VectorServices())
    title = "Atomic FTS Document"
    assert store.ingest_document(root=str(tmp_path),  title=title, workspace="specs", content="before snapshot")["success"] is True
    previous = _rag_snapshot(store, "specs")

    injected = _inject_sqlite_write_failure(store, monkeypatch, failed_statement)
    result = store.ingest_document(root=str(tmp_path),  title=title, workspace="specs", content="after snapshot")

    assert result["success"] is False
    assert result["retryable"] is False
    assert injected["attempts"] == 1
    assert _rag_snapshot(store, "specs") == previous


@pytest.mark.parametrize("operation", ["incremental_index", "document_ingest"])
def test_exhausted_publish_busy_retries_preserve_snapshot_and_report_retryable(
    tmp_path, monkeypatch, operation
):
    store = _store(tmp_path)
    if operation == "incremental_index":
        root = tmp_path / "project"
        root.mkdir()
        path = root / "module.py"
        path.write_text("before = 'old snapshot'\n", encoding="utf-8")

        class _VectorServices:
            def __init__(self):
                self.calls = 0

            def embed(self, texts, **_kwargs):
                self.calls += 1
                return {
                    "success": True,
                    "embedding_space_id": "busy-index-test-space",
                    "embeddings": [[0.5, 0.5] for _ in texts],
                }

        services = _VectorServices()
        _install_test_embedding_route(store, services)
        workspace = "busy-index-workspace"
        assert store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])["success"] is True
        previous = _rag_snapshot(store, workspace)
        path.write_text("after = 'new snapshot'\n", encoding="utf-8")
        invoke = lambda: store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])
        expected_error = "publish_failed"
    else:
        title = "Busy Document"
        class _DocumentVectorServices:
            def embed(self, texts, **_kwargs):
                return {
                    "success": True,
                    "embedding_space_id": "busy-document-test-space",
                    "embeddings": [[0.5, 0.5] for _ in texts],
                }

        _install_test_embedding_route(store, _DocumentVectorServices())
        assert store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title=title, workspace="specs", content="before snapshot")["success"] is True
        previous = _rag_snapshot(store, "specs")
        invoke = lambda: store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title=title, workspace="specs", content="after snapshot")
        expected_error = "ingest_publish_failed"

    injected = _inject_sqlite_write_failure(
        store,
        monkeypatch,
        "BEGIN IMMEDIATE",
        max_failures=None,
        error_message="database is locked",
    )
    result = invoke()

    assert result["success"] is False
    assert result["error"] == expected_error
    assert result["retryable"] is True
    assert result["status_code"] == 503
    assert result["error_code"] == "rag_workspace_busy"
    assert result["terminal"] is False
    assert result["retry_after_seconds"] == 5
    assert 1 < injected["attempts"] <= store._sqlite_write_retries + 1
    assert _rag_snapshot(
        store,
        "busy-index-workspace" if operation == "incremental_index" else "specs",
    ) == previous
    if operation == "incremental_index":
        assert services.calls == 2


def test_full_index_busy_publish_returns_retryable_status_and_preserves_snapshot(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    path = root / "module.py"
    path.write_text("before = 'old snapshot'\n", encoding="utf-8")

    class _VectorServices:
        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "embedding_space_id": "busy-full-index-test-space",
                "embeddings": [[0.5, 0.5] for _ in texts],
            }

    _install_test_embedding_route(store, _VectorServices())
    workspace = "busy-full-index-workspace"
    assert store.index(root=str(root), document_languages={"module.py": "en"}, workspace=workspace)["success"] is True
    previous = _rag_snapshot(store, workspace)
    path.write_text("after = 'new snapshot'\n", encoding="utf-8")

    injected = _inject_sqlite_write_failure(
        store, monkeypatch, "BEGIN IMMEDIATE", max_failures=None, error_message="database is locked",
    )
    result = store.index(root=str(root), document_languages={"module.py": "en"}, workspace=workspace)

    assert result["success"] is False
    assert result["error_code"] == "rag_workspace_busy"
    assert result["status_code"] == 503
    assert result["terminal"] is False
    assert result["retryable"] is True
    assert result["retry_after_seconds"] == 5
    assert injected["attempts"] > 1
    assert _rag_snapshot(store, workspace) == previous


def test_full_index_embedder_failure_is_sanitized_and_does_not_publish(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("def sample(): return 1\n", encoding="utf-8")

    class _FailingServices:
        def embed(self, _texts, **_kwargs):
            raise RuntimeError("C:/private/project/embedding.sqlite")

    _install_test_embedding_route(store, _FailingServices())
    result = store.index(root=str(root), document_languages={"module.py": "en"}, workspace="embed-failure")

    assert result["success"] is False
    assert result["error_code"] == "document_embedding_failed"
    assert result["status_code"] == 502
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert result["failure_kind"] == "RuntimeError"
    assert "embedding.sqlite" not in str(result)
    assert _rag_snapshot(store, "embed-failure")[0] == []


def test_background_index_defers_queue_rejection_without_claiming_success(tmp_path, monkeypatch):
    from local_ai_hub.scheduler import QueueFullError

    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("def sample(): return 1\n", encoding="utf-8")

    class _BusyServices:
        def embed(self, _texts, **_kwargs):
            raise QueueFullError("private scheduler details", reason="vram_budget", retryable=True)

    _install_test_embedding_route(store, _BusyServices())
    result = store.index_paths_step(
        root=str(root), workspace="background-busy", paths=["module.py"],
        document_languages={"module.py": "en"},
    )

    assert result["success"] is False
    assert result["error_code"] == "vram_budget"
    assert result["status_code"] == 503
    assert result["operation_not_started"] is True
    assert result["request_not_sent"] is True
    assert result["terminal"] is False
    assert result["retryable"] is True
    assert result["retry_after_seconds"] == 5
    assert "private scheduler details" not in str(result)
    assert _rag_snapshot(store, "background-busy")[0] == []


def test_background_index_timeout_is_unknown_and_sanitized(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("def sample(): return 1\n", encoding="utf-8")

    class _TimedOutServices:
        def embed(self, _texts, **_kwargs):
            raise TimeoutError("C:/private/project/provider.log")

    _install_test_embedding_route(store, _TimedOutServices())
    result = store.index_paths_step(
        root=str(root), workspace="background-timeout", paths=["module.py"],
        document_languages={"module.py": "en"},
    )

    assert result["success"] is False
    assert result["error_code"] == "embedding_timeout"
    assert result["status_code"] == 503
    assert result["failure_kind"] == "TimeoutError"
    assert result["timed_out"] is True
    assert result["outcome_unknown"] is True
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "provider.log" not in str(result)
    assert _rag_snapshot(store, "background-timeout")[0] == []


def test_index_paths_step_rejects_missing_embedding_space_without_inference(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("value = 'stable chunk'\n", encoding="utf-8")

    class _VectorServices:
        def __init__(self):
            self.calls = 0

        def embed(self, texts, **_kwargs):
            self.calls += 1
            return {
                "success": True,
                "embedding_space_id": "legacy-inferred-test-space",
                "embeddings": [[0.25, 0.75] for _ in texts],
            }

    services = _VectorServices()
    _install_test_embedding_route(store, services)
    workspace = "legacy-incremental-workspace"
    assert store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])["success"] is True
    space_key = store._workspace_embedding_space_key(workspace)
    with closing(store._connect()) as con:
        con.execute("DELETE FROM rag_meta WHERE key=?", (space_key,))
        con.commit()

    previous = _rag_snapshot(store, workspace)
    result = store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])

    assert result["success"] is False
    assert result["error"] == "embedding_space_rebuild_required"
    assert "explicit workspace reindex" in result["recovery_instruction"]
    assert services.calls == 1
    assert _rag_snapshot(store, workspace) == previous


def test_index_paths_step_rejects_unbound_vectors_even_without_pending_paths(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("value = 'stable chunk'\n", encoding="utf-8")

    class _VectorServices:
        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "embedding_space_id": "legacy-noop-test-space",
                "embeddings": [[0.5, 0.5] for _ in texts],
            }

    _install_test_embedding_route(store, _VectorServices())
    workspace = "legacy-noop-workspace"
    assert store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])["success"] is True
    space_key = store._workspace_embedding_space_key(workspace)
    with closing(store._connect()) as con:
        con.execute("DELETE FROM rag_meta WHERE key=?", (space_key,))
        con.commit()
    previous = _rag_snapshot(store, workspace)

    result = store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=[])

    assert result["success"] is False
    assert result["error"] == "embedding_space_rebuild_required"
    assert "explicit workspace reindex" in result["recovery_instruction"]
    assert _rag_snapshot(store, workspace) == previous


def test_index_paths_step_requests_rebuild_for_mixed_legacy_embedding_spaces(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "module.py").write_text("value = 'stable chunk'\n", encoding="utf-8")

    class _VectorServices:
        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "embedding_space_id": "legacy-first-test-space",
                "embeddings": [[0.25, 0.75] for _ in texts],
            }

    _install_test_embedding_route(store, _VectorServices())
    workspace = "legacy-mixed-workspace"
    assert store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])["success"] is True
    space_key = store._workspace_embedding_space_key(workspace)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            (workspace, "other.py", 0, "other-hash", "other chunk", "[0.5,0.5]", "legacy-second-test-space"),
        )
        con.execute("DELETE FROM rag_meta WHERE key=?", (space_key,))
        con.commit()
    previous = _rag_snapshot(store, workspace)

    result = store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=[])

    assert result["success"] is False
    assert result["error"] == "embedding_space_rebuild_required"
    assert result["rebuild_required"] is True
    assert result["retryable"] is False
    assert _rag_snapshot(store, workspace) == previous


def test_document_ingest_bounds_batches_and_preserves_long_document_order(tmp_path):
    store = _store(tmp_path)
    title = "Large Ordered Document"
    content = " ".join(
        f"section-{index:04d} " + ("payload " * 112)
        for index in range(75)
    )
    indexed_text = f"Title: {title}\nMetadata: {{\"language\":\"en\"}}\nContent:\n{content.strip()}"
    expected_chunks = store._text_chunks(indexed_text, size=1000, overlap=100)
    assert len(expected_chunks) > 64
    assert len(set(expected_chunks)) == len(expected_chunks)
    expected_positions = {text: index + 1 for index, text in enumerate(expected_chunks)}

    class _RecordingServices:
        def __init__(self):
            self.calls = []

        def embed(self, texts, **_kwargs):
            batch = list(texts)
            self.calls.append(batch)
            return {
                "success": True,
                "backend": "test",
                "model": "bounded-document-test-model",
                "embedding_space_id": "bounded-document-test-space",
                "embeddings": [[float(expected_positions[text]), 1.0] for text in batch],
            }

    services = _RecordingServices()
    _install_test_embedding_route(store, services)

    result = store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title=title, workspace="specs", content=content)

    assert result["success"] is True
    assert result["embedded"] is True
    assert [len(batch) for batch in services.calls] == [64, len(expected_chunks) - 64]
    assert [text for batch in services.calls for text in batch] == expected_chunks
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT chunk_no,text,embedding FROM chunks "
            "WHERE workspace=? AND path=? ORDER BY chunk_no",
            ("specs", f"doc:{title}"),
        ).fetchall()
    assert [(int(row[0]), str(row[1])) for row in rows] == list(enumerate(expected_chunks))
    assert [_decode_embedding(row[2]) for row in rows] == [
        [float(index + 1), 1.0] for index in range(len(expected_chunks))
    ]


def test_document_ingest_keeps_lexical_content_on_failed_later_embedding_batch(tmp_path):
    store = _store(tmp_path)
    title = "Partial Ordered Document"
    content = " ".join(
        f"section-{index:04d} " + ("payload " * 112)
        for index in range(75)
    )
    indexed_text = f"Title: {title}\nMetadata: {{\"language\":\"en\"}}\nContent:\n{content.strip()}"
    expected_chunks = store._text_chunks(indexed_text, size=1000, overlap=100)
    assert len(expected_chunks) > 64

    class _FailSecondBatchServices:
        def __init__(self):
            self.calls = []

        def embed(self, texts, **_kwargs):
            batch = list(texts)
            self.calls.append(batch)
            if len(self.calls) == 2:
                return {"success": False, "error": "backend unavailable"}
            return {
                "success": True,
                "embedding_space_id": "partial-document-test-space",
                "embeddings": [[0.5, 0.25] for _ in batch],
            }

    services = _FailSecondBatchServices()
    _install_test_embedding_route(store, services)

    result = store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title=title, workspace="specs", content=content)

    assert result["success"] and result["degraded"] and not result["embedded"]
    assert result["fallback"] == "document_embedding_failed"
    assert [len(batch) for batch in services.calls] == [64, len(expected_chunks) - 64]
    assert [text for batch in services.calls for text in batch] == expected_chunks
    files, chunks, fts, *_ = _rag_snapshot(store, "specs")
    assert files and chunks and all(not row[4] for row in chunks)


def test_document_ingest_keeps_lexical_content_on_overlong_later_batch(tmp_path):
    store = _store(tmp_path)
    title = "Overlong Ordered Document"
    content = " ".join(
        f"section-{index:04d} " + ("payload " * 112)
        for index in range(75)
    )
    indexed_text = f"Title: {title}\nMetadata: {{\"language\":\"en\"}}\nContent:\n{content.strip()}"
    expected_chunks = store._text_chunks(indexed_text, size=1000, overlap=100)
    assert len(expected_chunks) > 64
    expected_positions = {text: index + 1 for index, text in enumerate(expected_chunks)}

    class _OverlongSecondBatchServices:
        def __init__(self):
            self.calls = []

        def embed(self, texts, **_kwargs):
            batch = list(texts)
            self.calls.append(batch)
            if len(self.calls) == 2:
                return {
                    "success": True,
                    "embedding_space_id": "overlong-document-test-space",
                    "embeddings": [[999.0, 1.0] for _ in range(len(batch) + 1)],
                }
            return {
                "success": True,
                "embedding_space_id": "overlong-document-test-space",
                "embeddings": [[float(expected_positions[text]), 1.0] for text in batch],
            }

    services = _OverlongSecondBatchServices()
    _install_test_embedding_route(store, services)

    result = store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title=title, workspace="specs", content=content)

    assert result["success"] and result["degraded"] and not result["embedded"]
    assert result["fallback"] == "embedding_count_mismatch"
    assert [len(batch) for batch in services.calls] == [64, len(expected_chunks) - 64]
    assert [text for batch in services.calls for text in batch] == expected_chunks
    files, chunks, fts, *_ = _rag_snapshot(store, "specs")
    assert files and chunks and all(not row[4] for row in chunks)


def test_heuristic_rerank_scores_and_orders_every_candidate(tmp_path):
    store = _store(tmp_path)

    class _FixedServices:
        def embed(self, texts, *, query=False, **_kwargs):
            vectors = [[1.0, 0.0] if query or "Credential Rotation Plan" in text else [0.0, 1.0] for text in texts]
            return {"success": True, "model": "fixed", "backend": "test", "embeddings": vectors}

    _install_test_embedding_route(store, _FixedServices())
    workspace = "heuristic-rerank"
    store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title="Credential Rotation Plan", workspace=workspace, content="Rotate authentication credentials weekly.")
    store.ingest_document(root=str(tmp_path),  metadata={"language": "en"}, title="Cafeteria Menu", workspace=workspace, content="Soup and tea are served at lunch.")

    result = store.search("credential rotation", language="en", top_k=2, use_reranker=True, workspace=workspace)

    assert result["success"] is True
    assert result["reranked"] is False
    assert result["degraded"] is True
    assert result["results"][0]["path"] == "doc:Credential Rotation Plan"
    assert all("heuristic_rerank_score" in row for row in result["results"])


def test_docset_rejects_empty_names_without_index_or_search(tmp_path, monkeypatch):
    store = _store(tmp_path)
    monkeypatch.setattr(store, "index", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("indexed empty docset")))
    monkeypatch.setattr(store, "search", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("searched empty docset")))

    assert store.docset_index("  ", root=str(tmp_path))["success"] is False
    assert store.docset_index(None, root=str(tmp_path))["success"] is False
    assert store.docset_search("\t", query="query")["success"] is False


def test_raster_diagram_reports_metadata_only_and_indexes_caption_metadata(tmp_path):
    store = _store(tmp_path)
    image = tmp_path / "network.png"
    image.write_bytes(b"not decoded by metadata-only ingestion")

    result = store.ingest_diagram(root=str(tmp_path),  caption="Private edge routing", metadata={"owner": "platform", "revision": 4}, workspace="diagrams", image_path=str(image))

    assert result["success"] is True
    assert result["diagram_content_mode"] == "metadata_only"
    assert result["vision_or_ocr_used"] is False
    indexed = _chunk_text(store, "diagrams", f"doc:{result['document_title']}")
    assert "Caption: Private edge routing" in indexed
    assert '"owner":"platform"' in indexed


def test_svg_diagram_reports_extracted_text_provenance(tmp_path):
    store = _store(tmp_path)
    image = tmp_path / "flow.svg"
    image.write_text("<svg><text>Queue Drain</text></svg>", encoding="utf-8")

    result = store.ingest_diagram(root=str(tmp_path),  caption="Drain workflow", workspace="diagrams", image_path=str(image))

    assert result["diagram_content_mode"] == "svg_text_nodes"
    assert result["vision_or_ocr_used"] is False
    indexed = _chunk_text(store, "diagrams", f"doc:{result['document_title']}")
    assert "Queue Drain" in indexed
    assert "Caption: Drain workflow" in indexed


def test_mcp_rag_ingest_accepts_explicit_document_and_diagram_fields(monkeypatch, tmp_path):
    monkeypatch.setattr(
        mcp_server,
        "load_operational_mode",
        lambda _state_dir: OperationalModeSnapshot("active", 0, None),
    )
    parameters = inspect.signature(mcp_server.local_ai_rag).parameters
    assert {"content", "title", "metadata", "image_path", "caption", "root"} <= set(parameters)

    requests = []

    def fake_post(path, payload, **_kwargs):
        requests.append((path, payload))
        return {"success": True}

    monkeypatch.setattr(mcp_server.FEATURES, "rag", True)
    monkeypatch.setattr(mcp_server, "_client_root", lambda value: value)
    monkeypatch.setattr(mcp_server, "_timeout", lambda _kind: 1)
    monkeypatch.setattr(mcp_server.CLIENT, "post", fake_post)
    monkeypatch.setattr(mcp_server, "_compact", lambda value, *_args: value)

    mcp_server.local_ai_rag(
        action="ingest_document",
        root=str(tmp_path),
        workspace="specs",
        content="Explicit content",
        title="Explicit title",
        metadata={"owner": "team"},
    )
    mcp_server.local_ai_rag(
        action="ingest_diagram",
        root=str(tmp_path),
        workspace="diagrams",
        image_path=str(tmp_path / "diagram.png"),
        caption="Explicit caption",
        metadata={"owner": "team"},
    )

    rag_requests = [
        payload for path, payload in requests
        if path in {"/api/rag/ingest_document", "/api/rag/ingest_diagram"}
    ]
    assert rag_requests == [
        {
            "workspace": "specs",
            "root": str(tmp_path),
            "content": "Explicit content",
            "title": "Explicit title",
            "metadata": {"owner": "team"},
        },
        {
            "workspace": "diagrams",
            "root": str(tmp_path),
            "image_path": str(tmp_path / "diagram.png"),
            "caption": "Explicit caption",
            "metadata": {"owner": "team"},
        },
    ]


@pytest.mark.skipif(os.environ.get("T11_REAL_OLLAMA") != "1", reason="set T11_REAL_OLLAMA=1 for isolated live Ollama verification")
@pytest.mark.parametrize("embedding_backend", ["auto", "ollama"])
def test_t11_live_ollama_rag_ingest_and_reranker_truthfulness(tmp_path, embedding_backend):
    from urllib.parse import urlsplit

    ollama_url = os.environ.get("T11_OLLAMA_URL", "")
    parsed = urlsplit(ollama_url)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
            or parsed.port is None or parsed.port == 11434 or parsed.username
            or parsed.password or parsed.path or parsed.query or parsed.fragment):
        pytest.fail("T11_OLLAMA_URL must identify an isolated loopback Ollama port")
    real_reranker = os.environ.get("T11_REAL_RERANKER") == "1"
    if real_reranker:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"

    from local_ai_hub.app import LocalAIApp

    state_dir = (tmp_path / "state").as_posix()
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n' + "\n".join((
            "[server]",
            f"state_dir = {json.dumps(state_dir)}",
            f"ollama_url = {json.dumps(ollama_url)}",
            "auto_start_ollama = false",
            "[mcp_http]",
            "enabled = false",
            "[ollama]",
            "enabled = true",
            "[llama_cpp]",
            "fallback_to_ollama = true",
            "[models]",
            'embedding = "qwen3-embedding:0.6b"',
            f'embedding_backend = "{embedding_backend}"',
            f'reranker_device = {json.dumps(os.environ.get("T11_RERANKER_DEVICE", "auto"))}',
            "[features]",
            "rag = true",
            f"reranker = {'true' if real_reranker else 'false'}",
            "[resilience]",
            "watchdog_enabled = false",
            "",
        )),
        encoding="utf-8",
    )

    app = LocalAIApp(str(config_path))
    try:
        if real_reranker and os.environ.get("T11_RERANKER_DEVICE") == "cpu":
            assert app.rag.reranker.prewarm(), {
                "status": {key: app.rag.reranker.status().get(key) for key in ("model", "load_error")},
                "revision": app.config["models"].get("reranker_revision"),
                "sha256": app.config["models"].get("reranker_sha256"),
            }
        workspace = "t11-live-embedding"
        embedding_results = []
        embed = app.services.embed

        def capture_embed(texts, **kwargs):
            result = embed(texts, **kwargs)
            embedding_results.append({
                "success": bool(result.get("success")),
                "backend": result.get("backend"),
                "model": result.get("model"),
                "error": result.get("error"),
            })
            return result

        app.services.embed = capture_embed
        target = app.rag.ingest_document(root=str(tmp_path),
            workspace=workspace,
            content="Rotate API authentication secrets every seven days.",
            title="Credential Rotation Plan",
            metadata={"owner": "identity-team"},
        )
        app.rag.ingest_document(root=str(tmp_path),
            workspace=workspace,
            content="The cafeteria serves soup and tea during lunch.",
            title="Cafeteria Menu",
        )
        result = app.rag.search(
            "weekly API authentication secret rotation",
            workspace=workspace,
            top_k=2,
            use_reranker=True,
        )

        print("T11_LIVE_EMBED=" + json.dumps(embedding_results, sort_keys=True))
        print("T11_LIVE_SEARCH=" + json.dumps([
            {key: row.get(key) for key in ("path", "score", "embedding_score", "rrf_score", "heuristic_rerank_score")}
            for row in result.get("results", [])
        ], sort_keys=True))
        assert target["embedded"] is True
        assert target["embedding_status"] == "embedded"
        assert result["success"] is True
        assert result["results"][0]["path"] == "doc:Credential Rotation Plan"
        if real_reranker:
            if not result["reranked"]:
                status = app.rag.reranker.status()
                pytest.fail(json.dumps({
                    "fallback": result.get("fallback"), "components": result.get("component_status"),
                    "gpu_reservation": app.scheduler.gpu_reservation_snapshot(),
                    "reranker": {key: status.get(key) for key in
                                 ("enabled", "model", "backend", "device", "loaded", "load_error", "fallback_reason")},
                }))
            assert result["degraded"] is False
            assert result["fallback"] is None

            # Measure warm transformer-only latency separately from the 100k
            # vector scan. Unique query strings bypass pair-cache reuse.
            benchmark_documents = [
                f"Candidate {index}: " + ("credential rotation and access review. " * 24)
                for index in range(16)
            ]
            reranker = app.rag.reranker
            for index in range(2):
                warm = reranker.rerank(
                    f"T11 reranker warmup {index}", benchmark_documents, top_k=8
                )
                assert warm.get("success") is True, warm.get("error")
            samples_ms = []
            identities = set()
            for index in range(20):
                started = time.perf_counter()
                measured = reranker.rerank(
                    f"T11 reranker sample {index}", benchmark_documents, top_k=8
                )
                samples_ms.append((time.perf_counter() - started) * 1000.0)
                assert measured.get("success") is True, measured.get("error")
                assert measured.get("computed") == len(benchmark_documents)
                identities.add((measured.get("backend"), measured.get("device")))
            ordered_ms = sorted(samples_ms)
            p95_index = min(len(ordered_ms) - 1, math.ceil(0.95 * len(ordered_ms)) - 1)
            print("T11_RERANKER_BUDGET=" + json.dumps({
                "model": reranker.model_name,
                "backend_devices": sorted([list(item) for item in identities], key=lambda item: (str(item[0]), str(item[1]))),
                "candidate_count": len(benchmark_documents),
                "warmup_samples": 2,
                "measured_samples": len(samples_ms),
                "p50_ms": round(float(statistics.median(samples_ms)), 3),
                "p95_ms": round(float(ordered_ms[p95_index]), 3),
                "min_ms": round(float(ordered_ms[0]), 3),
                "max_ms": round(float(ordered_ms[-1]), 3),
                "peak_memory": "not measured",
            }, sort_keys=True))
        else:
            assert result["reranked"] is False
            assert result["degraded"] is True
            assert result["fallback"] == "heuristic_rerank"
        print("T11_LIVE_RAG=" + json.dumps({
            "embedding_model": app.config["models"]["embedding"],
            "embedded_chunks": target["embedded_chunks"],
            "top_path": result["results"][0]["path"],
            "reranked": result["reranked"],
            "degraded": result["degraded"],
            "fallback": result["fallback"],
        }, sort_keys=True))
    finally:
        app.close()


def test_configured_reranker_reaches_runtime_admission_without_quality_receipt(tmp_path, monkeypatch):
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {
            "reranker": "BAAI/bge-reranker-base",
            "reranker_backend": "torch",
            "reranker_device": "cpu",
        },
        "features": {"reranker": True, "rag": True, "local_reranking": True},
    })
    runtime_admissions = []

    def unavailable(**kwargs):
        runtime_admissions.append(kwargs)
        return False

    monkeypatch.setattr(reranker, "_ensure_model", unavailable)

    result = reranker.rerank(
        "authenticate token", ["def authenticate_token(token): return token"],
        allow_cpu_fallback=True,
    )

    assert result["success"] is False
    assert result.get("error_code") != "reranker_unqualified"
    assert result["results"] == []
    assert len(runtime_admissions) == 1
    assert runtime_admissions[0]["qualification"] is None
    assert reranker.status()["loaded"] is False


def test_offline_missing_reranker_weights_degrade_without_false_reranked_claim(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    sentence_transformers = ModuleType("sentence_transformers")
    sentence_transformers.CrossEncoder = object
    monkeypatch.setitem(sys.modules, "sentence_transformers", sentence_transformers)
    loader_attempts = []

    def missing_offline_weights(_owner, *, uses_cuda, factory):
        assert uses_cuda is False
        assert callable(factory)
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        assert os.environ["TRANSFORMERS_OFFLINE"] == "1"
        loader_attempts.append(True)
        raise OSError("offline reranker weights missing from cache")

    monkeypatch.setattr(reranker_module, "load_model", missing_offline_weights)
    snapshot = tmp_path / "reranker-snapshot"
    snapshot.mkdir()
    (snapshot / "config.json").write_text("{}", encoding="utf-8")
    model_name = str(snapshot)
    model_digest = reranker_module._snapshot_digest(snapshot)
    assert model_digest is not None
    hardware = {
        "platform": "TestOS", "os": "test", "arch": "x86_64",
        "cpu": {"name": "Test CPU", "logical_cores": 4},
        "ram": {"total_gb": 16}, "gpus": [], "npus": [], "profile": "cpu",
    }
    store = _store(tmp_path)
    state_dir = tmp_path / "state"
    state_dir.mkdir(exist_ok=True)
    store.config["models"].update({
        "reranker": model_name, "reranker_backend": "torch", "reranker_device": "cpu",
    })
    store.config["cpu_retrieval"]["reranker_max_length"] = 128
    store.config["rag"]["rerank_candidates"] = 16
    store.config["features"].update({"rag": True, "local_models": True, "local_reranking": True})
    store.config["_hardware"] = hardware

    reranker = Reranker(store.config)
    store.reranker = reranker

    def deterministic_embed(texts, **_kwargs):
        batch = list(texts)
        return {
            "success": True,
            "embedding_space_id": "offline-missing-reranker-test-space",
            "embeddings": [[float(len(text)), 1.0] for text in batch],
        }

    _install_test_embedding_route(store, SimpleNamespace(embed=deterministic_embed))
    assert reranker.prewarm() is False
    assert loader_attempts == [True]
    root = tmp_path / "offline-reranker-project"
    root.mkdir()
    (root / "auth.py").write_text(
        "def authenticate_token(token):\n    return token\n", encoding="utf-8"
    )
    assert store.index_step(root=str(root), document_languages={"auth.py": "en"},  max_files=8)["success"] is True

    result = store.search(
        "authenticate token", language="en", use_reranker=True, workspace=store.workspace_id(str(root)),
    )

    assert result["success"] is True
    assert result["results"]
    assert result["reranked"] is False
    assert result["degraded"] is True
    assert result["fallback"] == "heuristic_rerank"
    assert reranker.status()["loaded"] is False
    assert "offline reranker weights missing from cache" in reranker.status()["load_error"]


@pytest.mark.parametrize("entrypoint", ["index", "index_paths_step", "index_step"])
def test_index_embedding_calls_are_bounded_for_large_single_file(tmp_path, monkeypatch, entrypoint):
    store = _store(tmp_path)
    store.config["rag"]["dedup_near_duplicates"] = False
    root = tmp_path / "project"
    root.mkdir()
    (root / "large.py").write_text("def large():\n    return 1\n", encoding="utf-8")
    chunks = [f"unique generated chunk {index}: " + ("x" * 120) for index in range(65)]
    monkeypatch.setattr(store, "_chunks", lambda _text, **_kwargs: chunks)

    class _RecordingServices:
        def __init__(self):
            self.calls = []

        def embed(self, texts, **_kwargs):
            batch = list(texts)
            self.calls.append(batch)
            return {
                "success": True,
                "backend": "test",
                "model": "bounded-test-model",
                "embedding_space_id": "bounded-test-space",
                "embeddings": [[float(index + 1), 1.0] for index, _text in enumerate(batch)],
            }

    services = _RecordingServices()
    _install_test_embedding_route(store, services)
    workspace = "bounded-index-workspace"
    if entrypoint == "index":
        result = store.index(root=str(root), document_languages={"large.py": "en"},  workspace=workspace)
    elif entrypoint == "index_paths_step":
        result = store.index_paths_step(root=str(root), document_languages={"large.py": "en"},  workspace=workspace, paths=["large.py"])
    else:
        result = store.index_step(root=str(root), document_languages={"large.py": "en"},  max_files=1, workspace=workspace)

    assert result["success"] is True
    assert [len(batch) for batch in services.calls] == [64, 1]
    assert [text for batch in services.calls for text in batch] == chunks
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT chunk_no,text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no",
            (workspace, "large.py"),
        ).fetchall()
    assert [(int(row[0]), str(row[1])) for row in rows] == list(enumerate(chunks))


def test_preemption_after_embed_batch_preserves_published_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    path = root / "module.py"
    path.write_text("before = 1\n", encoding="utf-8")

    store = _store(tmp_path)

    class _RecordingServices:
        def __init__(self):
            self.calls = []

        def embed(self, texts, **_kwargs):
            batch = list(texts)
            self.calls.append(batch)
            return {
                "success": True,
                "backend": "test",
                "model": "preemption-test-model",
                "embedding_space_id": "preemption-test-space",
                "embeddings": [[0.25, 0.75] for _ in batch],
            }

    services = _RecordingServices()
    _install_test_embedding_route(store, services)
    chunks = ["baseline chunk"]
    monkeypatch.setattr(store, "_chunks", lambda _text, path="": list(chunks))
    workspace = "preemption-workspace"

    initial = store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  workspace=workspace, paths=["module.py"])
    assert initial["success"] is True
    previous = _rag_snapshot(store, workspace)

    path.write_text("after = 2\n", encoding="utf-8")
    chunks[:] = [f"replacement chunk {index}" for index in range(65)]

    def should_yield():
        return len(services.calls) >= 2

    result = store.index_paths_step(root=str(root), document_languages={"module.py": "en"},  should_yield=should_yield, workspace=workspace, paths=["module.py"])

    assert result["success"] is True
    assert result["preempted"] is True
    assert [len(batch) for batch in services.calls] == [1, 64]
    assert _rag_snapshot(store, workspace) == previous


@pytest.mark.parametrize(
    ("action", "kwargs", "expected_error"),
    [
        (
            "ingest_document",
            {"content": "", "query": "fallback text", "root": "."},
            "content is required",
        ),
        (
            "ingest_diagram",
            {"image_path": "", "query": "fallback.svg", "root": "."},
            "image_path is required",
        ),
    ],
)
def test_mcp_rag_ingest_requires_explicit_input(
    action, kwargs, expected_error, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        mcp_server,
        "FEATURES",
        SimpleNamespace(
            rag=True, tasks=False, status=False, has_any_model=lambda: False
        ),
    )
    calls = []
    monkeypatch.setattr(
        mcp_server.CLIENT,
        "post",
        lambda *args, **kw: calls.append((args, kw)) or {"success": True},
    )

    kwargs["root"] = str(tmp_path)
    result = mcp_server.local_ai_rag(action=action, **kwargs)

    assert result["success"] is False
    assert expected_error in result["error"]
    assert [c for c in calls if c[0][0] != "/api/telemetry/tool-accounting"] == []


def test_mcp_rag_ingest_forwards_explicit_fields_only(monkeypatch, tmp_path):
    monkeypatch.setattr(
        mcp_server,
        "load_operational_mode",
        lambda _state_dir: OperationalModeSnapshot("active", 0, None),
    )
    monkeypatch.setattr(
        mcp_server,
        "FEATURES",
        SimpleNamespace(
            rag=True, tasks=False, status=False, has_any_model=lambda: False
        ),
    )
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "status": "accepted"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)

    mcp_server.local_ai_rag(
        action="ingest_document",
        root=str(tmp_path),
        workspace="specs",
        content="Explicit document content.",
        title="Explicit title",
        metadata={"source": "test"},
        query="unrelated query",
    )
    mcp_server.local_ai_rag(
        action="ingest_diagram",
        root=str(tmp_path),
        workspace="default",
        image_path="diagram.svg",
        caption="",
        metadata={"kind": "diagram"},
        extra_fields=["must not become caption"],
        query="unrelated path",
    )

    rag_calls = [
        (path, payload) for path, payload in calls
        if path in {"/api/rag/ingest_document", "/api/rag/ingest_diagram"}
    ]
    assert rag_calls == [
        (
            "/api/rag/ingest_document",
            {
                "workspace": "specs",
                "root": str(tmp_path),
                "content": "Explicit document content.",
                "title": "Explicit title",
                "metadata": {"source": "test"},
            },
        ),
        (
            "/api/rag/ingest_diagram",
            {
                "workspace": "default",
                "root": str(tmp_path),
                "image_path": "diagram.svg",
                "caption": "",
                "metadata": {"kind": "diagram"},
            },
        ),
    ]


def test_diagram_ingest_rejects_svg_over_configured_file_limit(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.config["rag"]["max_file_bytes"] = 8
    image = tmp_path / "oversized.svg"
    image.write_bytes(b"<svg>content too large</svg>")
    calls = []
    monkeypatch.setattr(store, "ingest_document", lambda **kwargs: calls.append(kwargs))

    result = store.ingest_diagram(root=str(tmp_path),  workspace="diagrams", image_path=str(image))

    assert result["success"] is False
    assert calls == []


def test_diagram_ingest_bounds_svg_read_when_file_grows_after_stat(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.config["rag"]["max_file_bytes"] = 8
    image = tmp_path / "growing.svg"
    image.write_bytes(b"<svg>content grew after stat</svg>")
    path_type = type(image)
    original_stat = path_type.stat

    def report_small_file(path, *args, **kwargs):
        result = original_stat(path, *args, **kwargs)
        if path == image:
            return SimpleNamespace(st_mode=result.st_mode, st_size=1)
        return result

    monkeypatch.setattr(path_type, "stat", report_small_file)
    calls = []
    monkeypatch.setattr(store, "ingest_document", lambda **kwargs: calls.append(kwargs))

    result = store.ingest_diagram(root=str(tmp_path),  workspace="diagrams", image_path=str(image))

    assert result["success"] is False
    assert calls == []


def test_diagram_ingest_uses_path_identity_for_same_stem_files(tmp_path):
    store = _store(tmp_path)
    first = tmp_path / "one" / "architecture.svg"
    second = tmp_path / "two" / "architecture.svg"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_text("<svg><text>first</text></svg>", encoding="utf-8")
    second.write_text("<svg><text>second</text></svg>", encoding="utf-8")

    assert store.ingest_diagram(root=str(tmp_path),  workspace="diagrams", image_path=str(first))["success"] is True
    assert store.ingest_diagram(root=str(tmp_path),  workspace="diagrams", image_path=str(second))["success"] is True
    assert store.ingest_diagram(root=str(tmp_path),  workspace="diagrams", image_path=str(first))["success"] is True

    with closing(store._connect()) as con:
        paths = con.execute(
            "SELECT path FROM files WHERE workspace=? ORDER BY path",
            ("diagrams",),
        ).fetchall()
    assert len(paths) == 2


def test_diagram_ingest_reports_document_publish_failure(tmp_path, monkeypatch):
    store = _store(tmp_path)
    image = tmp_path / "diagram.svg"
    image.write_text("<svg><text>diagram</text></svg>", encoding="utf-8")
    monkeypatch.setattr(
        store,
        "ingest_document",
        lambda **kwargs: {"success": False, "error": "publish failed"},
    )

    result = store.ingest_diagram(root=str(tmp_path),  workspace="diagrams", image_path=str(image))

    assert result["success"] is False
    assert result["diagram_indexed"] is False


def test_document_ingest_rejects_content_over_configured_file_limit(tmp_path):
    store = _store(tmp_path)
    store.config["rag"]["max_file_bytes"] = 12

    result = store.ingest_document(root=str(tmp_path),  title="oversized", workspace="specs", content="x" * 13)

    assert result["success"] is False
    with closing(store._connect()) as con:
        count = con.execute(
            "SELECT COUNT(*) FROM files WHERE workspace=?",
            ("specs",),
        ).fetchone()[0]
    assert count == 0


@pytest.mark.parametrize(
    "fields",
    [
        {"title": "t" * 80},
        {"metadata": {"description": "m" * 80}},
    ],
    ids=("title", "metadata"),
)
def test_document_ingest_rejects_indexed_fields_over_configured_file_limit(tmp_path, fields):
    store = _store(tmp_path)
    store.config["rag"]["max_file_bytes"] = 64

    result = store.ingest_document(root=str(tmp_path),  **fields, workspace="specs", content="ok")

    assert result["success"] is False
    assert result["error"] == "indexed document exceeds configured file size limit"
    with closing(store._connect()) as con:
        count = con.execute(
            "SELECT COUNT(*) FROM files WHERE workspace=?",
            ("specs",),
        ).fetchone()[0]
    assert count == 0
