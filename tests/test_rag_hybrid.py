from __future__ import annotations

import sqlite3
import errno
import os
import threading

import pytest
import json
import struct
from contextlib import closing
from pathlib import Path

from local_ai_hub.agent_memory import MemoryStore
from local_ai_hub import rag as rag_module
from local_ai_hub import rag_index
from local_ai_hub import rag_maintenance
from local_ai_hub import rag_storage
from local_ai_hub.rag import RAGStore, _fragment_hash


@pytest.fixture(autouse=True)
def _qualified_embedding_route_for_algorithm_tests(monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kwargs: {
            "operation": operation,
            "language": language,
            "model": "test-embedding-model",
            "backend": "test-backend",
            "device": "cpu",
            "model_digest": "a" * 64,
        },
    )


class _Services:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.languages: list[str | None] = []

    def embed(self, texts, **_kwargs):
        batch = list(texts)
        self.calls.append(batch)
        self.languages.append(_kwargs.get("language"))
        return {
            "success": True,
            "embedding_space_id": getattr(
                self, "space_id", "test-hybrid-embedding-space-v1"
            ),
            "model": "test-embedding-model",
            "backend": "test-backend",
            "device": "cpu",
            "model_digest": "a" * 64,
            "embeddings": [[float(len(text)), 1.0] for text in batch],
        }


class _Reranker:
    def rerank(self, query, texts, top_k=8, priority=3):
        results = [{"index": idx, "score": 1.0 / (idx + 1)} for idx in range(len(texts))]
        return {"success": True, "results": results[:top_k]}


def _store(tmp_path) -> RAGStore:
    return RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {},
            "cpu_retrieval": {},
            "workspace_cache": {},
            "rag": {"extensions": [".py"], "ignore_dirs": [], "chunk_chars": 4096, "chunk_overlap_chars": 0},
            "resilience": {"singleflight_wait_timeout_seconds": 2},
            "features": {"reranker": True},
        },
        _Services(),
        _Reranker(),
    )


def _insert_qualified_file(store, connection, workspace, path, content_hash, *, language="en"):
    route = store._embedding_retrieval_route("document", language=language)
    assert route is not None
    connection.execute(
        "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (workspace, path, 1, 1, content_hash, content_hash, language,
         store._document_route_id(route)),
    )


def _fake_embedding_identity():
    return {
        "model": "test-embedding-model",
        "backend": "test-backend",
        "device": "cpu",
        "model_digest": "a" * 64,
    }


def test_hybrid_rag_search_combines_fts_and_vector(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "auth.py").write_text("def authenticate_jwt_token(token):\n    # specific keyword\n    return token.valid()\n", encoding="utf-8")
    (root / "misc.py").write_text("def unrelated_helper_function():\n    return 42\n", encoding="utf-8")

    # Index files
    res = store.index_paths_step(
        str(root), workspace=store.workspace_id(str(root)), paths=["auth.py", "misc.py"],
        document_languages={"auth.py": "en", "misc.py": "en"},
    )
    assert res["success"] is True

    # Search with exact keyword
    search_res = store.search(
        "authenticate_jwt_token", top_k=5, workspace=store.workspace_id(str(root)),
        language="en",
    )
    assert search_res["success"] is True
    assert len(search_res["results"]) > 0
    top = search_res["results"][0]
    assert "auth.py" in top["path"]
    assert search_res.get("hybrid") is True


def test_explicit_query_language_reaches_embedding_request(tmp_path):
    store = _store(tmp_path)
    store._embedding_retrieval_route = lambda operation, *, language=None: (
        {"operation": operation, "language": language}
        if language == "cs" else None
    )
    root = tmp_path / "language-project"
    root.mkdir()
    (root / "auth.py").write_text("def authenticate():\n    return True\n", encoding="utf-8")
    assert store.index_paths_step(
        str(root), workspace=store.workspace_id(str(root)), paths=["auth.py"],
        document_languages={"auth.py": "en"},
    )["success"] is True
    store.services.calls.clear()
    store.services.languages.clear()

    result = store.search(
        "authenticate", workspace=store.workspace_id(str(root)),
        use_reranker=False, language="cs",
    )

    assert result["success"] is True
    assert store.services.languages == ["cs"]


def test_public_lexical_only_search_skips_embedding_backend(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "lexical-only-project"
    root.mkdir()
    (root / "auth.py").write_text(
        "def authenticate_jwt_token(token):\n    return token.valid()\n",
        encoding="utf-8",
    )
    assert store.index_step(str(root), max_files=10)["success"] is True
    store.services.calls.clear()

    result = store.search(
        "authenticate_jwt_token",
        workspace=store.workspace_id(str(root)),
        use_reranker=False,
        lexical_only=True,
    )

    assert store.services.calls == []
    assert result["success"] is True
    assert result["retrieval_mode"] == "lexical"
    assert result["degraded"] is False
    assert result["lexical_backend"] == "fts5"
    assert "auth.py" in result["results"][0]["path"]


def test_graphrag_search_excludes_relations_from_other_repositories(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "scoped-project"
    root.mkdir()
    (root / "auth.py").write_text(
        "def authenticate_user():\n    return True\n", encoding="utf-8"
    )
    assert store.index_paths_step(
        str(root), workspace=store.workspace_id(str(root)), paths=["auth.py"],
        document_languages={"auth.py": "en"},
    )["success"] is True

    from local_ai_hub.project_config import resolve_project_context

    state_dir = tmp_path / "state"
    repository_id = resolve_project_context(root, state_dir).coordination_id
    state_db = state_dir / "agent_state.sqlite"
    with closing(sqlite3.connect(state_db)) as connection, connection:
        connection.execute(
            """
            CREATE TABLE agent_entity_relations (
                relation_id TEXT PRIMARY KEY,
                source_entity TEXT NOT NULL,
                relation TEXT NOT NULL,
                target_entity TEXT NOT NULL,
                weight REAL NOT NULL,
                metadata TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO agent_entity_relations (
                relation_id, source_entity, relation, target_entity, weight,
                metadata, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    "foreign",
                    "authenticate_user",
                    "defines",
                    "foreign_secret",
                    1.0,
                    json.dumps({
                        "scope": "repository",
                        "provenance": {"repository_id": "another-repository"},
                    }),
                    1.0,
                    1.0,
                ),
                (
                    "local",
                    "authenticate_user",
                    "defines",
                    "local_contract",
                    1.0,
                    json.dumps({
                        "scope": "repository",
                        "provenance": {"repository_id": repository_id},
                    }),
                    1.0,
                    1.0,
                ),
                (
                    "global",
                    "authenticate_user",
                    "defines",
                    "global_concept",
                    1.0,
                    json.dumps({"scope": "global", "scope_id": ""}),
                    1.0,
                    1.0,
                ),
                (
                    "legacy",
                    "authenticate_user",
                    "defines",
                    "unscoped_legacy_relation",
                    1.0,
                    json.dumps({}),
                    1.0,
                    1.0,
                ),
                (
                    "retired-tenant",
                    "authenticate_user",
                    "defines",
                    "tenant_relation",
                    1.0,
                    json.dumps({"scope": "global", "tenant": "retired"}),
                    1.0,
                    1.0,
                ),
            ],
        )

    workspace = store.workspace_id(str(root))
    store.require_workspace_root(workspace=workspace, root=str(root))
    result = store.search(
        "authenticate_user",
        workspace=workspace,
        top_k=5,
        use_reranker=False,
        language="en",
    )
    assert result["success"] is True
    relations = result["results"][0].get("graph_relations", [])
    assert {relation["target"] for relation in relations} == {
        "local_contract",
        "global_concept",
    }


def test_memory_auto_links_persist_scope_provenance(tmp_path):
    from types import SimpleNamespace

    linked = []
    root = Path(os.path.normcase(str(tmp_path.resolve()))).as_posix()
    store = object.__new__(MemoryStore)
    store.record_relation = lambda **kwargs: linked.append(kwargs)
    record = SimpleNamespace(
        record_id="record-1",
        key="authenticate_user",
        value="local memory value",
        scope="repository",
        scope_id="repo-A",
        provenance={"repository_id": "repo-A", "root": root},
        confidence=1.0,
    )

    MemoryStore._auto_link_record(store, record)

    assert linked
    assert all(item["root"] == item["metadata"]["root"] == root for item in linked)
    assert all(item["metadata"]["scope"] == "repository" for item in linked)
    assert all(
        item["metadata"]["provenance"]["repository_id"] == "repo-A"
        for item in linked
    )


def test_workspace_chunk_presence_is_indexed_and_fast_to_check(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "chunk-presence"
    root.mkdir()
    workspace = store.workspace_id(str(root))

    assert store.has_workspace_chunks(workspace=workspace) is False
    (root / "module.py").write_text("def indexed_function(): return 1\n", encoding="utf-8")
    assert store.index_paths_step(
        str(root), workspace=workspace, paths=["module.py"],
        document_languages={"module.py": "en"},
    )["success"] is True
    assert store.has_workspace_chunks(workspace=workspace) is True


def test_index_embeds_changed_chunks_without_undefined_text_list(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "project-index"
    root.mkdir()
    source = root / "module.py"
    source.write_text("def indexed_value():\n    return 'fresh text'\n", encoding="utf-8")

    result = store.index(
        str(root), workspace="index-regression",
        document_languages={"module.py": "en"},
    )

    assert result["success"] is True
    assert result["embedded_chunks"] > 0
    assert len(store.services.calls) == 1
    assert store.services.calls[0]


def test_index_rechecks_content_when_size_and_mtime_are_unchanged(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "same-stat-edit"
    root.mkdir()
    source = root / "module.py"
    source.write_text("def indexed_value(): return 'alpha'\n", encoding="utf-8")
    first = store.index(str(root), workspace="same-stat-edit")
    assert first["success"] is True

    original_stat = source.stat()
    source.write_text("def indexed_value(): return 'bravo'\n", encoding="utf-8")
    os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert source.stat().st_size == original_stat.st_size
    assert source.stat().st_mtime_ns == original_stat.st_mtime_ns

    second = store.index(str(root), workspace="same-stat-edit")

    assert second["success"] is True
    assert second["changed_files"] == 1
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            ("same-stat-edit", "module.py"),
        ).fetchall()
    assert rows
    assert "bravo" in " ".join(row[0] for row in rows)
    assert "alpha" not in " ".join(row[0] for row in rows)


def test_restart_reindexes_same_stat_edit_without_stale_rag_text(tmp_path):
    root = tmp_path / "restart-same-stat-edit"
    root.mkdir()
    source = root / "module.py"
    source.write_text("def indexed_value(): return 'alpha'\n", encoding="utf-8")
    first_store = _store(tmp_path)
    first = first_store.index(str(root), workspace="restart-same-stat-edit")
    assert first["success"] is True

    original_stat = source.stat()
    source.write_text("def indexed_value(): return 'bravo'\n", encoding="utf-8")
    os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert source.stat().st_size == original_stat.st_size
    assert source.stat().st_mtime_ns == original_stat.st_mtime_ns

    # A new RAGStore instance models Hub restart while retaining the SQLite index.
    restarted_store = _store(tmp_path)
    result = restarted_store.index(str(root), workspace="restart-same-stat-edit")

    assert result["success"] is True
    assert result["changed_files"] == 1
    with closing(restarted_store._connect()) as con:
        rows = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            ("restart-same-stat-edit", "module.py"),
        ).fetchall()
    indexed_text = " ".join(row[0] for row in rows)
    assert "bravo" in indexed_text
    assert "alpha" not in indexed_text


def test_index_rechunks_files_when_chunker_version_changes(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "chunker-version"
    root.mkdir()
    (root / "module.py").write_text("def indexed_value(): return 'stable source'\n", encoding="utf-8")
    workspace = "chunker-version"
    monkeypatch.setattr(rag_index, "RAG_CHUNKER_VERSION", "v1")
    monkeypatch.setattr(rag_maintenance, "RAG_CHUNKER_VERSION", "v1")

    first = store.index(str(root), workspace=workspace)
    assert first["success"] is True

    monkeypatch.setattr(rag_index, "RAG_CHUNKER_VERSION", "v2")
    monkeypatch.setattr(rag_maintenance, "RAG_CHUNKER_VERSION", "v2")
    monkeypatch.setattr(store, "_chunks", lambda *_args, **_kwargs: ["version two chunk"])
    second = store.index(str(root), workspace=workspace)

    assert second["success"] is True
    assert second["changed_files"] == 1
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            (workspace, "module.py"),
        ).fetchall()
    assert [row[0] for row in rows] == ["version two chunk"]


def test_semantic_search_marks_old_chunker_index_as_incomplete(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "stale-chunker-index"
    root.mkdir()
    (root / "module.py").write_text("def indexed_value(): return 'stable source'\n", encoding="utf-8")
    workspace = "stale-chunker-index"
    monkeypatch.setattr(rag_module, "RAG_CHUNKER_VERSION", "v1", raising=False)
    assert store.index(str(root), workspace=workspace)["success"] is True

    monkeypatch.setattr(rag_module, "RAG_CHUNKER_VERSION", "v2", raising=False)
    result = store.search(
        "stable source", workspace=workspace, top_k=2,
        use_reranker=False, semantic_only=True,
    )

    assert result["success"] is True
    assert result["reindex_required"] is True
    assert result["degraded"] is True
    assert result["index_state"] == "stale"


def test_semantic_search_reports_incomplete_without_fallback_for_stale_chunker(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "stale-chunker-semantic-search"
    root.mkdir()
    (root / "module.py").write_text("def indexed_value(): return 'stable source'\n", encoding="utf-8")
    workspace = "stale-chunker-semantic-search"
    monkeypatch.setattr(rag_index, "RAG_CHUNKER_VERSION", "v1")
    assert store.index(str(root), workspace=workspace)["success"] is True

    monkeypatch.setattr(rag_index, "RAG_CHUNKER_VERSION", "v2")
    result = store.search(
        "stable source", workspace=workspace, top_k=2,
        use_reranker=False, semantic_only=True,
    )

    assert result["success"] is True
    assert result["results"]
    assert result.get("retrieval_mode") != "lexical_fallback"
    assert result.get("result_source") != "lexical_fallback"
    assert result.get("fallback_used") is not True
    assert result["fully_indexed"] is False
    assert result["reindex_required"] is True
    assert result["degraded"] is True
    assert result["index_state"] == "stale"


def test_semantic_backend_failure_preserves_chunker_stale_status(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "backend-failure-stale-chunker"
    root.mkdir()
    (root / "module.py").write_text("def indexed_value(): return 'stable source'\n", encoding="utf-8")
    workspace = "backend-failure-stale-chunker"
    monkeypatch.setattr(rag_module, "RAG_CHUNKER_VERSION", "v1", raising=False)
    assert store.index(str(root), workspace=workspace)["success"] is True

    monkeypatch.setattr(rag_module, "RAG_CHUNKER_VERSION", "v2", raising=False)
    monkeypatch.setattr(store.services, "embed", lambda *args, **kwargs: {
        "success": False, "error": "backend unavailable",
    })
    result = store.search(
        "stable source", workspace=workspace, top_k=2,
        use_reranker=False, semantic_only=True,
    )

    assert result["success"] is False
    assert result["reindex_required"] is True
    assert result["degraded"] is True
    assert result["index_state"] == "stale"


def test_incremental_index_reports_full_rebuild_after_chunker_change(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "incremental-stale-chunker"
    root.mkdir()
    (root / "module.py").write_text("def indexed_value(): return 'stable source'\n", encoding="utf-8")
    (root / "other.py").write_text("def other_value(): return 'other source'\n", encoding="utf-8")
    workspace = "incremental-stale-chunker"
    monkeypatch.setattr(rag_index, "RAG_CHUNKER_VERSION", "v1")
    monkeypatch.setattr(rag_maintenance, "RAG_CHUNKER_VERSION", "v1")
    assert store.index(str(root), workspace=workspace)["success"] is True

    monkeypatch.setattr(rag_index, "RAG_CHUNKER_VERSION", "v2")
    monkeypatch.setattr(rag_maintenance, "RAG_CHUNKER_VERSION", "v2")
    monkeypatch.setattr(rag_storage, "RAG_CHUNKER_VERSION", "v2")
    result = store.index_paths_step(str(root), workspace=workspace, paths=["module.py"])

    assert result["success"] is True
    assert result["reindex_required"] is True
    assert result["processed_paths"] == ["module.py"]
    assert store.paths_needing_reindex(str(root), workspace=workspace) == ["other.py"]
    completed = store.index_paths_step(str(root), workspace=workspace, paths=["other.py"])
    assert completed["success"] is True
    assert completed["reindex_required"] is False
    assert store.paths_needing_reindex(str(root), workspace=workspace) == []


def test_chunker_migration_finishes_when_last_stale_path_is_removed(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "removed-stale-path"
    root.mkdir()
    for name in ("first.py", "second.py"):
        (root / name).write_text("def example(): return 1\n", encoding="utf-8")
    workspace = "removed-stale-path"
    monkeypatch.setattr(rag_index, "RAG_CHUNKER_VERSION", "v1")
    monkeypatch.setattr(rag_maintenance, "RAG_CHUNKER_VERSION", "v1")
    assert store.index(str(root), workspace=workspace)["success"]
    monkeypatch.setattr(rag_index, "RAG_CHUNKER_VERSION", "v2")
    monkeypatch.setattr(rag_maintenance, "RAG_CHUNKER_VERSION", "v2")
    monkeypatch.setattr(rag_storage, "RAG_CHUNKER_VERSION", "v2")
    assert store.index_paths_step(str(root), workspace=workspace, paths=["first.py"])["reindex_required"]
    assert store.remove_paths(workspace=workspace, paths=["second.py"]) == 1
    with closing(store._connect()) as con:
        assert store._workspace_chunker_index_is_current(con, workspace)


def test_index_paths_step_sets_embedding_space_before_nonempty_records(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "project-path-step"
    root.mkdir()
    source = root / "module.py"
    source.write_text("def indexed_step_value():\n    return 'fresh text'\n", encoding="utf-8")

    result = store.index_paths_step(
        str(root), workspace="path-step-regression", paths=["module.py"],
        document_languages={"module.py": "en"},
    )

    assert result["success"] is True
    assert result["embedded_chunks"] > 0
    with closing(store._connect()) as con:
        row = con.execute(
            "SELECT embedding,embedding_space FROM chunks "
            "WHERE workspace=? AND path=?",
            ("path-step-regression", "module.py"),
        ).fetchone()
    assert row is not None
    assert row[0]
    assert row[1]


def test_search_marks_heuristic_rerank_as_degraded_not_model_reranked(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "auth.py").write_text("def authenticate_token(token):\n    return token\n", encoding="utf-8")
    assert store.index_paths_step(
        str(root), workspace=store.workspace_id(str(root)), paths=["auth.py"],
        document_languages={"auth.py": "en"},
    )["success"] is True

    class _FailedReranker:
        def rerank(self, *_args, **_kwargs):
            return {"success": False, "results": []}

    store.reranker = _FailedReranker()
    result = store.search(
        "authenticate token", use_reranker=True, workspace=store.workspace_id(str(root)),
        language="en",
    )

    assert result["reranked"] is False
    assert result["degraded"] is True
    assert result["fallback"] == "heuristic_rerank"
    assert result["fallback_used"] is True
    assert result["fully_indexed"] is True


@pytest.mark.parametrize("backend,configured_fallback,expected_fallback", [
    ("torch", False, False), ("openvino", True, True), ("torch", True, False),
])
def test_search_uses_configured_cpu_reranker(tmp_path, backend, configured_fallback, expected_fallback):
    store = _store(tmp_path)
    store.config["openvino"] = {"cpu_fallback": configured_fallback}
    root = tmp_path / "project"
    root.mkdir()
    (root / "installation.py").write_text(
        "def install_local_ai_hub():\n    return 'ready'\n", encoding="utf-8",
    )
    assert store.index_paths_step(
        str(root), workspace=store.workspace_id(str(root)), paths=["installation.py"],
        document_languages={"installation.py": "en"},
    )["success"] is True
    calls = []

    class _CpuReranker:
        device = "cpu"
        active_device = "cpu"

        def rerank(self, query, documents, **kwargs):
            calls.append((query, documents, kwargs))
            return {
                "success": True,
                "results": [{"index": index, "score": 1.0 - index}
                            for index in range(len(documents))],
            }

    store.reranker = _CpuReranker()
    store.reranker.backend = backend
    result = store.search(
        "install Local AI Hub", use_reranker=True,
        workspace=store.workspace_id(str(root)),
        language="en",
    )

    assert calls
    assert calls[0][2]["allow_cpu_fallback"] is expected_fallback
    assert result["reranked"] is True
    assert result["degraded"] is False
    assert result.get("fallback") != "heuristic_rerank"


def test_search_propagates_embedding_backend_fallback_status(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "auth.py").write_text("def authenticate_token(token):\n    return token\n", encoding="utf-8")
    assert store.index_paths_step(
        str(root), workspace=store.workspace_id(str(root)), paths=["auth.py"],
        document_languages={"auth.py": "en"},
    )["success"] is True

    original_embed = store.services.embed

    def _fallback_embed(texts, **kwargs):
        result = original_embed(texts, **kwargs)
        result.update({"degraded": True, "fallback": "sentence-transformers"})
        return result

    store.services.embed = _fallback_embed
    result = store.search(
        "authenticate_token", use_reranker=False, workspace=store.workspace_id(str(root)),
        language="en",
    )

    assert result["degraded"] is True
    assert result["fallback"] == "sentence-transformers"


def test_search_excludes_vectors_from_other_embedding_spaces(tmp_path):
    store = _store(tmp_path)
    store.services.embed = lambda *_args, **_kwargs: {
        "success": True,
        "embedding_space_id": "space-a",
        **_fake_embedding_identity(),
        "embeddings": [[1.0, 0.0]],
    }
    workspace = "mixed-spaces"
    with closing(store._connect()) as con:
        _insert_qualified_file(store, con, workspace, "a.py", "hash-a")
        _insert_qualified_file(store, con, workspace, "b.py", "hash-b")
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            [
                (workspace, "a.py", 0, "hash-a", "space a", "[1.0,0.0]", "space-a"),
                (workspace, "b.py", 0, "hash-b", "space b", "[0.0,1.0]", "space-b"),
            ],
        )
        con.commit()

    result = store._search_uncached(
        "query", workspace, top_k=2, use_reranker=False, embedding_language="en"
    )

    assert [row["path"] for row in result["results"]] == ["a.py"]


def test_search_reports_degraded_when_index_has_no_matching_embedding_space(tmp_path):
    store = _store(tmp_path)
    store.services.embed = lambda texts, *_args, **_kwargs: {
        "success": True,
        "embedding_space_id": "space-current",
        **_fake_embedding_identity(),
        "embeddings": [[1.0, 0.0] for _ in texts],
    }
    workspace = "stale-space"
    with closing(store._connect()) as con:
        _insert_qualified_file(store, con, workspace, "old.py", "old-hash")
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            (workspace, "old.py", 0, "old-hash", "unrelated words", "[1.0,0.0]", "space-old"),
        )
        store._store_workspace_embedding_space(con, workspace, "space-old")
        con.commit()

    result = store.search(
        "zebra query", workspace=workspace, top_k=2, use_reranker=False, language="en"
    )

    assert result["success"] is True
    assert result["results"] == []
    assert result["degraded"] is True
    assert result["fallback"] == "embedding_space_mismatch"
    assert result["reindex_requested"] is True
    assert result["reindex_scheduled"] is False
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "space-old"
        assert store._stored_workspace_reindex_target(con, workspace) == "space-current"


def test_semantic_only_search_skips_embedder_for_known_stale_index(tmp_path):
    store = _store(tmp_path)
    store.services.space_id = "space-current"
    workspace = "known-stale-space"
    with closing(store._connect()) as con:
        store._store_workspace_embedding_space(con, workspace, "space-old")
        con.commit()

    result = store._search_uncached(
        "query", workspace, top_k=2, use_reranker=False, semantic_only=True,
        embedding_language="en",
    )

    assert result["success"] is True
    assert result["results"] == []
    assert result["fallback"] == "embedding_space_mismatch"
    assert result["reindex_required"] is True
    assert store.services.calls == []


@pytest.mark.parametrize("explicit_space", [False, True])
def test_semantic_search_recovers_stale_metadata_when_vectors_match(tmp_path, explicit_space):
    store = _store(tmp_path)
    if explicit_space:
        store.services.space_id = "space-current"
    store.services.embed = lambda *_args, **_kwargs: {
        "success": True, "embedding_space_id": "space-current",
        **_fake_embedding_identity(), "embeddings": [[1.0, 0.0]],
    }
    workspace = "stale-header"
    with closing(store._connect()) as con, con:
        store._store_workspace_embedding_space(con, workspace, "space-stale")
        _insert_qualified_file(store, con, workspace, "matching.py", "current")
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
            (workspace, "matching.py", 0, "current", "actual indexed text", "[1.0,0.0]", "space-current"),
        )

    result = store._search_uncached(
        "query", workspace, use_reranker=False, semantic_only=True,
        embedding_language="en",
    )

    assert [row["path"] for row in result["results"]] == ["matching.py"]
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "space-current"


def test_semantic_search_skips_embedder_for_empty_workspace(tmp_path):
    store = _store(tmp_path)
    workspace = "empty-workspace"

    result = store.search("query", workspace=workspace, use_reranker=False, semantic_only=True)

    assert result["success"] is True
    assert result["results"] == []
    assert result["fallback"] == "empty_index"
    assert result["index_state"] == "empty"
    assert store.services.calls == []


def test_semantic_only_uses_runtime_identity_when_configured_digest_is_stale(tmp_path):
    store = _store(tmp_path)
    store.config["models"]["embedding_digest"] = "configured-digest"
    store.services._active_cache_identity = "prior-runtime-identity"
    store.services.embed = lambda texts, **_kwargs: {
        "success": True, "embedding_space_id": "runtime-space",
        **_fake_embedding_identity(),
        "embeddings": [[1.0, 0.0] for _ in texts],
    }
    workspace = "runtime-space-match"
    with closing(store._connect()) as con:
        _insert_qualified_file(store, con, workspace, "target.py", "target")
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            (workspace, "target.py", 0, "target", "the target result", "[1.0,0.0]", "runtime-space"),
        )
        store._store_workspace_embedding_space(con, workspace, "runtime-space")
        con.commit()

    result = store._search_uncached("target query", workspace, top_k=2,
                                    use_reranker=False, semantic_only=True,
                                    embedding_language="en")

    assert result["success"] is True
    assert result["results"][0]["path"] == "target.py"
    assert result.get("degraded") is not True


def test_search_reports_pending_rebuild_for_partial_embedding_space(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.services.embed = lambda *_args, **_kwargs: {
        "success": True,
        "embedding_space_id": "space-current",
        **_fake_embedding_identity(),
        "embeddings": [[1.0, 0.0]],
    }
    workspace = "partial-spaces"
    with closing(store._connect()) as con:
        store._store_workspace_embedding_space(con, workspace, "space-old")
        _insert_qualified_file(store, con, workspace, "current.py", "current")
        _insert_qualified_file(store, con, workspace, "old.py", "old")
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            [
                (workspace, "current.py", 0, "current", "current result", "[1.0,0.0]", "space-current"),
                (workspace, "old.py", 0, "old", "old result", "[0.0,1.0]", "space-old"),
            ],
        )
        con.commit()

    result = store.search(
        "query", workspace=workspace, top_k=2, use_reranker=False, language="en"
    )

    assert [row["path"] for row in result["results"]] == ["current.py"]
    assert result["degraded"] is True
    assert result["reindex_required"] is True
    assert "embedding_space_rebuild_pending" in result["fallbacks"]
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "space-old"
        assert store._stored_workspace_reindex_target(con, workspace) == "space-current"
    assert result["reindex_requested"] is True
    assert result["reindex_scheduled"] is False

    original_connect = store._connect
    statements = []

    def traced_connect():
        con = original_connect()
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(store, "_connect", traced_connect)
    repeated = store.search(
        "query", workspace=workspace, top_k=2, use_reranker=False, language="en"
    )
    assert repeated["reindex_requested"] is True
    assert repeated["reindex_scheduled"] is False
    assert "BEGIN IMMEDIATE" not in statements


def test_search_cache_key_tracks_runtime_embedding_space(tmp_path):
    store = _store(tmp_path)
    active_space = {"value": "space-a"}
    calls = []
    store.services.space_id = active_space["value"]

    def embed(texts, **_kwargs):
        calls.append(list(texts))
        return {
            "success": True,
            "embedding_space_id": active_space["value"],
            **_fake_embedding_identity(),
            "embeddings": [[1.0, 0.0] for _ in texts],
        }

    store.services.embed = embed
    workspace = "cache-spaces"
    with closing(store._connect()) as con:
        _insert_qualified_file(store, con, workspace, "a.py", "hash-a")
        _insert_qualified_file(store, con, workspace, "b.py", "hash-b")
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            [
                (workspace, "a.py", 0, "hash-a", "space a", "[1.0,0.0]", "space-a"),
                (workspace, "b.py", 0, "hash-b", "space b", "[1.0,0.0]", "space-b"),
            ],
        )
        con.commit()
    store._request_workspace_reindex(workspace, "space-a")

    first = store.search("same query", use_reranker=False, workspace=workspace, language="en")
    repeated = store.search("same query", use_reranker=False, workspace=workspace, language="en")
    active_space["value"] = "space-b"
    store.services.space_id = active_space["value"]
    second = store.search("same query", use_reranker=False, workspace=workspace, language="en")

    assert [row["path"] for row in first["results"]] == ["a.py"]
    assert repeated["search_cache"]["hit"] is True
    assert [row["path"] for row in second["results"]] == ["b.py"]
    assert second["search_cache"]["hit"] is False
    assert len(calls) == 2


def test_metadata_repair_rechecks_vectors_when_index_changes_after_read(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.services.space_id = "space-current"
    workspace = "metadata-repair-race"
    insert_chunk = (
        "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)"
    )
    with closing(store._connect()) as con, con:
        store._store_workspace_embedding_space(con, workspace, "space-old")
        _insert_qualified_file(store, con, workspace, "first.py", "a")
        con.execute(insert_chunk, (workspace, "first.py", 0, "a", "first result", "[1.0,0.0]", "space-current"))

    read_metadata = store._stored_workspace_embedding_space
    changed = False

    def publish_during_read(connection, workspace_key):
        nonlocal changed
        value = read_metadata(connection, workspace_key)
        if not changed and connection.in_transaction:
            with closing(store._connect()) as writer, writer:
                _insert_qualified_file(store, writer, workspace, "new.py", "b")
                writer.execute(insert_chunk, (workspace, "new.py", 0, "b", "new result", "[1.0,0.0]", "space-new"))
                store._store_workspace_embedding_space(writer, workspace, "space-new")
            changed = True
        return value

    monkeypatch.setattr(store, "_stored_workspace_embedding_space", publish_during_read)
    result = store._search_uncached(
        "query", workspace, use_reranker=False, embedding_language="en"
    )

    assert changed
    assert [row["path"] for row in result["results"]] == ["first.py"]
    with closing(store._connect()) as con:
        assert read_metadata(con, workspace) == "space-new"


def test_warm_search_skips_embedding_space_write_lock(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.services.space_id = "space-a"
    workspace = "warm-space-metadata"
    original_connect = store._connect
    with closing(original_connect()) as con:
        store._store_workspace_embedding_space(con, workspace, "space-a")
        con.commit()
    begin_immediate_calls = []

    class _TrackingConnection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            if sql == "BEGIN IMMEDIATE":
                begin_immediate_calls.append(sql)
            return self._connection.execute(sql, *args)

        def close(self):
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    monkeypatch.setattr(store, "_connect", lambda: _TrackingConnection(original_connect()))

    for query in ("first query", "second query"):
        result = store._search_uncached(
            query, workspace, use_reranker=False, embedding_language="en"
        )
        assert result["success"] is True
    assert begin_immediate_calls == []

    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "space-a"


def test_warm_search_reads_embedding_space_from_vector_snapshot(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.services.space_id = "space-a"
    workspace = "snapshot-space-metadata"
    with closing(store._connect()) as con:
        store._store_workspace_embedding_space(con, workspace, "space-a")
        _insert_qualified_file(store, con, workspace, "known.py", "known")
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            (workspace, "known.py", 0, "known", "known result", "[1.0, 0.0]", "space-a"),
        )
        con.commit()

    transaction_states = []
    read_metadata = store._stored_workspace_embedding_space

    def observe_snapshot(connection, observed_workspace):
        transaction_states.append(connection.in_transaction)
        return read_metadata(connection, observed_workspace)

    monkeypatch.setattr(store, "_stored_workspace_embedding_space", observe_snapshot)
    result = store._search_uncached(
        "query", workspace, use_reranker=False, embedding_language="en"
    )

    assert result["success"] is True
    assert [row["path"] for row in result["results"]] == ["known.py"]
    assert transaction_states == [True]


@pytest.mark.parametrize("semantic_only", [False, True])
def test_public_search_fallback_never_writes_a_cache_entry(tmp_path, monkeypatch, semantic_only):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "needle.py").write_text("needle = True\n", encoding="utf-8")
    store = _store(tmp_path)
    store.services.space_id = "transient-fallback-space"
    workspace = "fallback-test"
    assert store.index(str(root), workspace=workspace)["success"]
    query_calls = []

    def unavailable_embed(texts, **kwargs):
        assert kwargs.get("query") is True
        query_calls.append(texts)
        return {"success": False, "error": "embedder unavailable"}

    monkeypatch.setattr(store.services, "embed", unavailable_embed)
    cache = store.search_flight.cache
    writes = []
    for action in ("set", "delete"):
        original = getattr(cache, action)

        def record(*args, _action=action, _original=original, **kwargs):
            writes.append(_action)
            return _original(*args, **kwargs)

        monkeypatch.setattr(cache, action, record)

    for _ in range(2):
        response = store.search("needle", workspace=workspace, use_reranker=False, semantic_only=semantic_only)
        assert response["success"] is (not semantic_only) and response["degraded"] is True
        assert response["search_cache"]["hit"] is False
        if semantic_only:
            assert response["fallback"] == "embedding_backend" and response["results"] == []
        else:
            assert response["retrieval_mode"] == "lexical_fallback"
            assert [row["path"] for row in response["results"]] == ["needle.py"]
    assert len(query_calls) == 2
    assert writes == []


def test_public_search_evicts_a_legacy_cached_fallback(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.services.space_id = "legacy-fallback-space"
    monkeypatch.setattr(store, "_search_uncached", lambda *_args, **_kwargs: {
        "success": True, "results": [],
    })
    cache = store.search_flight.cache
    original_get = cache.get
    keys = []

    def capture_get(key):
        keys.append(key)
        return original_get(key)

    monkeypatch.setattr(cache, "get", capture_get)
    store.search("needle", workspace="legacy", use_reranker=False)
    key = keys[0]
    cache.set(key, {"success": True, "results": [], "retrieval_mode": "lexical_fallback"})

    result = store.search("needle", workspace="legacy", use_reranker=False)

    assert result["search_cache"]["hit"] is True
    assert original_get(key) is None


def test_published_revision_skips_manifest_on_new_reader(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    path = root / "needle.py"
    path.write_text("needle = 1\n", encoding="utf-8")
    writer = _store(tmp_path)
    writer.services.space_id = "publication-space"
    workspace = "published"
    assert writer.index(str(root), workspace=workspace)["success"]

    reader = RAGStore(writer.config)
    connect = reader._connect
    statements = []

    def traced_connect():
        con = connect()
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(reader, "_connect", traced_connect)
    first = reader.revision(workspace=workspace)
    assert first == writer.revision(workspace=workspace)
    path.write_text("needle = 200\n", encoding="utf-8")
    assert writer.index_paths_step(str(root), workspace=workspace, paths=["needle.py"])["success"]
    second = reader.revision(workspace=workspace)

    assert second != first
    assert second == writer.revision(workspace=workspace)
    assert not any("SELECT path,content_hash,mtime_ns,size FROM files" in sql for sql in statements)


def test_independent_publications_at_the_same_generation_have_distinct_revisions(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "needle.py").write_text("needle = 1\n", encoding="utf-8")
    workspace = "published"
    first, second = _store(tmp_path / "first"), _store(tmp_path / "second")
    generations = []
    for store in (first, second):
        assert store.index(str(root), workspace=workspace)["success"]
        with closing(store._connect()) as con:
            generations.append(store._workspace_index_generation(con, workspace))

    assert generations[0] == generations[1] > 0
    assert first.revision(workspace=workspace) != second.revision(workspace=workspace)


def test_unpaired_generation_uses_legacy_manifest_revision(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "needle.py").write_text("needle = 1\n", encoding="utf-8")
    store = _store(tmp_path)
    workspace = "older-writer"
    assert store.index(str(root), workspace=workspace)["success"]
    first = store.revision(workspace=workspace)
    with closing(store._connect()) as con:
        generation = store._workspace_index_generation(con, workspace)
        con.execute(
            "UPDATE rag_meta SET value=? WHERE key=?",
            (str(generation + 1), store._workspace_index_generation_key(workspace)),
        )
        con.execute("UPDATE files SET mtime_ns=mtime_ns+1 WHERE workspace=?", (workspace,))
        con.commit()

    statements = []
    connect = store._connect

    def traced_connect():
        con = connect()
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(store, "_connect", traced_connect)
    assert store.revision(workspace=workspace) != first
    assert any("SELECT path,content_hash,mtime_ns,size FROM files" in sql for sql in statements)


@pytest.mark.parametrize("second", ["stable", "republish", "cancel", "uncertain", "first_rejected"])
def test_search_retry_reports_the_revision_after_concurrent_publication(tmp_path, monkeypatch, second):
    root = tmp_path / "repo"
    root.mkdir()
    path = root / "needle.py"
    path.write_text("needle = 1\n", encoding="utf-8")
    store = _store(tmp_path)
    workspace = "concurrent-publication"
    cancel = threading.Event()
    assert store.index(str(root), workspace=workspace)["success"]
    first = store.revision(workspace=workspace)
    writer = RAGStore(store.config, services=store.services)
    calls = 0

    def search(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1 or second == "republish":
            path.write_text(f"needle = {200 ** calls}\n", encoding="utf-8")
            assert writer.index_paths_step(str(root), workspace=workspace, paths=["needle.py"])["success"]
            if second == "first_rejected":
                return {"success": False, "terminal": True, "retryable": False,
                        "results": [{"path": "stale.py"}], "fully_indexed": True,
                        "status_code": 403, "error": "access denied"}
        elif second == "cancel":
            cancel.set()
        elif second == "uncertain":
            return {"success": False, "outcome_unknown": True, "results": [{"path": "partial.py"}],
                    "fully_indexed": True, "error": "lost reply"}
        return {"success": True, "results": [{"path": f"call-{calls}.py"}]}

    monkeypatch.setattr(store, "_search_uncached", search)
    response = store.search("needle", workspace=workspace, use_reranker=False, cancel_event=cancel)

    if second == "first_rejected":
        assert calls == 1
        assert response["success"] is False and response["status_code"] == 403
        assert response["results"] == [] and response.get("fully_indexed") is not True
        assert response["error"] == "access denied" and response["retryable"] is False
        return
    assert calls == 2
    if second != "stable":
        assert response["success"] is False and response["results"] == []
        assert response.get("fully_indexed") is not True
        if second == "republish":
            assert response["error_code"] == "index_changed_during_search"
            assert response["retryable"] is True and response["status_code"] == 409
            assert response["index_revision"] == writer.revision(workspace=workspace)
        elif second == "cancel":
            assert response["cancelled"] is True
        else:
            assert response["outcome_unknown"] is True and response["error"] == "lost reply"
        return
    assert response["results"] == [{"path": "call-2.py"}]
    assert response["index_revision"] == response["search_cache"]["revision"] != first
    assert response["index_revision"] == writer.revision(workspace=workspace)


def test_public_search_cache_isolated_by_workspace(tmp_path):
    store = _store(tmp_path)
    store.services.space_id = "shared-runtime-space"
    store.services.embed = lambda *_args, **_kwargs: {
        "success": True,
        "embedding_space_id": "shared-runtime-space",
        **_fake_embedding_identity(),
        "embeddings": [[1.0, 0.0]],
    }
    with closing(store._connect()) as con:
        _insert_qualified_file(store, con, "workspace-a", "same.py", "same-metadata")
        _insert_qualified_file(store, con, "workspace-b", "same.py", "same-metadata")
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            [
                ("workspace-a", "same.py", 0, "same-metadata", "workspace a", "[1.0,0.0]", "shared-runtime-space"),
                ("workspace-b", "same.py", 0, "same-metadata", "workspace b", "[1.0,0.0]", "shared-runtime-space"),
            ],
        )
        con.commit()

    first = store.search("same query", use_reranker=False, workspace="workspace-a", language="en")
    second = store.search("same query", use_reranker=False, workspace="workspace-b", language="en")

    assert [row["text"] for row in first["results"]] == ["workspace a"]
    assert [row["text"] for row in second["results"]] == ["workspace b"]
    assert second["search_cache"]["hit"] is False


def test_public_search_cache_tracks_runtime_embedding_dimension(tmp_path):
    store = _store(tmp_path)
    store.services.space_id = "same-runtime-space"

    class _RuntimeDimension:
        _active_embedding_dimension = 2

    runtime = _RuntimeDimension()
    store.services.embeddings = runtime
    calls = []

    def uncached(query, workspace,  top_k=8, use_reranker=True, priority=3, scope_path=None, **_kwargs):
        calls.append(runtime._active_embedding_dimension)
        return {"success": True, "results": [{"path": f"dimension-{runtime._active_embedding_dimension}"}]}

    store._search_uncached = uncached
    first = store.search("same query", use_reranker=False, workspace="same-workspace")
    runtime._active_embedding_dimension = 3
    second = store.search("same query", use_reranker=False, workspace="same-workspace")

    assert first["results"][0]["path"] == "dimension-2"
    assert second["results"][0]["path"] == "dimension-3"
    assert second["search_cache"]["hit"] is False
    assert calls == [2, 3]


def test_public_search_rekeys_when_runtime_embedding_identity_changes_during_query(tmp_path):
    store = _store(tmp_path)
    store.services.space_id = "space-before"

    class _RuntimeDimension:
        _active_embedding_dimension = 2

    runtime = _RuntimeDimension()
    store.services.embeddings = runtime
    query_calls = []

    def embed(texts, **kwargs):
        if kwargs.get("query", False):
            query_calls.append(list(texts))
            if len(query_calls) == 1:
                store.services.space_id = "space-after"
                runtime._active_embedding_dimension = 3
            dimension = runtime._active_embedding_dimension
            return {
                "success": True,
                "embedding_space_id": store.services.space_id,
                **_fake_embedding_identity(),
                "embeddings": [[1.0] * dimension for _ in texts],
            }
        return {
            "success": True, "embedding_space_id": store.services.space_id,
            **_fake_embedding_identity(), "embeddings": [],
        }

    store.services.embed = embed

    first = store.search("same query", use_reranker=False, workspace="same-workspace", language="en")
    second = store.search("same query", use_reranker=False, workspace="same-workspace", language="en")

    assert first["success"] is True
    assert second["search_cache"]["hit"] is True
    assert len(query_calls) == 1


def test_hybrid_fts_excludes_foreign_and_empty_embedding_spaces(tmp_path):
    store = _store(tmp_path)
    store.services.space_id = "space-current"
    store.services.embed = lambda texts, *_args, **_kwargs: {
        "success": True,
        "embedding_space_id": "space-current",
        **_fake_embedding_identity(),
        "embeddings": [[1.0, 0.0] for _ in texts],
    }
    root = tmp_path / "project"
    root.mkdir()
    (root / "current.py").write_text("# sharedprobe current\ndef current():\n    return 1\n", encoding="utf-8")
    (root / "foreign.py").write_text("# sharedprobe foreign\ndef foreign():\n    return 2\n", encoding="utf-8")
    (root / "legacy.py").write_text("# sharedprobe legacy\ndef legacy():\n    return 3\n", encoding="utf-8")
    workspace = "hybrid-spaces"
    indexed = store.index(
        str(root), workspace=workspace,
        document_languages={"current.py": "en", "foreign.py": "en", "legacy.py": "en"},
    )
    assert indexed["success"] is True, indexed
    with closing(store._connect()) as con:
        con.execute(
            "UPDATE chunks SET embedding_space='space-old' WHERE workspace=? AND path='foreign.py'",
            (workspace,),
        )
        con.execute(
            "UPDATE chunks SET embedding_space='' WHERE workspace=? AND path='legacy.py'",
            (workspace,),
        )
        con.executemany(
            "INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
            [
                (workspace, "current.py", 0, "sharedprobe current"),
                (workspace, "foreign.py", 0, "sharedprobe foreign"),
                (workspace, "legacy.py", 0, "sharedprobe legacy"),
            ],
        )
        con.commit()

    result = store._search_uncached(
        "sharedprobe", workspace, use_reranker=False, embedding_language="en"
    )

    assert [row["path"] for row in result["results"]] == ["current.py"]

    embed_calls = []

    def fail_embed(*_args, **_kwargs):
        embed_calls.append(True)
        return {"success": False, "error": "offline"}

    store.services.embed = fail_embed
    lexical = store._search_uncached(
        "sharedprobe", workspace, use_reranker=False, embedding_language="en"
    )

    assert embed_calls
    assert {row["path"] for row in lexical["results"]} == {"current.py", "foreign.py", "legacy.py"}
    assert lexical["retrieval_mode"] == "lexical_fallback"
    assert lexical["lexical_backend"] == "fts5"


def test_uncertain_fts_paths_do_not_consume_candidate_limit(tmp_path, monkeypatch):
    store = _store(tmp_path)
    workspace = "uncertainty-limit"
    with closing(store._connect()) as con:
        for chunk_no in range(20):
            text = "needle " * 12
            con.execute(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                "VALUES(?,?,?,?,?,?,?)",
                (workspace, "uncertain.py", chunk_no, f"u{chunk_no}", text, "[1.0,0.0]", "space"),
            )
            con.execute(
                "INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
                (workspace, "uncertain.py", chunk_no, text),
            )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            (workspace, "healthy.py", 0, "healthy", "needle healthy", "[1.0,0.0]", "space"),
        )
        con.execute(
            "INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
            (workspace, "healthy.py", 0, "needle healthy"),
        )
        store._update_workspace_read_uncertainty(
            con, workspace, uncertain_paths={"uncertain.py"}
        )
        con.commit()
    store.services.embed = lambda *_args, **_kwargs: {"success": False, "error": "offline"}
    monkeypatch.setattr(store, "_search_token_overlap", lambda *_args, **_kwargs: [])

    result = store._search_uncached("needle", workspace,  top_k=1, use_reranker=False)

    assert [row["path"] for row in result["results"]] == ["healthy.py"]


def test_unresolved_embedding_uses_explicit_lexical_fallback(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.services.embed = lambda *_args, **_kwargs: {"success": False, "error": "offline"}
    monkeypatch.setattr(store, "_search_fts_candidates", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        store,
        "_search_token_overlap",
        lambda *_args, **_kwargs: [{"path": "lexical.py", "chunk_no": 0, "text": "needle text", "content_hash": "h", "fts_score": 1.0}],
    )

    result = store._search_uncached("needle", "lexical-workspace", use_reranker=False)

    assert [row["path"] for row in result["results"]] == ["lexical.py"]
    assert result["degraded"] is True
    assert result["retrieval_mode"] == "lexical_fallback"
    assert result["lexical_backend"] == "token_overlap"


def test_project_policy_identity_retries_transient_publish_lock(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "policy-lock-project"
    root.mkdir()
    (root / ".local-ai.toml").write_text(
        'exclude_paths = ["vendor/**"]\n', encoding="utf-8"
    )
    context = store.project_context(root)
    assert context is not None
    assert context.config_digest
    workspace = "policy-lock-workspace"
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

    original_connect = store._connect
    monkeypatch.setattr(store, "_connect", lambda: _FlakyConnection(original_connect()))

    removed = store._sync_workspace_project_policy_identity(
        root, workspace, context
    )

    assert removed == 0
    assert state["begins"] == 2
    key = store._workspace_project_config_key(
        workspace, store._project_root_identity(root)
    )
    with closing(original_connect()) as con:
        row = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()
    assert row is not None
    assert row[0] == context.config_digest


def test_project_policy_identity_does_not_commit_stale_concurrent_snapshot(
    tmp_path, monkeypatch
):
    store = _store(tmp_path)
    root = tmp_path / "policy-race-project"
    vendor = root / "vendor"
    vendor.mkdir(parents=True)
    source = vendor / "old.py"
    source.write_text("old indexed source\n", encoding="utf-8")
    config_path = root / ".local-ai.toml"
    config_path.write_text('exclude_paths = ["initial/**"]\n', encoding="utf-8")
    workspace = "policy-race-workspace"

    initial = store.project_context(root)
    assert initial is not None
    store._sync_workspace_project_policy_identity(root, workspace, initial)
    stat = source.stat()
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files (workspace, path, mtime_ns, size, content_hash) VALUES(?,?,?,?,?)",
            (workspace, "vendor/old.py", stat.st_mtime_ns, stat.st_size, "old-hash"),
        )
        con.execute(
            "INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",
            (workspace, "vendor/old.py", 0, "old-hash", "old indexed source", "[]", "space"),
        )
        con.commit()

    config_path.write_text('exclude_paths = ["other/**"]\n', encoding="utf-8")
    stale_context = store.project_context(root)
    assert stale_context is not None
    config_path.write_text('exclude_paths = ["vendor/**"]\n', encoding="utf-8")
    current_context = store.project_context(root)
    assert current_context is not None

    entered_scan = threading.Event()
    release_scan = threading.Event()
    original_path_decision = store._project_path_decision

    def pause_stale_scan(scan_root, path, context, *, phase, size_bytes):
        if context.config_digest == stale_context.config_digest:
            entered_scan.set()
            assert release_scan.wait(3)
        return original_path_decision(
            scan_root, path, context, phase=phase, size_bytes=size_bytes
        )

    monkeypatch.setattr(store, "_project_path_decision", pause_stale_scan)
    outcome = {}

    def run_stale_sync():
        try:
            outcome["value"] = store._sync_workspace_project_policy_identity(
                root, workspace, stale_context
            )
        except Exception as exc:  # captured for assertion in the test thread
            outcome["error"] = exc

    worker = threading.Thread(target=run_stale_sync, daemon=True)
    worker.start()
    assert entered_scan.wait(3)
    removed = store._sync_workspace_project_policy_identity(
        root, workspace, current_context
    )
    release_scan.set()
    worker.join(3)

    assert not worker.is_alive()
    assert removed == 1
    assert isinstance(outcome.get("error"), rag_module.ProjectPolicySyncError)
    assert outcome["error"].retryable is True
    key = store._workspace_project_config_key(
        workspace, store._project_root_identity(root)
    )
    with closing(store._connect()) as con:
        digest = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()[0]
        remaining = con.execute(
            "SELECT COUNT(*) FROM chunks WHERE workspace=?",
            (workspace,),
        ).fetchone()[0]
    assert digest == current_context.config_digest
    assert remaining == 0


@pytest.mark.parametrize("error_code", [errno.EACCES, errno.EIO])
def test_project_policy_identity_does_not_prune_on_transient_stat_error(
    tmp_path, monkeypatch, error_code
):
    store = _store(tmp_path)
    root = tmp_path / f"policy-stat-{error_code}"
    root.mkdir()
    source = root / "denied.py"
    source.write_text("retained source\n", encoding="utf-8")
    config_path = root / ".local-ai.toml"
    config_path.write_text('exclude_paths = ["initial/**"]\n', encoding="utf-8")
    workspace = f"policy-stat-workspace-{error_code}"
    old_context = store.project_context(root)
    assert old_context is not None
    store._sync_workspace_project_policy_identity(root, workspace, old_context)
    stat = source.stat()
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files (workspace, path, mtime_ns, size, content_hash) VALUES(?,?,?,?,?)",
            (workspace, "denied.py", stat.st_mtime_ns, stat.st_size, "file-hash"),
        )
        con.execute(
            "INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",
            (workspace, "denied.py", 0, "file-hash", "retained source", "[]", "space"),
        )
        con.commit()
    config_path.write_text('exclude_paths = ["other/**"]\n', encoding="utf-8")
    new_context = store.project_context(root)
    assert new_context is not None

    original_stat = Path.stat

    def fail_indexed_path(path, *args, **kwargs):
        if path == source:
            raise OSError(error_code, "transient indexed-path stat failure")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fail_indexed_path)
    with pytest.raises(rag_module.ProjectPolicySyncError) as error:
        store._sync_workspace_project_policy_identity(root, workspace, new_context)

    assert error.value.retryable is True
    key = store._workspace_project_config_key(
        workspace, store._project_root_identity(root)
    )
    uncertain_key = store._workspace_read_uncertainty_key(workspace)
    with closing(store._connect()) as con:
        digest = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()[0]
        file_count = con.execute(
            "SELECT COUNT(*) FROM files WHERE workspace=?",
            (workspace,),
        ).fetchone()[0]
        chunk_count = con.execute(
            "SELECT COUNT(*) FROM chunks WHERE workspace=?",
            (workspace,),
        ).fetchone()[0]
        uncertain = con.execute(
            "SELECT value FROM rag_meta WHERE key=?", (uncertain_key,)
        ).fetchone()[0]
    assert digest == old_context.config_digest
    assert file_count == chunk_count == 1
    assert "denied.py" in uncertain


@pytest.mark.parametrize("foreign_owner", [False, True])
def test_project_policy_prune_preserves_other_ownership(tmp_path, foreign_owner):
    store = _store(tmp_path)
    root = tmp_path / "policy-owner-project"
    root.mkdir()
    config_path = root / ".local-ai.toml"
    config_path.write_text('exclude_paths = ["initial/**"]\n', encoding="utf-8")
    workspace = "policy-owner-workspace"
    initial = store.project_context(root)
    assert initial is not None
    store._sync_workspace_project_policy_identity(root, workspace, initial)
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO files (workspace, path, mtime_ns, size, content_hash) VALUES(?,?,?,?,?)",
            [(workspace, path, 1, 1, "hash") for path in ("missing.py", "other.py")],
        )
        con.executemany(
            "INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",
            [(workspace, path, 0, "hash", "text", "[]", "space") for path in ("missing.py", "other.py")],
        )
        con.executemany(
            "INSERT INTO rag_file_chunker_versions VALUES(?,?,?,?)",
            [(workspace, path, "hash", "version") for path in ("missing.py", "other.py")],
        )
        if foreign_owner:
            con.execute("INSERT INTO project_file_owners VALUES(?,?,?)",
                        (workspace, str(tmp_path / "foreign"), "other.py"))
        else:
            con.execute("INSERT INTO rag_documents(workspace,path) VALUES(?,?)", (workspace, "other.py"))
        con.commit()
    config_path.write_text('exclude_paths = ["other/**"]\n', encoding="utf-8")
    updated = store.project_context(root)
    assert updated is not None
    if foreign_owner:
        with pytest.raises(rag_module.ProjectPolicySyncError) as error:
            store._sync_workspace_project_policy_identity(root, workspace, updated)
        assert error.value.retryable is False
    else:
        assert store._sync_workspace_project_policy_identity(root, workspace, updated) == 1
    with closing(store._connect()) as con:
        paths = {row[0] for row in con.execute("SELECT path FROM files WHERE workspace=?", (workspace,))}
        chunks = {row[0] for row in con.execute("SELECT path FROM chunks WHERE workspace=?", (workspace,))}
        versions = {row[0] for row in con.execute(
            "SELECT path FROM rag_file_chunker_versions WHERE workspace=?", (workspace,)
        )}
    assert paths == chunks == versions == ({"missing.py", "other.py"} if foreign_owner else {"other.py"})


def test_project_policy_identity_prunes_confirmed_missing_path(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "policy-missing-project"
    root.mkdir()
    config_path = root / ".local-ai.toml"
    config_path.write_text('exclude_paths = ["initial/**"]\n', encoding="utf-8")
    workspace = "policy-missing-workspace"
    old_context = store.project_context(root)
    assert old_context is not None
    store._sync_workspace_project_policy_identity(root, workspace, old_context)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files (workspace, path, mtime_ns, size, content_hash) VALUES(?,?,?,?,?)",
            (workspace, "missing.py", 1, 1, "missing-hash"),
        )
        con.execute(
            "INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",
            (workspace, "missing.py", 0, "missing-hash", "gone", "[]", "space"),
        )
        con.commit()
    config_path.write_text('exclude_paths = ["other/**"]\n', encoding="utf-8")
    new_context = store.project_context(root)
    assert new_context is not None

    assert store._sync_workspace_project_policy_identity(
        root, workspace, new_context
    ) == 1
    key = store._workspace_project_config_key(
        workspace, store._project_root_identity(root)
    )
    with closing(store._connect()) as con:
        digest = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()[0]
        remaining = con.execute(
            "SELECT COUNT(*) FROM chunks WHERE workspace=?",
            (workspace,),
        ).fetchone()[0]
    assert digest == new_context.config_digest
    assert remaining == 0


def test_project_policy_identity_batches_fts_pruning(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "policy-batch-project"
    root.mkdir()
    config_path = root / ".local-ai.toml"
    config_path.write_text('exclude_paths = ["initial/**"]\n', encoding="utf-8")
    workspace = "policy-batch-workspace"
    initial = store.project_context(root)
    assert initial is not None
    store._sync_workspace_project_policy_identity(root, workspace, initial)

    paths = [f"files/{index}.py" for index in range(431)]
    for rel in paths:
        candidate = root / rel
        candidate.parent.mkdir(exist_ok=True)
        candidate.write_text("indexed source\n", encoding="utf-8")
    chunks = [
        (workspace, paths[index % len(paths)], index // len(paths), "hash", "indexed text", "[]", "space")
        for index in range(6804)
    ]
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO files (workspace,path,mtime_ns,size,content_hash) VALUES(?,?,?,?,?)",
            [
                (workspace, rel, (root / rel).stat().st_mtime_ns, 14, "hash")
                for rel in paths
            ],
        )
        con.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)", chunks)
        store._insert_chunk_fts_rows(
            con, [(workspace, row[1], row[2], row[4]) for row in chunks]
        )
        con.commit()

    config_path.write_text('exclude_paths = ["files/**"]\n', encoding="utf-8")
    updated = store.project_context(root)
    assert updated is not None
    original_connect = store._connect
    fts_deletes = []

    class _CountingConnection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            if sql.lstrip().lower().startswith("delete from chunk_fts where"):
                fts_deletes.append((sql, args[0]))
            return self._connection.execute(sql, *args)

        def close(self):
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    monkeypatch.setattr(
        store, "_connect", lambda: _CountingConnection(original_connect())
    )
    assert store._sync_workspace_project_policy_identity(root, workspace, updated) == len(paths)
    assert len(fts_deletes) == 2
    assert all(len(params) <= 401 for _sql, params in fts_deletes)
    with closing(original_connect()) as con:
        assert con.execute(
            "SELECT COUNT(*) FROM files WHERE workspace=?", (workspace,)
        ).fetchone()[0] == 0
        assert con.execute(
            "SELECT COUNT(*) FROM chunks WHERE workspace=?", (workspace,)
        ).fetchone()[0] == 0
        assert con.execute(
            "SELECT COUNT(*) FROM chunk_fts WHERE workspace=?", (workspace,)
        ).fetchone()[0] == 0


def test_chunk_fts_path_rows_migrate_and_delete_by_index(tmp_path):
    store = _store(tmp_path)
    workspace = "legacy-fts-workspace"
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
            (workspace, "old.py", 0, "legacy source"),
        )
        con.execute(
            "DELETE FROM rag_meta WHERE key='chunk_fts_path_rows_version'"
        )
        con.commit()

    migrated = _store(tmp_path)
    with closing(migrated._connect()) as con:
        mapping = con.execute(
            "SELECT fts_rowid,workspace,path FROM chunk_fts_path_rows"
        ).fetchone()
        assert tuple(mapping) == (1, workspace, "old.py")
        plan = [str(row[3]) for row in con.execute(
            "EXPLAIN QUERY PLAN SELECT fts_rowid FROM chunk_fts_path_rows "
            "WHERE workspace=? AND path IN (?)",
            (workspace, "old.py"),
        )]
        assert any("idx_chunk_fts_path_rows_path" in detail for detail in plan)
        delete_plan = [str(row[3]) for row in con.execute(
            "EXPLAIN QUERY PLAN DELETE FROM chunk_fts WHERE rowid IN "
            "(SELECT fts_rowid FROM chunk_fts_path_rows WHERE workspace=? AND path IN (?))",
            (workspace, "old.py"),
        )]
        assert any("VIRTUAL TABLE INDEX 0:=" in detail for detail in delete_plan)
        migrated._delete_chunk_fts_paths(con, workspace, ["old.py"])
        con.commit()
        assert con.execute(
            "SELECT COUNT(*) FROM chunk_fts WHERE workspace=?", (workspace,)
        ).fetchone()[0] == 0


def test_project_policy_identity_rejects_workspace_bound_to_another_root(tmp_path):
    store = _store(tmp_path)
    root_a = tmp_path / "root-a"
    root_b = tmp_path / "root-b"
    root_a.mkdir()
    root_b.mkdir()
    source = root_a / "from-a.py"
    source.write_text("root a source\n", encoding="utf-8")
    workspace = "shared-explicit-workspace"
    context_a = store.project_context(root_a)
    context_b = store.project_context(root_b)
    assert context_a is not None and context_b is not None
    store._sync_workspace_project_policy_identity(root_a, workspace, context_a)
    stat = source.stat()
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files (workspace, path, mtime_ns, size, content_hash) VALUES(?,?,?,?,?)",
            (workspace, "from-a.py", stat.st_mtime_ns, stat.st_size, "root-a-hash"),
        )
        con.execute(
            "INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",
            (workspace, "from-a.py", 0, "root-a-hash", "root a source", "[]", "space"),
        )
        con.commit()

    with pytest.raises(rag_module.ProjectPolicySyncError) as error:
        store._sync_workspace_project_policy_identity(root_b, workspace, context_b)

    assert error.value.retryable is False
    root_key = store._workspace_root_identity_key(workspace)
    with closing(store._connect()) as con:
        bound_root = con.execute(
            "SELECT value FROM rag_meta WHERE key=?", (root_key,)
        ).fetchone()[0]
        paths = con.execute(
            "SELECT path FROM files WHERE workspace=?",
            (workspace,),
        ).fetchall()
    assert bound_root == store._project_root_identity(root_a)
    assert [row[0] for row in paths] == ["from-a.py"]


def test_index_paths_step_retries_uncertain_only_publish_lock(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "uncertain-lock-project"
    root.mkdir()
    (root / "unreadable.py").write_text("content", encoding="utf-8")
    monkeypatch.setattr(rag_module, "_read_bounded_file", lambda *_args: None)
    state = {"begins": 0, "failures": 1}

    class _FlakyConnection:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, sql, *args):
            if sql == "BEGIN IMMEDIATE":
                state["begins"] += 1
                # Identity sync and first uncertainty publish succeed. Inject one
                # busy failure in the uncertain-only follow-up transaction.
                if state["begins"] == 3 and state["failures"]:
                    state["failures"] -= 1
                    raise sqlite3.OperationalError("database is locked")
            return self._connection.execute(sql, *args)

        def close(self):
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    original_connect = store._connect
    monkeypatch.setattr(store, "_connect", lambda: _FlakyConnection(original_connect()))

    workspace = "uncertain-lock-workspace"
    result = store.index_paths_step(str(root), workspace=workspace, paths=["unreadable.py"])

    assert result["success"] is True
    assert result["read_uncertain_paths"] == ["unreadable.py"]
    assert state["begins"] == 4
    with closing(original_connect()) as con:
        uncertain = store._workspace_read_uncertain_paths(con, workspace)
    assert uncertain == {"unreadable.py"}


def test_rag_index_retries_transient_publish_lock(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "locked.py").write_text("def locked():\n    return 1\n", encoding="utf-8")
    workspace = "locked-workspace"
    store._sync_workspace_project_policy_identity(
        root, workspace, store.project_context(root)
    )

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

    original_connect = store._connect
    monkeypatch.setattr(store, "_connect", lambda: _FlakyConnection(original_connect()))

    result = store.index(
        str(root), workspace=workspace, document_languages={"locked.py": "en"}
    )

    assert result["success"] is True
    assert state["begins"] == 2
    assert len(store.services.calls) == 1


def test_unresolved_embedding_token_fallback_is_explicit(tmp_path, monkeypatch):
    store = _store(tmp_path)
    store.services.embed = lambda *_args, **_kwargs: {"success": False, "error": "offline"}
    monkeypatch.setattr(store, "_search_fts_candidates", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(store, "_search_token_overlap", lambda *_args, **_kwargs: [
        {"path": "lexical.py", "chunk_no": 0, "text": "needle text", "content_hash": "h", "fts_score": 1.0}
    ])
    result = store._search_uncached("needle", "lexical-workspace", use_reranker=False)
    assert [row["path"] for row in result["results"]] == ["lexical.py"]
    assert result["degraded"] is True
    assert result["retrieval_mode"] == "lexical_fallback"
    assert result["lexical_backend"] == "token_overlap"


def test_cross_workspace_legacy_embeddings_are_recomputed_in_every_index_path(tmp_path):
    text = "def shared_legacy():\n    return 17\n"
    for mode in ("index", "index_step", "index_paths_step"):
        services = _Services()
        services.space_id = f"space-{mode}"
        store = _store(tmp_path / mode)
        store.services = services
        with closing(store._connect()) as con:
            con.execute(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
                ("source-workspace", "shared.py", 0, _fragment_hash(text), text, "[99.0,99.0]", ""),
            )
            con.commit()
        root = tmp_path / f"target-{mode}"
        root.mkdir()
        (root / "shared.py").write_text(text, encoding="utf-8")
        calls_before = len(services.calls)
        if mode == "index":
            result = store.index(
                str(root), workspace="target-workspace",
                document_languages={"shared.py": "en"},
            )
            workspace = "target-workspace"
        elif mode == "index_step":
            result = store.index_step(
                str(root), max_files=2, document_languages={"shared.py": "en"}
            )
            workspace = result["workspace"]
        else:
            workspace = "target-workspace"
            result = store.index_paths_step(
                str(root), workspace=workspace, paths=["shared.py"],
                document_languages={"shared.py": "en"},
            )
        assert result["success"] is True, result
        embedded_texts = [
            item
            for batch in services.calls[calls_before:]
            for item in batch
            if text in item.replace("\r\n", "\n")
        ]
        assert embedded_texts, (mode, result, services.calls[calls_before:])
        with closing(store._connect()) as con:
            row = con.execute(
                "SELECT embedding,embedding_space FROM chunks WHERE workspace=? AND path='shared.py'",
                (workspace,),
            ).fetchone()
        assert row is not None and row[1] == f"space-{mode}"
        vector = (
            struct.unpack(f"{len(row[0]) // 4}f", row[0])
            if isinstance(row[0], bytes)
            else json.loads(row[0])
        )
        assert tuple(vector) == (float(len(embedded_texts[0])), 1.0)


def test_rag_index_paths_step_retries_publish_lock_without_reembedding(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "project-step"
    root.mkdir()
    (root / "locked.py").write_text("def locked_step():\n    return 1\n", encoding="utf-8")
    workspace = "step-workspace"
    store._sync_workspace_project_policy_identity(
        root, workspace, store.project_context(root)
    )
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

    original_connect = store._connect
    monkeypatch.setattr(store, "_connect", lambda: _FlakyConnection(original_connect()))

    result = store.index_paths_step(
        str(root), workspace=workspace, paths=["locked.py"],
        document_languages={"locked.py": "en"},
    )

    assert result["success"] is True
    assert state["begins"] == 2
    assert len(store.services.calls) == 1


@pytest.mark.parametrize("flag,value", [("partial", True), ("complete", False), ("output_truncated", True)])
def test_query_embedding_incomplete_uses_lexical_results_only(tmp_path, monkeypatch, flag, value):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / "auth.py").write_text("def authenticate_jwt_token(): return True\n", encoding="utf-8")
    workspace = store.workspace_id(str(root))
    indexed = store.index_paths_step(str(root), workspace=workspace, paths=["auth.py"],
                                     document_languages={"auth.py": "en"})
    assert indexed["success"] is True
    original = store.services.embed
    calls = []

    def incomplete(texts, **kwargs):
        calls.append(True)
        return {**original(texts, **kwargs), flag: value}

    monkeypatch.setattr(store.services, "embed", incomplete)
    result = store.search("authenticate_jwt_token", workspace=workspace, language="en", semantic_only=True)
    assert result["degraded"] is True
    assert result["results"] == []
    assert result["reason"] == "document_embedding_incomplete"
    result = store.search("authenticate_jwt_token", workspace=workspace, language="en")
    assert result["degraded"] is True
    assert result["results"]
    assert len(calls) == 2


def test_ingested_document_does_not_publish_incomplete_vectors(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    original = store.services.embed
    calls = []

    def incomplete(texts, **kwargs):
        calls.append(True)
        return {**original(texts, **kwargs), "partial": True}

    monkeypatch.setattr(store.services, "embed", incomplete)
    workspace = store.workspace_id(str(root))
    result = store.ingest_document(root=str(root), workspace=workspace,
                                   content="A unique reference about forest growth.",
                                   title="Forest", metadata={"language": "en"})
    assert calls == [True]
    assert result["embedded"] is False
    assert result["embedded_chunks"] == 0
    assert result["degraded"] is True
    assert result["embedding_failure_kind"] is not None


def test_semantic_search_does_not_claim_complete_index_with_uncertain_path(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "uncertain-source-search"
    root.mkdir()
    (root / "module.py").write_text("def indexed_value(): return 'stable source'\n", encoding="utf-8")
    indexed = store.index(str(root))
    assert indexed["success"] is True
    workspace = indexed["workspace"]

    with closing(store._connect()) as con:
        store._update_workspace_read_uncertainty(
            con, workspace, uncertain_paths={"unreadable.py"}, bump_generation=False,
        )
        con.commit()

    result = store.search(
        "stable source", workspace=workspace, top_k=2,
        use_reranker=False, semantic_only=True,
    )

    assert result["success"] is True
    assert result["results"]
    assert result["degraded"] is True
    assert result["fallback"] == "source_read_uncertain"
    assert result["fully_indexed"] is False


def test_rag_training_scope_uses_bound_workspace_not_client_alias(tmp_path):
    from local_ai_hub.laya_training_collector import LayaTrainingCollector
    from local_ai_hub.reranker import Reranker
    from types import SimpleNamespace

    personal = tmp_path / "personal-project"
    work = tmp_path / "work-project"
    personal.mkdir(); work.mkdir()
    for root, marker in ((personal, "personal"), (work, "work-customer-identifier-842")):
        (root / "src").mkdir()
        (root / "src/a.py").write_text(f"def relevant(): return '{marker}'", encoding="utf-8")
        (root / "src/b.py").write_text("def unrelated(): return 42", encoding="utf-8")
    store = _store(tmp_path)
    collector = LayaTrainingCollector(
        triplet_inbox_path=tmp_path / "capture" / "triplets.jsonl",
        laya_inbox_path=tmp_path / "capture" / "laya.jsonl",
        dpo_inbox_path=tmp_path / "capture" / "dpo.jsonl",
        enabled=True, mode="personal", personal_roots=[str(personal)],
        personal_code_roots=[str(personal / "src")],
    )
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.retrieval_candidates import RetrievalCandidateStore
    pending = RetrievalCandidateStore(AgentStateStore(tmp_path / "capture" / "agent_state.sqlite"))
    collector.bind_retrieval_store(pending)
    observed = []
    class FixtureReranker:
        device = active_device = "cpu"
        active_backend = "fixture"
        training_collector = collector
        def rerank(self, query, docs, **kwargs):
            observed.append((kwargs["top_k"], query))
            assert len(docs) >= 2
            worker = SimpleNamespace(
                model_name="fixture", active_backend="fixture", active_device="cpu",
                _fallback_reason=None, _ensure_model=lambda **_: True,
                _cpu_device_is_explicit=lambda: True,
                _execution_identity=lambda: {"fixture": True},
                _rerank_uncached=lambda *a, top_k, **kw: {"success": True, "model": "fixture", "results": [
                    {"index": i, "score": 1.0 / (i + 1)} for i in range(len(docs))][:top_k]},
                flight_group=SimpleNamespace(do=lambda key, fn, **kw: (fn(), False)),
                training_collector=collector,
            )
            return Reranker._rerank_without_admission(worker, query, docs, **kwargs)
    try:
        for root, alias in ((personal, "arbitrary-personal-alias"), (work, store.workspace_id(str(personal)))):
            assert store.index_paths_step(str(root), workspace=alias, paths=["src/a.py", "src/b.py"],
                document_languages={"src/a.py": "en", "src/b.py": "en"})["success"] is True
        store.reranker = FixtureReranker()
        for alias in ("arbitrary-personal-alias", store.workspace_id(str(personal))):
            # Even the misleading personal-looking ID must respect its actual bound root.
            result = store.search("relevant", workspace=alias, top_k=1, use_reranker=True, language="en")
            assert result["success"] and result["reranked"] and len(result["results"]) == 1, (result, observed)
        assert observed == [(2, "relevant"), (1, "relevant")]
        # A document upload disguised as an existing .py path must be rejected
        # even though its alias, directory and filename look approved.
        with closing(store._connect()) as con:
            con.execute("INSERT INTO rag_documents(workspace,path,language,route_id,content_hash) "
                        "SELECT workspace,path,language,route_id,content_hash FROM files WHERE workspace=? AND path=?",
                        ("arbitrary-personal-alias", "src/a.py"))
            con.commit()
        store._search_uncached("relevant uploaded", "arbitrary-personal-alias", top_k=1,
                               use_reranker=True, embedding_language="en")
        assert observed[-1] == (1, "relevant uploaded")
        with closing(store._connect()) as con:
            con.execute("DELETE FROM rag_documents WHERE workspace=? AND path=?", ("arbitrary-personal-alias", "src/a.py"))
            con.commit()
        # Written source changed since its indexed metadata: no stale teacher sample.
        (personal / "src/a.py").write_text("def relevant(): return 'changed personal'", encoding="utf-8")
        store._search_uncached("relevant changed", "arbitrary-personal-alias", top_k=1,
                               use_reranker=True, embedding_language="en")
        assert observed[-1] == (1, "relevant changed")
        # A legacy workspace with missing root binding must not capture even if
        # indexed content is still available to the retrieval layer.
        with closing(store._connect()) as con:
            con.execute("DELETE FROM rag_meta WHERE key=?", (store._workspace_root_identity_key("arbitrary-personal-alias"),))
            con.commit()
        store._search_uncached("relevant again", "arbitrary-personal-alias", top_k=1,
                               use_reranker=True, embedding_language="en")
        assert observed[-1] == (1, "relevant again")
        assert collector.flush()
        counts = collector.get_stats()["retrieval_candidates"]
        assert counts["full_ranked_observations"] == 1 and counts["full_ranked_documents"] == 2
        assert counts["skipped"] == {"insufficient_verified_documents": 2}
        assert counts["omitted"] == {"source_binding_unavailable": 1, "source_changed": 1}
        samples = pending.list(collector, personal)
        assert len(samples) == 1 and samples[0]["status"] == "pending"
        assert not collector.triplet_inbox.exists()
        with closing(pending._connect()) as con:
            serialized = con.execute("SELECT observation_json FROM retrieval_candidates").fetchall()
        assert len(serialized) == 1 and "work-customer-identifier-842" not in serialized[0][0]
        assert "relevant" in serialized[0][0] and "relevant uploaded" not in serialized[0][0]
        assert not collector.content_allowed()
    finally:
        collector.close()


@pytest.mark.parametrize("windowed,binding_changed,drop_second", [(False, False, False), (True, False, False), (False, True, False), (False, False, True)])
def test_rag_partial_capture_keeps_only_individually_verified_source_chunks(tmp_path, monkeypatch, windowed, binding_changed, drop_second):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.laya_training_collector import LayaTrainingCollector
    from local_ai_hub.retrieval_candidates import RetrievalCandidateStore
    from local_ai_hub import reranker_contracts

    root = tmp_path / "personal"
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    sources = {
        "src/alpha.py": "def shared_alpha(): return 'shared operation alpha'",
        "src/beta.py": "def shared_beta(): return 'shared operation beta'",
        "src/late.py": "def shared_late(): return 'shared operation LATE_SENTINEL'",
        "src/stale.py": "def shared_stale(): return 'shared operation STALE_SENTINEL'",
        "docs/excluded.py": "def shared_doc(): return 'shared operation EXCLUDED_SENTINEL'",
        "src/upload.py": "def shared_upload(): return 'shared operation UPLOAD_SENTINEL'",
        "src/unsafe.py": "def shared_unsafe(): return 'shared operation api_key=SECRET_VALUE'",
        "src/mismatch.py": "def shared_mismatch(): return 'shared operation BINDING_SENTINEL'",
    }
    for rel, text in sources.items():
        (root / rel).write_text(text, encoding="utf-8")
    store = _store(tmp_path)
    ws = store.workspace_id(str(root))
    assert store.index_paths_step(str(root), workspace=ws, paths=list(sources),
        document_languages={rel: "en" for rel in sources})["success"]
    with closing(store._connect()) as con:
        con.execute("INSERT INTO rag_documents(workspace,path,language,route_id,content_hash) "
                    "SELECT workspace,path,language,route_id,content_hash FROM files WHERE workspace=? AND path=?",
                    (ws, "src/upload.py"))
        con.commit()
    (root / "src/stale.py").write_text("changed source", encoding="utf-8")
    policy = LayaTrainingCollector(enabled=True, mode="personal", personal_roots=[str(root)],
                                   personal_code_roots=[str(root / "src")])
    pending = RetrievalCandidateStore(AgentStateStore(tmp_path / "capture" / "agent_state.sqlite"))
    policy.bind_retrieval_store(pending)
    calls = []

    class SlateReranker:
        device = active_device = "cpu"
        active_backend = "fixture"
        max_length = 512
        training_collector = None

        def rag_window_tokenizer(self):
            return object()

        def rag_window_identity_matches(self):
            return True

        def rerank(self, query, docs, **kwargs):
            calls.append((len(docs), kwargs["top_k"]))
            if self.training_collector is not None:
                if binding_changed:
                    with closing(store._connect()) as con:
                        con.execute("UPDATE rag_meta SET value=? WHERE key=?",
                                    (store._project_root_identity(tmp_path / "foreign"), store._workspace_root_identity_key(ws)))
                        con.commit()
                else:
                    # The candidate was current at pre-gate but changed before capture.
                    (root / "src/late.py").write_text("changed during actual teacher ranking", encoding="utf-8")
                    if drop_second:
                        (root / "src/beta.py").write_text("also changed during actual ranking", encoding="utf-8")
            ranked = [{"index": i, "score": float(len(docs) - i)} for i in range(len(docs))]
            return {"success": True, "model": "fixture", "backend": "fixture", "device": "cpu",
                    "results": ranked[:kwargs["top_k"]] if kwargs["top_k"] is not None else ranked}

    if windowed:
        store.config["rag"]["reranker_windowing"] = True
        monkeypatch.setattr(reranker_contracts, "plan_windows", lambda tokenizer, query, docs, max_length, **kw:
                            [(i, 0, len(doc)) for i, doc in enumerate(docs)] + [(0, 0, 8)])
    reranker = store.reranker = SlateReranker()
    original_bindings = store._capture_retrieval_bindings

    def change_one_indexed_chunk(*args):
        # The candidate came from the earlier retrieval snapshot; only that
        # exact chunk's provenance is altered before capture qualification.
        with closing(store._connect()) as con:
            con.execute("UPDATE chunks SET content_hash=? WHERE workspace=? AND path=?",
                        ("f" * 40, ws, "src/mismatch.py"))
            con.commit()
        return original_bindings(*args)

    monkeypatch.setattr(store, "_capture_retrieval_bindings", change_one_indexed_chunk)
    try:
        baseline = store._search_uncached("shared operation", ws, top_k=2, use_reranker=True, embedding_language="en")
        assert baseline["success"] and baseline["reranked"] and len(baseline["results"]) == 2
        reranker.training_collector = policy
        actual = store._search_uncached("shared operation", ws, top_k=2, use_reranker=True, embedding_language="en")
        assert actual["success"] and actual["reranked"]
        assert [(a["path"], a["chunk_no"]) for a in actual["results"]] == [
            (a["path"], a["chunk_no"]) for a in baseline["results"]]
        assert len(calls) == 2 and calls[0][0] == calls[1][0] == len(sources) + int(windowed)
        assert calls[1][1] == (None if windowed else len(sources))
        assert policy.flush()
        listed = pending.list(policy, root)
        if binding_changed:
            assert listed == []
            assert policy.get_stats()["retrieval_candidates"]["skipped"]["workspace_binding_changed"] == 1
            return
        if drop_second:
            assert listed == []
            stats = policy.get_stats()["retrieval_candidates"]
            assert stats["full_ranked_documents"] == len(sources) and stats["skipped"]["insufficient_verified_documents"] == 1
            return
        assert len(listed) == 1 and listed[0]["status"] == "pending"
        with closing(pending._connect()) as con:
            payload = con.execute("SELECT observation_json FROM retrieval_candidates").fetchone()[0]
        observation = json.loads(payload)
        assert {d["path"] for d in observation["documents"]} == {"src/alpha.py", "src/beta.py"}
        assert all(w not in payload for w in ("LATE_SENTINEL", "STALE_SENTINEL", "EXCLUDED_SENTINEL",
                   "UPLOAD_SENTINEL", "SECRET_VALUE", "BINDING_SENTINEL", "src/late.py", "src/stale.py", "docs/excluded.py", "src/upload.py", "src/unsafe.py", "src/mismatch.py"))
        scope = observation["collection_scope"]
        assert scope == {"kind": "partial", "teacher_documents": len(sources), "source_verified_documents": 3,
                         "reviewable_documents": 2, "retained_documents": 2, "full_rank_verified": True}
        ranks = observation["teacher"]["ranking"]
        assert set(ranks) == {d["document_id"] for d in observation["documents"]}
        assert all(0 <= v["rank"] < len(sources) for v in ranks.values()) and len({v["rank"] for v in ranks.values()}) == 2
        stats = policy.get_stats()["retrieval_candidates"]
        assert stats["full_ranked_documents"] == len(sources) and stats["full_ranked_observations"] == 1
        assert stats["persisted"] == 1 and stats["omitted"]["chunk_binding_unavailable"] == 1
        visible = pending.get(policy, root, listed[0]["candidate_id"], include_collection_scope=True)
        assert visible["collection_scope"] == scope and "teacher" not in visible and "score" not in json.dumps(visible)
        assert pending.export_train(policy, root)["rows"] == 0
        labels = {d["document_id"]: ("relevant" if d["path"] == "src/alpha.py" else "nonrelevant")
                  for d in visible["documents"]}
        pending.label(policy, root, listed[0]["candidate_id"], labels)
        exported = pending.export_train(policy, root)
        assert exported["rows"] == 1
        text = Path(exported["path"]).read_text(encoding="utf-8")
        assert "shared operation alpha" in text and "shared operation beta" in text
        assert all(w not in text for w in ("LATE_SENTINEL", "STALE_SENTINEL", "EXCLUDED_SENTINEL",
                                           "UPLOAD_SENTINEL", "SECRET_VALUE", "BINDING_SENTINEL"))
    finally:
        policy.close()


def test_policy_exclusion_retires_only_unindexed_out_of_scope_markers(tmp_path):
    store = _store(tmp_path)
    root = tmp_path / "policy-marker"
    root.mkdir()
    (root / ".local-ai.toml").write_text('exclude_paths = ["ignored/**"]\n', encoding="utf-8")
    (root / "ignored").mkdir()
    (root / "ignored" / "old.py").write_bytes(b"bad\x00input")
    (root / "active.py").write_bytes(b"still\x00unreadable")
    workspace = store.workspace_id(str(root))
    with closing(store._connect()) as con:
        store._update_workspace_read_uncertainty(con, workspace,
            uncertain_paths={"ignored/old.py", "active.py", "*", "../outside.py"})
        con.commit()
    assert store.index(str(root), workspace=workspace)["success"]
    with closing(store._connect()) as con:
        assert store._workspace_read_uncertain_paths(con, workspace) == {"active.py", "*", "../outside.py"}


def test_authoritative_index_clears_only_absent_never_indexed_uncertainty(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "uncertain-absent"
    root.mkdir()
    (root / "valid.py").write_text("def trusted(): return 1\n", encoding="utf-8")
    unreadable = root / "unreadable.py"
    unreadable.write_text("def unavailable(): return 2\n", encoding="utf-8")
    workspace = store.workspace_id(str(root))
    with closing(store._connect()) as con:
        store._update_workspace_read_uncertainty(con, workspace,
            uncertain_paths={"deleted.py", "unreadable.py", "*", "../outside.py"})
        con.commit()
    original = rag_index._read_bounded_file

    def fail_read(path, *args, **kwargs):
        if Path(path) == unreadable:
            return None
        return original(path, *args, **kwargs)

    monkeypatch.setattr(rag_index, "_read_bounded_file", fail_read)
    result = store.index(str(root), workspace=workspace)
    assert result["success"] is True
    with closing(store._connect()) as con:
        uncertain = store._workspace_read_uncertain_paths(con, workspace)
        assert uncertain == {"unreadable.py", "*", "../outside.py"}
        assert con.execute("SELECT 1 FROM files WHERE workspace=? AND path=?", (workspace, "deleted.py")).fetchone() is None


def test_uncertain_absent_marker_reappearing_before_publish_is_retained(tmp_path, monkeypatch):
    store = _store(tmp_path)
    root = tmp_path / "uncertain-reappeared"
    root.mkdir()
    (root / "valid.py").write_text("def stable(): return 1\n", encoding="utf-8")
    workspace = store.workspace_id(str(root))
    with closing(store._connect()) as con:
        store._update_workspace_read_uncertainty(con, workspace, uncertain_paths={"reappeared.py"})
        con.commit()
    original = store._uncertainty_path_is_absent
    observed = []

    def reappears(path, rel):
        absent = original(path, rel)
        observed.append(absent)
        if absent:
            (path / rel).write_text("def arrived(): return 2\n", encoding="utf-8")
        return absent

    monkeypatch.setattr(store, "_uncertainty_path_is_absent", reappears)
    assert store.index(str(root), workspace=workspace)["success"] is True
    assert observed == [True, False]
    with closing(store._connect()) as con:
        assert store._workspace_read_uncertain_paths(con, workspace) == {"reappeared.py"}
