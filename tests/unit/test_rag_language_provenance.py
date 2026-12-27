from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing

import pytest

import local_ai_hub.rag_maintenance as maintenance_module
import local_ai_hub.rag_index as index_module
import local_ai_hub.rag_workspaces as workspaces_module
import local_ai_hub.rag_retrieval as retrieval_module
from local_ai_hub.rag import RAGStore


class _LanguageEmbedder:
    def __init__(self):
        self.languages: list[str | None] = []

    def embed(self, texts, *, language=None, **_kwargs):
        self.languages.append(language)
        digest = _digest(language)
        return {
            "success": True,
            "model": "embedder-v1",
            "backend": "sentence-transformers",
            "device": "cpu",
            "model_digest": digest,
            "embedding_space_id": f"space:{digest}",
            "embeddings": [[1.0, 0.0] for _ in texts],
        }


def _digest(language: str | None) -> str:
    return ("b" if language == "fr" else "a") * 64


def _route(_config, *, operation, language=None, **_kwargs):
    if operation != "document" or language not in {"en", "fr", "cs"}:
        return None
    return {
        "purpose": "embedding_document",
        "language": language,
        "model": "embedder-v1",
        "backend": "sentence-transformers",
        "device": "cpu",
        "model_digest": _digest(language),
    }


def _store(tmp_path, monkeypatch, *, route=_route):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route", route
    )
    embedder = _LanguageEmbedder()
    store = RAGStore({
        "server": {"state_dir": str(tmp_path / "state")},
        "rag": {"extensions": [".txt"], "chunk_chars": 256, "chunk_overlap_chars": 0},
        "models": {"embedding": "embedder-v1", "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu", "embedding_dimension": 2},
    }, embedder)
    return store, embedder


def test_language_map_is_explicit_root_relative_and_rejects_wildcards(tmp_path):
    store = RAGStore.__new__(RAGStore)
    root = tmp_path / "root"
    root.mkdir()
    assert store._document_languages(root, {"src/a.txt": "en"}) == {"src/a.txt": "en"}
    for language in ("*", "auto", "unknown", "en ", ""):
        with pytest.raises(ValueError):
            store._document_languages(root, {"a.txt": language})
    for mapping in ({"../outside.txt": "en"}, {"a\\b.txt": "en", "a/b.txt": "fr"}):
        with pytest.raises(ValueError):
            store._document_languages(root, mapping)


def test_language_map_rejects_symlink_escape(tmp_path):
    store = RAGStore.__new__(RAGStore)
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    link = root / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    with pytest.raises(ValueError):
        store._document_languages(root, {"linked/file.txt": "en"})


def test_query_embedding_identity_mismatch_never_reaches_scoring(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('test','a.txt',0,'h','candidate','[1,0]','space')"
        )
        con.commit()
    expected = {"language": "en", "model": "embedder-v1", "backend": "sentence-transformers",
                "device": "cpu", "model_digest": "a" * 64}
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kw: {
            **expected, "purpose": "embedding_query", "language": language,
        } if operation == "query" and language == "en" else None,
    )
    original_embed = embedder.embed

    def wrong_digest(texts, *, language=None, **kwargs):
        result = original_embed(texts, language=language, **kwargs)
        result["model_digest"] = "c" * 64
        return result

    embedder.embed = wrong_digest
    result = store._search_uncached(
        "query", "test", use_reranker=False, semantic_only=True, embedding_language="en"
    )
    assert result["fallback"] == "embedding_backend"
    assert result["results"] == []



def test_query_missing_pinned_identity_never_reaches_scoring(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('test','a.txt',0,'h','candidate','[1,0]','space')"
        )
        con.commit()
    expected = {"language": "en", "model": "embedder-v1", "backend": "auto",
                "device": "cpu", "model_digest": "a" * 64}
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kw: {
            **expected, "purpose": "embedding_query", "language": language,
        } if operation == "query" and language == "en" else None,
    )
    original_embed = embedder.embed

    def missing_identity(texts, **kwargs):
        result = original_embed(texts, **kwargs)
        result["model_digest"] = None
        return result

    embedder.embed = missing_identity
    result = store._search_uncached(
        "query", "test", use_reranker=False, semantic_only=True, embedding_language="en"
    )
    assert result["results"] == []
    assert result["degraded"] is True
    assert result["reason"] == "query_embedding_identity_mismatch"


def test_search_excludes_unqualified_path_vectors_from_mixed_workspace(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    digest = _digest("en")
    route = {
        "purpose": "embedding_document", "language": "en", "model": "embedder-v1",
        "backend": "sentence-transformers", "device": "cpu", "model_digest": digest,
    }
    route_id = store._document_route_id(route)
    space = f"space:{digest}"
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id) "
            "VALUES('mixed',?,1,1,?,?,?,?)",
            [
                ("qualified.txt", "qualified-hash", "qualified-source", "en", route_id),
                ("unknown.txt", "unknown-hash", "unknown-source", None, None),
            ],
        )
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('mixed',?,0,?,?,?,?)",
            [
                ("qualified.txt", "qualified-chunk-hash", "qualified result", "[1,0]", space),
                ("unknown.txt", "unknown-chunk-hash", "must stay hidden", "[1,0]", space),
            ],
        )
        con.commit()
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kw: (
            {**route, "purpose": "embedding_query", "language": language}
            if operation == "query" and language == "en" else
            route if operation == "document" and language == "en" else
            None
        ),
    )

    result = store._search_uncached(
        "needle", "mixed", use_reranker=False, semantic_only=True, embedding_language="en"
    )

    assert result["success"] is True, result
    assert [row["path"] for row in result["results"]] == ["qualified.txt"]


def test_qualified_indexed_file_retrieves_with_per_chunk_hashes(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.txt").write_text("qualified retrieval evidence", encoding="utf-8")
    store, _embedder = _store(tmp_path, monkeypatch)
    current_route = _route(None, operation="document", language="en")
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kw: (
            {**current_route, "purpose": "embedding_query"}
            if operation == "query" and language == "en" else
            current_route if operation == "document" and language == "en" else
            None
        ),
    )
    workspace = store.workspace_id(str(root))
    indexed = store.index_paths_step(
        str(root), workspace=workspace, paths=["guide.txt"],
        document_languages={"guide.txt": "en"},
    )
    assert indexed["success"] is True, indexed
    with closing(store._connect()) as con:
        file_hash = con.execute(
            "SELECT content_hash FROM files WHERE workspace=? AND path='guide.txt'", (workspace,)
        ).fetchone()[0]
        chunk_hash = con.execute(
            "SELECT content_hash FROM chunks WHERE workspace=? AND path='guide.txt'", (workspace,)
        ).fetchone()[0]
    assert file_hash != chunk_hash

    result = store.search(
        "qualified retrieval", workspace=workspace, use_reranker=False,
        semantic_only=True, language="en",
    )
    assert result["success"] is True, result
    assert any(item["path"] == "guide.txt" for item in result["results"])


def test_search_fails_closed_when_document_route_is_revoked(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    route = {
        "purpose": "embedding_document", "language": "en", "model": "embedder-v1",
        "backend": "sentence-transformers", "device": "cpu", "model_digest": _digest("en"),
    }
    route_id = store._document_route_id(route)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id) "
            "VALUES('revoked','a.txt',1,1,'h','source','en',?)", (route_id,)
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('revoked','a.txt',0,'h','stale candidate','[1,0]',?)", (f"space:{_digest('en')}",)
        )
        con.commit()
    state = {"document_route_available": True}
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kw: (
            {**route, "purpose": "embedding_query", "language": language}
            if operation == "query" and language == "en" else
            route if operation == "document" and language == "en" and state["document_route_available"] else
            None
        ),
    )
    original_embed = embedder.embed

    def revoke_after_query_embedding(texts, **kwargs):
        result = original_embed(texts, **kwargs)
        state["document_route_available"] = False
        return result

    embedder.embed = revoke_after_query_embedding
    centroid_calls = []
    monkeypatch.setattr(store, "_centroid_index_for_search", lambda *args: centroid_calls.append(args))

    result = store._search_uncached(
        "needle", "revoked", use_reranker=False, semantic_only=True, embedding_language="en"
    )

    assert result["degraded"] is True
    assert result["fallback"] == "document_embedding_identity_mismatch"
    assert result["reindex_required"] is True
    assert result["results"] == []
    assert centroid_calls == []
    assert embedder.languages == ["en"]


def test_search_cache_revalidates_document_route_evidence_without_index_generation_change(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    digest = _digest("en")
    document_route = {
        "purpose": "embedding_document", "language": "en", "model": "embedder-v1",
        "backend": "sentence-transformers", "device": "cpu", "model_digest": digest,
    }
    query_route = {**document_route, "purpose": "embedding_query"}
    state = {"document_route_available": True}
    embedder.space_id = f"space:{digest}"
    route_id = store._document_route_id(document_route)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id) "
            "VALUES('cached','a.txt',1,1,'h','source','en',?)", (route_id,)
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('cached','a.txt',0,'h','cached candidate','[1,0]',?)", (f"space:{digest}",)
        )
        con.commit()
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kw: (
            query_route if operation == "query" and language == "en" else
            document_route if operation == "document" and language == "en" and state["document_route_available"] else
            None
        ),
    )
    with closing(store._connect()) as con:
        generation_before = store._workspace_index_generation(con, "cached")
    first = store.search("needle", workspace="cached", use_reranker=False,
                         semantic_only=True, language="en")
    assert first["results"] and first["search_cache"]["hit"] is False
    with closing(store._connect()) as con:
        generation_after_first = store._workspace_index_generation(con, "cached")
    assert generation_after_first == generation_before

    state["document_route_available"] = False
    second = store.search("needle", workspace="cached", use_reranker=False,
                          semantic_only=True, language="en")

    assert second["results"] == []
    assert second["degraded"] is True
    assert second["search_cache"]["hit"] is False
    with closing(store._connect()) as con:
        assert store._workspace_index_generation(con, "cached") == generation_after_first


@pytest.mark.parametrize("phase", ["initial", "revalidation"])
@pytest.mark.parametrize("cancelled", [False, True])
def test_search_route_wait_reports_deadline_or_cancellation(tmp_path, monkeypatch, phase, cancelled):
    store, _embedder = _store(tmp_path, monkeypatch)
    event = threading.Event()
    route = {"model": "embedder-v1", "backend": "sentence-transformers", "device": "cpu"}
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_a, **_kw: route)
    calls = []

    def discover(*_args, **_kwargs):
        calls.append(True)
        if len(calls) == (1 if phase == "initial" else 2):
            if cancelled:
                event.set()
            raise TimeoutError
        return (), "none", False

    monkeypatch.setattr(store, "_qualified_document_routes_for_query", discover)
    monkeypatch.setattr(store, "_search_uncached", lambda *_a, **_kw: {
        "success": True, "results": [{"text": "candidate"}],
    })
    result = store.search("needle", workspace="ws", semantic_only=True, cancel_event=event)
    assert result["success"] is False
    assert result["results"] == []
    assert result["fallback"] == ("cancelled" if cancelled else "deadline_exceeded")
    assert result["cancelled"] is cancelled
    assert result["timed_out"] is not cancelled
    assert result.get("reindex_required") is not True


def test_search_revalidates_query_route_after_embedding_before_return(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    digest = _digest("en")
    document_route = {
        "purpose": "embedding_document", "language": "en", "model": "embedder-v1",
        "backend": "sentence-transformers", "device": "cpu", "model_digest": digest,
        "receipt_id": "doc-receipt-1", "expires_at": 9999999999,
    }
    query_route = {**document_route, "purpose": "embedding_query", "receipt_id": "query-receipt-1"}
    state = {"query_route_available": True}
    route_id = store._document_route_id(document_route)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id) "
            "VALUES('query-revoked','a.txt',1,1,'h','source','en',?)", (route_id,)
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('query-revoked','a.txt',0,'h','candidate','[1,0]',?)", (f"space:{digest}",)
        )
        con.commit()
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kw: (
            query_route if operation == "query" and language == "en" and state["query_route_available"] else
            document_route if operation == "document" and language == "en" else
            None
        ),
    )
    original_embed = embedder.embed

    def revoke_query_after_embed(texts, **kwargs):
        result = original_embed(texts, **kwargs)
        state["query_route_available"] = False
        return result

    embedder.embed = revoke_query_after_embed
    result = store.search(
        "needle", workspace="query-revoked", use_reranker=False,
        semantic_only=True, language="en",
    )

    assert result["results"] == []
    assert result["degraded"] is True
    assert result["fallback"] == "query_embedding_qualification_changed"


def test_mixed_language_sources_are_partitioned_and_language_change_reembeds(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("same source text", encoding="utf-8")
    (root / "b.txt").write_text("another source text", encoding="utf-8")

    first = store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt", "b.txt"],
        document_languages={"a.txt": "en", "b.txt": "cs"},
    )
    assert first["success"] is True
    assert set(embedder.languages) == {"en", "cs"}
    assert len(embedder.languages) == 2
    embedder.languages.clear()

    changed = store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt"], document_languages={"a.txt": "fr"},
    )
    assert changed["success"] is True
    assert changed["reused_chunks"] == 0
    assert changed["embedded_chunks"] == 1
    assert embedder.languages == ["fr"]
    with closing(store._connect()) as con:
        assert con.execute("SELECT language FROM files WHERE workspace='ws' AND path='a.txt'").fetchone()[0] == "fr"


def test_mixed_qualified_and_unknown_paths_report_partial_degraded_state(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("qualified", encoding="utf-8")
    (root / "plugin.txt").write_text("untracked plugin text", encoding="utf-8")

    result = store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt", "plugin.txt"],
        document_languages={"a.txt": "en"},
    )
    assert result["success"] is True
    assert result["degraded"] is True
    assert result["unqualified_paths"] == ["plugin.txt"]
    with closing(store._connect()) as con:
        plugin_vector = con.execute(
            "SELECT embedding FROM chunks WHERE workspace='ws' AND path='plugin.txt'"
        ).fetchone()[0]
        assert con.execute("SELECT COUNT(*) FROM chunk_fts WHERE workspace='ws' AND path='plugin.txt'").fetchone()[0] == 1
    assert plugin_vector == ""


@pytest.mark.parametrize("full_index", [False, True])
def test_partially_qualified_update_preserves_unavailable_document_vectors(tmp_path, monkeypatch, full_index):
    store, embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("First indexed document", encoding="utf-8")
    (root / "b.txt").write_text("Second indexed document", encoding="utf-8")

    def update(**kwargs):
        if full_index:
            return store.index(str(root), workspace="ws", **kwargs)
        return store.index_paths_step(str(root), workspace="ws", paths=["a.txt", "b.txt"], **kwargs)

    assert update(document_languages={"a.txt": "cs", "b.txt": "en"})["success"]
    with closing(store._connect()) as con:
        before = tuple(con.execute(
            "SELECT text,embedding,embedding_space FROM chunks WHERE workspace='ws' AND path='a.txt'"
        ).fetchone())
    assert before[1]
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda config, *, operation, language=None: _route(config, operation=operation, language=language)
        if language != "cs" else None,
    )
    (root / "a.txt").write_text("Updated Czech document", encoding="utf-8")
    (root / "b.txt").write_text("Updated qualified document", encoding="utf-8")
    embedder.languages.clear()

    result = update()

    assert result["success"] is True, result
    assert result["degraded"] is True
    assert result["unqualified_paths"] == ["a.txt"]
    assert embedder.languages == ["en"]
    with closing(store._connect()) as con:
        assert tuple(con.execute(
            "SELECT text,embedding,embedding_space FROM chunks WHERE workspace='ws' AND path='a.txt'"
        ).fetchone()) == before
        newer = con.execute(
            "SELECT text,embedding FROM chunks WHERE workspace='ws' AND path='b.txt'"
        ).fetchone()
        assert newer[0] == "Updated qualified document"
        assert newer[1]
    assert result["remaining_changed_paths"] == ["a.txt"]


def test_full_index_keeps_original_space_until_all_stored_vectors_can_be_replaced(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("First indexed document", encoding="utf-8")
    (root / "b.txt").write_text("Second indexed document", encoding="utf-8")
    assert store.index(str(root), workspace="ws", document_languages={"a.txt": "cs", "b.txt": "en"})["success"]
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda config, *, operation, language=None: _route(config, operation=operation, language=language)
        if language != "cs" else None,
    )
    embedder.space_id = f"space:{_digest('fr')}"
    embedder.languages.clear()

    result = store.index(str(root), workspace="ws", document_languages={"b.txt": "fr"})

    assert result["success"] is False, result
    assert result["index_preserved"] is True
    assert result["preserved_paths"] == ["a.txt"]
    assert embedder.languages == []
    with closing(store._connect()) as con:
        spaces = {row[0] for row in con.execute("SELECT DISTINCT embedding_space FROM chunks WHERE workspace='ws'")}
    assert spaces == {f"space:{_digest('en')}"}


def test_language_change_without_route_preserves_existing_vectors_and_fts(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("first document", encoding="utf-8")
    (root / "b.txt").write_text("second document", encoding="utf-8")
    indexed = store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt", "b.txt"],
        document_languages={"a.txt": "en", "b.txt": "en"},
    )
    assert indexed["success"] is True
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None: _route(_config, operation=operation, language=language)
        if language != "fr" else None,
    )

    result = store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt"], document_languages={"a.txt": "fr"},
    )
    assert result["success"] is False
    assert result["degraded"] is True
    assert result["error_code"] == "embedding_retrieval_unavailable_index_preserved"
    assert result["index_preserved"] is True
    with closing(store._connect()) as con:
        a = con.execute("SELECT embedding FROM chunks WHERE workspace='ws' AND path='a.txt'").fetchone()[0]
        b = con.execute("SELECT embedding FROM chunks WHERE workspace='ws' AND path='b.txt'").fetchone()[0]
        fts = con.execute("SELECT text FROM chunk_fts WHERE workspace='ws' AND path='a.txt'").fetchone()[0]
    assert a != ""
    assert b != ""
    assert fts == "first document"


def test_unqualified_embedding_does_not_block_lexical_index_of_new_path(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("qualified document", encoding="utf-8")
    assert store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt"], document_languages={"a.txt": "en"},
    )["success"]
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda *_args, **_kwargs: None,
    )
    (root / "b.txt").write_text("new lexical document", encoding="utf-8")

    result = store.index_paths_step(str(root), workspace="ws", paths=["a.txt", "b.txt"])

    assert result["success"] is True
    assert result["degraded"] is True
    assert result["processed_paths"] == ["b.txt"]
    assert result["remaining_changed_paths"] == ["a.txt"]
    with closing(store._connect()) as con:
        a = con.execute(
            "SELECT embedding FROM chunks WHERE workspace='ws' AND path='a.txt'"
        ).fetchone()[0]
        b = con.execute(
            "SELECT embedding FROM chunks WHERE workspace='ws' AND path='b.txt'"
        ).fetchone()[0]
        lexical = con.execute(
            "SELECT text FROM chunk_fts WHERE workspace='ws' AND path='b.txt'"
        ).fetchone()[0]
    assert a != ""
    assert b == ""
    assert lexical == "new lexical document"


def test_qualification_requeues_lexical_document_with_known_language(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch, route=lambda *_args, **_kwargs: None)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.txt").write_text("First guide for the indexing example.", encoding="utf-8")
    (root / "unknown.txt").write_text("Document with unspecified language.", encoding="utf-8")
    result = store.index_paths_step(
        str(root), workspace="ws", paths=["guide.txt", "unknown.txt"],
        document_languages={"guide.txt": "en"},
    )
    assert result["success"] and result["retrieval_mode"] == "lexical_only"
    assert store.paths_needing_reindex(str(root), workspace="ws") == []

    monkeypatch.setattr("local_ai_hub.model_capability_matrix.current_embedding_retrieval_route", _route)
    paths = store.paths_needing_reindex(str(root), workspace="ws")
    assert paths == ["guide.txt"]
    assert store.index_paths_step(str(root), workspace="ws", paths=paths)["embedded_chunks"] == 1
    assert embedder.languages == ["en"]
    assert store.paths_needing_reindex(str(root), workspace="ws") == []


def test_project_language_requeues_unlabeled_document_for_preprocessing(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.txt").write_text("First guide for the indexing example.", encoding="utf-8")
    (root / "unknown.txt").write_text("Document with unspecified language.", encoding="utf-8")
    result = store.index_paths_step(str(root), workspace="ws", paths=["guide.txt", "unknown.txt"])
    assert result["success"] and result["embedded_chunks"] == 0

    (root / ".local-ai.toml").write_text(
        '[preprocess.document_languages]\n"guide.txt" = "en"\n', encoding="utf-8",
    )
    pending = store.paths_needing_reindex(str(root), workspace="ws")
    assert pending == ["guide.txt"]
    result = store.index_paths_step(str(root), workspace="ws", paths=pending)
    assert result["success"] and result["embedded_chunks"] == 1
    assert embedder.languages == ["en"]
    assert store.paths_needing_reindex(str(root), workspace="ws") == []


def test_explicit_index_language_overrides_project_language(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.txt").write_text("První návod k projektu.", encoding="utf-8")
    (root / ".local-ai.toml").write_text(
        '[preprocess.document_languages]\n"guide.txt" = "en"\n', encoding="utf-8",
    )

    result = store.index(str(root), workspace="ws", document_languages={"guide.txt": "cs"})
    assert result["success"] and result["embedded_chunks"] == 1
    assert embedder.languages == ["cs"]


def test_mixed_routes_with_different_digests_fail_before_index_publish(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("first", encoding="utf-8")
    (root / "b.txt").write_text("second", encoding="utf-8")

    result = store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt", "b.txt"],
        document_languages={"a.txt": "en", "b.txt": "fr"},
    )
    assert result["success"] is False
    assert result["error_code"] == "mixed_embedding_route_identity"
    assert embedder.languages == []
    with closing(store._connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM files WHERE workspace='ws'").fetchone()[0] == 0


def test_full_index_partitions_languages_and_persists_source_provenance(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("first full-index document", encoding="utf-8")
    (root / "b.txt").write_text("second full-index document", encoding="utf-8")

    result = store.index(
        str(root), workspace="ws",
        document_languages={"a.txt": "en", "b.txt": "cs"},
    )
    assert result["success"] is True, result
    assert set(embedder.languages) == {"en", "cs"}
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT language,source_hash,content_hash,route_id FROM files WHERE workspace='ws' ORDER BY path"
        ).fetchall()
    assert [row[0] for row in rows] == ["en", "cs"]
    assert all(row[1] and row[2] and row[3] for row in rows)
    assert all(row[1] != row[2] for row in rows)


def test_full_index_rejects_concurrent_language_change_before_publish(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("full index source", encoding="utf-8")
    assert store.index(str(root), workspace="ws", document_languages={"a.txt": "en"})["success"]
    original_is_current = index_module._rag_source_still_current

    def race_before_publish(*args, **kwargs):
        current = original_is_current(*args, **kwargs)
        with closing(store._connect()) as con:
            con.execute("UPDATE files SET language='cs' WHERE workspace='ws' AND path='a.txt'")
            con.commit()
        return current

    monkeypatch.setattr(index_module, "_rag_source_still_current", race_before_publish)
    result = store.index(str(root), workspace="ws", document_languages={"a.txt": "fr"})
    assert result["success"] is False
    assert result["error_code"] == "language_provenance_changed_before_publish"
    assert result["status_code"] == 409
    assert result["retryable"] is False
    assert result["terminal"] is True
    with closing(store._connect()) as con:
        assert con.execute("SELECT language FROM files WHERE workspace='ws' AND path='a.txt'").fetchone()[0] == "cs"


def test_incremental_publish_rejects_concurrent_language_provenance_change(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("first document", encoding="utf-8")
    assert store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt"], document_languages={"a.txt": "en"}
    )["success"]
    original_retry = maintenance_module.retry_busy

    def race_before_publish(fn, **kwargs):
        with closing(store._connect()) as con:
            con.execute("UPDATE files SET language='cs' WHERE workspace='ws' AND path='a.txt'")
            con.commit()
        return original_retry(fn, **kwargs)

    monkeypatch.setattr(maintenance_module, "retry_busy", race_before_publish)
    result = store.index_paths_step(
        str(root), workspace="ws", paths=["a.txt"], document_languages={"a.txt": "fr"}
    )
    assert result["success"] is False
    assert result["error_code"] == "language_provenance_changed_before_publish"
    assert result["status_code"] == 409
    assert result["retryable"] is False
    assert result["terminal"] is True
    with closing(store._connect()) as con:
        assert con.execute("SELECT language FROM files WHERE workspace='ws' AND path='a.txt'").fetchone()[0] == "cs"


def test_invalidated_directory_reappearing_as_file_preserves_index(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "a.txt"
    source.write_text("original", encoding="utf-8")
    assert store.index_paths_step(str(root), workspace="ws", paths=["a.txt"],
                                  document_languages={"a.txt": "en"})["success"]
    source.unlink()
    source.mkdir()
    original_retry = maintenance_module.retry_busy

    def race_before_publish(fn, **kwargs):
        source.rmdir()
        source.write_text("replacement", encoding="utf-8")
        return original_retry(fn, **kwargs)

    monkeypatch.setattr(maintenance_module, "retry_busy", race_before_publish)
    result = store.index_paths_step(str(root), workspace="ws", paths=[],
                                    _invalidated_sources={"a.txt": "directory"})
    assert result["error_code"] == "deleted_path_changed_before_publish"
    with closing(store._connect()) as con:
        assert con.execute("SELECT 1 FROM files WHERE workspace='ws' AND path='a.txt'").fetchone()
        assert con.execute("SELECT 1 FROM chunks WHERE workspace='ws' AND path='a.txt'").fetchone()

    monkeypatch.setattr(maintenance_module, "retry_busy", original_retry)
    source.unlink()
    source.mkdir()
    with closing(store._connect()) as con:
        con.execute("INSERT INTO project_file_owners(workspace,root,path) VALUES(?,?,?)",
                    ("ws", str(tmp_path / "other"), "a.txt"))
        con.commit()
    result = store.index_paths_step(str(root), workspace="ws", paths=[],
                                    _invalidated_sources={"a.txt": "directory"})
    assert result["error_code"] == "rag_path_ownership_conflict"
    with closing(store._connect()) as con:
        assert con.execute("SELECT 1 FROM files WHERE workspace='ws' AND path='a.txt'").fetchone()
        con.execute("DELETE FROM project_file_owners WHERE workspace=? AND root=? AND path=?",
                    ("ws", str(tmp_path / "other"), "a.txt"))
        con.commit()
    result = store.index_paths_step(str(root), workspace="ws", paths=[],
                                    _invalidated_sources={"a.txt": "directory"})
    assert result["success"], result
    with closing(store._connect()) as con:
        assert not con.execute("SELECT 1 FROM files WHERE workspace='ws' AND path='a.txt'").fetchone()


def test_policy_delete_rejects_concurrent_provenance_change(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    store.config["rag"]["extensions"] = [".bin"]
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.bin").write_text("source", encoding="utf-8")
    assert store.index_paths_step(
        str(root), workspace="ws", paths=["a.bin"], document_languages={"a.bin": "en"}
    )["success"]
    store.config["rag"]["extensions"] = [".txt"]
    original_retry = maintenance_module.retry_busy

    def race_before_publish(fn, **kwargs):
        with closing(store._connect()) as con:
            con.execute("UPDATE files SET language='cs' WHERE workspace='ws' AND path='a.bin'")
            con.commit()
        return original_retry(fn, **kwargs)

    monkeypatch.setattr(maintenance_module, "retry_busy", race_before_publish)
    result = store.index_paths_step(str(root), workspace="ws", paths=["a.bin"])
    assert result["success"] is False
    assert result["error_code"] == "deleted_path_changed_before_publish"
    with closing(store._connect()) as con:
        assert con.execute("SELECT language FROM files WHERE workspace='ws' AND path='a.bin'").fetchone()[0] == "cs"
        assert con.execute("SELECT COUNT(*) FROM chunks WHERE workspace='ws' AND path='a.bin'").fetchone()[0] > 0


def test_ingest_document_uses_explicit_language_and_invalidates_unqualified_change(tmp_path, monkeypatch):
    store, embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    with closing(store._connect()) as con:
        generation_before = store._workspace_index_generation(con, "ws")
    first = store.ingest_document(
        root=str(root), workspace="ws", title="guide", content="A document.", metadata={"language": "en"}
    )
    assert first["success"] is True
    assert embedder.languages == ["en"]
    with closing(store._connect()) as con:
        generation_after_first = store._workspace_index_generation(con, "ws")
    assert generation_after_first > generation_before
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None: _route(_config, operation=operation, language=language)
        if language != "fr" else None,
    )
    changed = store.ingest_document(
        root=str(root), workspace="ws", title="guide", content="A document.", metadata={"language": "fr"}
    )
    assert changed["success"] is True
    assert changed["language_reindex_required"] is True
    with closing(store._connect()) as con:
        assert store._workspace_index_generation(con, "ws") > generation_after_first
        assert con.execute("SELECT language FROM rag_documents WHERE workspace='ws' AND path='doc:guide'").fetchone()[0] == "fr"
        assert con.execute("SELECT embedding FROM chunks WHERE workspace='ws' AND path='doc:guide'").fetchone()[0] == ""
        assert con.execute("SELECT chunk_count FROM files WHERE workspace='ws' AND path='doc:guide'").fetchone()[0] == 1


def test_full_index_preserves_synthetic_ingested_document(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    store, _embedder = _store(tmp_path, monkeypatch)
    workspace = store.workspace_id(str(root))
    ingested = store.ingest_document(
        root=str(root), workspace=workspace, content="portable user document", title="guide",
        metadata={"language": "en"},
    )
    assert ingested["success"] is True, ingested
    with closing(store._connect()) as con:
        before = (
            tuple(con.execute(
                "SELECT language,route_id,content_hash FROM rag_documents WHERE workspace=? AND path='doc:guide'",
                (workspace,),
            ).fetchone()),
            tuple(con.execute(
                "SELECT text,embedding,embedding_space FROM chunks WHERE workspace=? AND path='doc:guide'",
                (workspace,),
            ).fetchone()),
        )

    indexed = store.index(str(root), workspace=workspace)

    assert indexed["success"] is True, indexed
    with closing(store._connect()) as con:
        after = (
            tuple(con.execute(
                "SELECT language,route_id,content_hash FROM rag_documents WHERE workspace=? AND path='doc:guide'",
                (workspace,),
            ).fetchone()),
            tuple(con.execute(
                "SELECT text,embedding,embedding_space FROM chunks WHERE workspace=? AND path='doc:guide'",
                (workspace,),
            ).fetchone()),
        )
    assert after == before


def test_lexical_only_path_can_be_enriched_after_explicit_language_arrives(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "guide.txt"
    source.write_text("same source text", encoding="utf-8")
    store, embedder = _store(tmp_path, monkeypatch, route=lambda *_args, **_kwargs: None)
    workspace = store.workspace_id(str(root))

    lexical = store.index_paths_step(str(root), workspace=workspace, paths=["guide.txt"])

    assert lexical["success"] is True and lexical["degraded"] is True, lexical
    assert store.indexed_paths(workspace=workspace, paths=["guide.txt"]) == set()
    assert store.indexed_lexical_paths(workspace=workspace, paths=["guide.txt"]) == {"guide.txt"}
    lexical_search = store.search(
        "same source text", workspace=workspace, use_reranker=False, lexical_only=True,
    )
    assert any(item["path"] == "guide.txt" for item in lexical_search["results"])
    source_before = source.read_bytes()
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route", _route
    )

    semantic = store.index_paths_step(
        str(root), workspace=workspace, paths=["guide.txt"],
        document_languages={"guide.txt": "en"},
    )

    assert semantic["success"] is True, semantic
    assert source.read_bytes() == source_before
    assert store.indexed_paths(workspace=workspace, paths=["guide.txt"]) == {"guide.txt"}
    assert store.indexed_lexical_paths(workspace=workspace, paths=["guide.txt"]) == set()
    assert embedder.languages == ["en"]


def test_lexical_path_with_language_but_no_route_id_reactivates_when_route_appears(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES('ws','guide.txt',1,12,'cache','source','en',NULL,1)"
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('ws','guide.txt',0,'chunk-hash','lexical text','','')"
        )
        con.commit()

    assert store.indexed_lexical_paths(workspace="ws", paths=["guide.txt"]) == set()


@pytest.mark.parametrize("route_available", [False, True])
def test_zero_chunk_lexical_file_is_distinct_from_lost_chunks(tmp_path, monkeypatch, route_available):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "blank.txt").write_text("   \n", encoding="utf-8")
    store, _embedder = _store(
        tmp_path, monkeypatch,
        route=_route if route_available else (lambda *_args, **_kwargs: None),
    )
    workspace = store.workspace_id(str(root))

    indexed = store.index_paths_step(
        str(root), workspace=workspace, paths=["blank.txt"],
        document_languages={"blank.txt": "en"} if route_available else None,
    )

    assert indexed["success"] is True, indexed
    with closing(store._connect()) as con:
        assert con.execute(
            "SELECT chunk_count FROM files WHERE workspace=? AND path='blank.txt'", (workspace,)
        ).fetchone()[0] == 0
    assert store.indexed_lexical_paths(workspace=workspace, paths=["blank.txt"]) == {"blank.txt"}
    with closing(store._connect()) as con:
        con.execute(
            "UPDATE files SET chunk_count=1 WHERE workspace=? AND path='blank.txt'", (workspace,)
        )
        con.commit()
    assert store.indexed_lexical_paths(workspace=workspace, paths=["blank.txt"]) == set()


def test_incremental_index_step_accepts_explicit_language_map(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.txt").write_text("incremental language route", encoding="utf-8")
    store, embedder = _store(tmp_path, monkeypatch)
    workspace = store.workspace_id(str(root))

    result = store.index_step(
        str(root), workspace=workspace, max_files=1,
        document_languages={"guide.txt": "en"},
    )

    assert result["success"] is True, result
    assert store.indexed_paths(workspace=workspace, paths=["guide.txt"]) == {"guide.txt"}
    assert embedder.languages == ["en"]


def test_document_route_filter_supports_4096_pairs_without_sql_expression_growth(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    pairs = tuple((f"lang-{index}", f"route-{index}") for index in range(4096))
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES('ws','target.txt',1,1,'cache','source',?, ?,1)", pairs[-1]
        )
        predicate = store._document_route_sql(con, "f", pairs)
        matched = con.execute(
            f"SELECT COUNT(*) FROM files f WHERE f.workspace=? AND {predicate}", ("ws",)
        ).fetchone()[0]
        assert matched == 1


def test_search_fails_closed_when_document_route_pairs_exceed_supported_bound(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kwargs: (
            {"purpose": f"embedding_{operation}", "language": language,
             "model": "embedder-v1", "backend": "sentence-transformers",
             "device": "cpu", "model_digest": _digest(language)}
            if language == "en" else None
        ),
    )
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES('ws',?,1,1,'cache','source',?,?,1)",
            [(f"doc-{index}.txt", f"lang-{index}", f"route-{index}") for index in range(4097)],
        )
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('ws',?,0,'chunk-hash','candidate','[1,0]',?)",
            [(f"doc-{index}.txt", f"space:{_digest('en')}") for index in range(4097)],
        )
        con.commit()

    result = store.search(
        "needle", workspace="ws", use_reranker=False, semantic_only=True,
        language="en",
    )

    assert result["success"] is False
    assert result["degraded"] is True
    assert result["fallback"] == "document_embedding_identity_mismatch"
    assert result["results"] == []


def test_search_populates_document_route_relation_once_across_keyset_batches(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    route = {
        "purpose": "embedding_document", "language": "en", "model": "embedder-v1",
        "backend": "sentence-transformers", "device": "cpu", "model_digest": _digest("en"),
    }
    store._embedding_retrieval_route = lambda operation, *, language=None: (
        {**route, "purpose": f"embedding_{operation}"} if language == "en" else None
    )
    workspace = "multi-batch"
    route_id = store._document_route_id(route)
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES(?,?,1,1,'cache','source','en',?,1)",
            [(workspace, f"doc-{index:03}.txt", route_id) for index in range(65)],
        )
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,0,?,'candidate','[1,0]',?)",
            [(workspace, f"doc-{index:03}.txt", f"hash-{index}", f"space:{_digest('en')}")
             for index in range(65)],
        )
        con.commit()
    store.config.setdefault("rag", {})["search_batch_size"] = 32
    original = store._document_route_sql
    populate_count = 0

    def count_population(con, alias, pairs, **kwargs):
        nonlocal populate_count
        populate_count += 1
        return original(con, alias, pairs, **kwargs)

    store._document_route_sql = count_population
    result = store._search_uncached(
        "candidate", workspace, top_k=8, use_reranker=False,
        semantic_only=True, embedding_language="en",
    )

    assert result["success"] is True, result
    assert len(result["results"]) == 8
    assert populate_count == 1


def test_document_route_qualification_checks_each_language_once(tmp_path, monkeypatch):
    calls = []

    def route(_config, *, operation, language=None, **_kwargs):
        calls.append((operation, language))
        if operation != "document" or language != "en":
            return None
        return {"language": language, "model": "embedder-v1", "backend": "sentence-transformers",
                "device": "cpu", "model_digest": _digest(language)}

    store, _embedder = _store(tmp_path, monkeypatch, route=route)
    valid_route = store._embedding_retrieval_route("document", language="en")
    valid_id = store._document_route_id(valid_route)
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES('ws',?,1,1,'cache','source','en',?,1)",
            [("valid.txt", valid_id), ("stale.txt", "stale-route-id")],
        )
        con.commit()
    calls.clear()

    pairs, _identity, has_rows = store._qualified_document_routes_for_query("ws", valid_route)

    assert has_rows is True
    assert pairs == (("en", valid_id),)
    assert calls == [("document", "en")]


@pytest.mark.parametrize("budget", ["cancel", "deadline"])
def test_document_route_discovery_honors_cancel_and_deadline(tmp_path, monkeypatch, budget):
    store, _embedder = _store(tmp_path, monkeypatch)
    if budget == "cancel":
        event = threading.Event()
        event.set()
        kwargs = {"cancel_event": event}
    else:
        kwargs = {"deadline": time.perf_counter() - 1}

    with pytest.raises(TimeoutError):
        store._qualified_document_routes_for_query(
            "workspace", {"language": "en", "model": "model", "backend": "backend",
                          "device": "cpu", "model_digest": _digest("en")},
            **kwargs,
        )


def test_document_route_discovery_cleans_progress_handler_after_sqlite_interrupt(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES('ws',?,1,1,'cache','source',?,?,1)",
            [(f"doc-{index}.txt", f"lang-{index}", f"route-{index}") for index in range(4097)],
        )
        con.commit()
    event = threading.Event()
    original_limit_check = retrieval_module._search_limit_reached
    monkeypatch.setattr(
        retrieval_module, "_search_limit_reached",
        lambda deadline, cancel_event: event.is_set() or original_limit_check(deadline, cancel_event),
    )
    inner = store._connect()
    handler_calls = []

    class TrackedConnection:
        def set_progress_handler(self, callback, operations):
            handler_calls.append(operations)
            if callback is not None:
                event.set()
            return inner.set_progress_handler(callback, operations)

        def close(self):
            inner.close()

        def __getattr__(self, name):
            return getattr(inner, name)

    monkeypatch.setattr(store, "_connect", lambda: TrackedConnection())

    with pytest.raises(TimeoutError):
        store._qualified_document_routes_for_query(
            "ws", {"language": "en", "model": "model", "backend": "backend",
                  "device": "cpu", "model_digest": _digest("en")},
        )

    assert handler_calls == [1000, 0]


def test_centroid_build_stops_when_cancelled_during_sampling(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    route = _route({}, operation="document", language="en")
    route_id = store._document_route_id(route)
    workspace = "centroid-cancel"
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES(?, 'doc.txt',1,1,'cache','source','en',?,80)",
            (workspace, route_id),
        )
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?, 'doc.txt', ?, ?, 'text', '[1,0]', ?)",
            [(workspace, index, f"hash-{index}", f"space:{_digest('en')}") for index in range(80)],
        )
        con.commit()
        generation = store._workspace_index_generation(con, workspace)
    event = threading.Event()
    decode = retrieval_module._decode_centroid_vector
    decoded = 0

    def cancel_after_first(raw, dimension, np):
        nonlocal decoded
        decoded += 1
        result = decode(raw, dimension, np)
        if decoded == 1:
            event.set()
        return result

    monkeypatch.setattr(retrieval_module, "_decode_centroid_vector", cancel_after_first)

    with pytest.raises(TimeoutError):
        store._build_centroid_index(
            workspace, f"space:{_digest('en')}", 2, generation, 80,
            (("en", route_id),), cancel_event=event,
        )


def test_indexed_paths_rejects_old_language_route_even_when_space_is_shared(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    old_route = {**_route(None, operation="document", language="en"), "model_digest": _digest("en")}
    current_route = {**_route(None, operation="document", language="fr"), "model_digest": _digest("en")}
    old_route_id = store._document_route_id(old_route)
    current_route_id = store._document_route_id(current_route)
    assert old_route_id != current_route_id
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None, **_kw: (
            current_route if operation == "document" and language == "fr" else None
        ),
    )
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES('route-change','guide.txt',1,10,'whole-file-cache','source','fr',?,1)", (old_route_id,)
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES('route-change','guide.txt',0,'chunk-content','old vector','[1,0]','shared-space')"
        )
        con.commit()

    assert store.indexed_paths(workspace="route-change", paths=["guide.txt"]) == set()

    with closing(store._connect()) as con:
        con.execute(
            "UPDATE files SET route_id=? WHERE workspace='route-change' AND path='guide.txt'",
            (current_route_id,),
        )
        con.commit()
    assert store.indexed_paths(workspace="route-change", paths=["guide.txt"]) == {"guide.txt"}


def test_document_publish_rejects_concurrent_same_language_content_change(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    assert store.ingest_document(
        root=str(root), workspace="ws", title="guide", content="A document.", metadata={"language": "en"}
    )["success"]
    original_retry = workspaces_module.retry_busy

    def race_before_publish(fn, **kwargs):
        with closing(store._connect()) as con:
            con.execute("UPDATE rag_documents SET content_hash='newer-concurrent-content' WHERE workspace='ws' AND path='doc:guide'")
            con.commit()
        return original_retry(fn, **kwargs)

    monkeypatch.setattr(workspaces_module, "retry_busy", race_before_publish)
    result = store.ingest_document(
        root=str(root), workspace="ws", title="guide", content="Changed document.", metadata={"language": "fr"}
    )
    assert result["success"] is False
    assert result["error_code"] == "language_provenance_changed_before_publish"
    assert result["status_code"] == 409
    assert result["retryable"] is False
    assert result["terminal"] is True
    with closing(store._connect()) as con:
        assert con.execute("SELECT content_hash FROM rag_documents WHERE workspace='ws' AND path='doc:guide'").fetchone()[0] == "newer-concurrent-content"


def test_document_publish_failure_is_sanitized_and_remains_terminal(tmp_path, monkeypatch):
    from local_ai_hub.http_server import _api_result_http_response

    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()

    def fail(_operation, **_kwargs):
        raise RuntimeError("C:\\private\\project\\secret.sqlite")

    monkeypatch.setattr(workspaces_module, "retry_busy", fail)
    result = store.ingest_document(
        root=str(root), workspace="ws", title="guide", content="A document.", metadata={"language": "en"}
    )

    assert result["success"] is False
    assert result["error_code"] == "ingest_publish_failed"
    assert result["status_code"] == 500
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert result["failure_kind"] == "RuntimeError"
    assert "detail" not in result
    assert "secret.sqlite" not in str(result)
    assert _api_result_http_response(result)[0] == 500


@pytest.mark.parametrize("failure", ["exception", "partial", "identity"])
def test_document_embedding_failure_publishes_lexical_replacement_without_stale_vectors(tmp_path, monkeypatch, failure):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    assert store.ingest_document(
        root=str(root), workspace="ws", title="guide", content="Original document.", metadata={"language": "en"}
    )["success"]
    with closing(store._connect()) as con:
        old_rows = con.execute(
            "SELECT chunk_no,content_hash,text,embedding,embedding_space FROM chunks WHERE workspace='ws' AND path='doc:guide' ORDER BY chunk_no"
        ).fetchall()
        old_hash = con.execute(
            "SELECT content_hash FROM rag_documents WHERE workspace='ws' AND path='doc:guide'"
        ).fetchone()[0]

    def failed_embed(texts, **_kwargs):
        if failure == "exception":
            raise RuntimeError("failed")
        result = {
            "success": True, "model": "embedder-v1", "backend": "sentence-transformers",
            "device": "cpu", "model_digest": _digest("en"), "embedding_space_id": f"space:{_digest('en')}",
            "embeddings": [[1.0, 0.0] for _ in texts],
        }
        if failure == "partial":
            result["embeddings"] = []
        elif failure == "identity":
            result["model_digest"] = "0" * 64
        return result

    monkeypatch.setattr(store.services, "embed", failed_embed)
    result = store.ingest_document(
        root=str(root), workspace="ws", title="guide", content="Replacement document.", metadata={"language": "en"}
    )
    expected_fallback = {
        "exception": "document_embedding_failed",
        "partial": "embedding_count_mismatch",
        "identity": "embedding_route_identity_changed",
    }
    assert result["success"] is True
    assert result["degraded"] is True
    assert result["embedded"] is False
    assert result["retrieval_mode"] == "lexical_only"
    assert result["fallback"] == expected_fallback[failure]
    with closing(store._connect()) as con:
        new_rows = con.execute(
            "SELECT chunk_no,content_hash,text,embedding,embedding_space FROM chunks WHERE workspace='ws' AND path='doc:guide' ORDER BY chunk_no"
        ).fetchall()
        new_hash = con.execute(
            "SELECT content_hash FROM rag_documents WHERE workspace='ws' AND path='doc:guide'"
        ).fetchone()[0]
    assert new_rows
    assert all("Replacement document." in row[2] for row in new_rows)
    assert all(row[3] in (None, "", b"") and row[4] in (None, "") for row in new_rows)
    assert new_hash != old_hash
    assert new_rows != old_rows


def test_incomplete_document_vectors_are_reported_after_embedding_failure(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    content = "A sufficiently long document. " * 120
    arguments = dict(root=str(root), workspace="ws", title="guide", content=content, metadata={"language": "en"})
    assert store.ingest_document(**arguments)["success"]
    with closing(store._connect()) as con:
        count = con.execute("SELECT COUNT(*) FROM chunks WHERE workspace='ws' AND path='doc:guide'").fetchone()[0]
        assert count > 1
        con.execute("DELETE FROM chunks WHERE workspace='ws' AND path='doc:guide' AND chunk_no=1")
        con.commit()

    def fail_embed(*_args, **_kwargs):
        raise RuntimeError("unavailable")

    monkeypatch.setattr(store.services, "embed", fail_embed)
    result = store.ingest_document(**arguments)
    assert result["index_preserved"] and result["degraded"]
    assert result["index_complete"] is False
    assert result["recovery_action"] == "retry_document_ingestion"
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT embedding,embedding_space FROM chunks WHERE workspace='ws' AND path='doc:guide'"
        ).fetchall()
    assert len(rows) == count - 1
    assert all(row[0] and row[1] for row in rows)


def test_document_route_without_service_publishes_lexically(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    store.services = None
    root = tmp_path / "repo"
    root.mkdir()
    result = store.ingest_document(
        root=str(root), workspace="ws", title="guide", content="A document.", metadata={"language": "en"}
    )
    assert result["success"] is True
    assert result["degraded"] is True
    assert result["embedded"] is False
    assert result["fallback"] == "embedding_backend_unavailable"
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT text,embedding,embedding_space FROM chunks WHERE workspace='ws'"
        ).fetchall()
    assert rows
    assert all("A document." in row[0] for row in rows)
    assert all(row[1] in (None, "", b"") and row[2] in (None, "") for row in rows)


def test_legacy_files_schema_migrates_and_reopens(tmp_path, monkeypatch):
    config = {
        "server": {"state_dir": str(tmp_path / "probe")},
        "rag": {}, "models": {},
    }
    probe = RAGStore(config)
    fingerprint = probe.index_fingerprint
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    db_path = legacy_dir / "rag.sqlite3"
    with closing(sqlite3.connect(db_path)) as con:
        con.executescript(
            "CREATE TABLE chunks(workspace TEXT NOT NULL,path TEXT NOT NULL,chunk_no INTEGER NOT NULL,content_hash TEXT NOT NULL,text TEXT NOT NULL,embedding TEXT NOT NULL,embedding_space TEXT NOT NULL DEFAULT '',PRIMARY KEY(workspace,path,chunk_no));"
            "CREATE TABLE files(workspace TEXT NOT NULL,path TEXT NOT NULL,mtime_ns INTEGER NOT NULL,size INTEGER NOT NULL,content_hash TEXT NOT NULL,PRIMARY KEY(workspace,path));"
            "CREATE TABLE project_file_owners(workspace TEXT NOT NULL,root TEXT NOT NULL,path TEXT NOT NULL,PRIMARY KEY(workspace,root,path));"
            "CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);"
        )
        con.execute("INSERT INTO rag_meta(key,value) VALUES('index_fingerprint',?)", (fingerprint,))
        con.execute("INSERT INTO files VALUES('ws','a.txt',1,3,'rawhash')")
        con.commit()
    legacy_config = {**config, "server": {"state_dir": str(legacy_dir)}}
    RAGStore(legacy_config)
    second = RAGStore(legacy_config)
    with closing(second._connect()) as con:
        columns = {row[1] for row in con.execute("PRAGMA table_info(files)")}
        assert {"source_hash", "language", "route_id", "chunk_count"} <= columns
        assert con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_files_document_route'"
        ).fetchone()
        assert con.execute("SELECT source_hash,language,route_id FROM files WHERE path='a.txt'").fetchone() == ("rawhash", None, None)
        assert con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='rag_documents'").fetchone()


def test_observed_query_keeps_revision_when_matching_indexed_routes(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    document_route = {"language": "en", "model": "embedder-v1",
                      "backend": "sentence-transformers", "device": "cpu",
                      "model_digest": None, "model_revision": "a" * 40}
    route_id = store._document_route_id(document_route)
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES('ws','valid.txt',1,1,'cache','source','en',?,1)", (route_id,)
        )
        con.commit()
    observed = store._observed_query_embedding_route({"success": True, **document_route})
    pairs, _identity, has_rows = store._qualified_document_routes_for_query("ws", observed)
    assert has_rows
    assert pairs == (("en", route_id),)


def test_cold_embedder_does_not_replace_existing_route_without_runtime_identity(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.txt").write_text("A searchable guide.", encoding="utf-8")
    assert store.index_paths_step(
        str(root), workspace="ws", paths=["guide.txt"], document_languages={"guide.txt": "en"},
    )["embedded_chunks"] == 1

    def changed_route(config, **kwargs):
        route = _route(config, **kwargs)
        return {**route, "model_digest": "c" * 64} if route else None

    monkeypatch.setattr("local_ai_hub.model_capability_matrix.current_embedding_retrieval_route", changed_route)
    assert store.paths_needing_reindex(str(root), workspace="ws") == []
    monkeypatch.setattr(store, "_embedding_space_cache_identity_known", lambda: True)
    assert store.paths_needing_reindex(str(root), workspace="ws") == ["guide.txt"]


def test_lexical_fallback_survives_embedding_route_change(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    route = {"model": "embedder-v1", "backend": "sentence-transformers", "device": "cpu"}
    state = {"route": route}
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_a, **_kw: state["route"])
    monkeypatch.setattr(store, "_qualified_document_routes_for_query", lambda *_a, **_kw: ((), "none", False))

    def search(*_args, **_kwargs):
        state["route"] = None
        return {"success": True, "results": [{"path": "a.txt", "text": "needle"}],
                "retrieval_mode": "lexical_fallback", "degraded": True, "fallback": "embedding_backend"}

    monkeypatch.setattr(store, "_search_uncached", search)
    result = store.search("needle", workspace="ws", use_reranker=False)
    assert result["results"][0]["text"] == "needle"
    assert result["retrieval_mode"] == "lexical_fallback"
    assert result.get("reindex_required") is not True


def test_changed_embedding_route_does_not_schedule_stale_reindex(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    route = {"model": "embedder-v1", "backend": "sentence-transformers", "device": "cpu"}
    state = {"route": route}
    scheduled = []
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_a, **_kw: state["route"])
    monkeypatch.setattr(store, "_qualified_document_routes_for_query", lambda *_a, **_kw: ((), "none", False))
    monkeypatch.setattr(store, "_request_workspace_reindex", lambda *args: scheduled.append(args))

    def search(*_args, **_kwargs):
        state["route"] = {"model": "embedder-v2"}
        return {"success": True, "results": [], "degraded": True, "fallback": "embedding_space_mismatch",
                "reindex_required": True, "embedding_space_id": "old-space"}

    monkeypatch.setattr(store, "_search_uncached", search)
    result = store.search("needle", workspace="ws", use_reranker=False)
    assert result["degraded"]
    assert scheduled == []
    assert result.get("reindex_scheduled") is not True
    assert result.get("reindex_required") is not True


def test_lexical_fallback_keeps_matches_without_scheduling_obsolete_target(tmp_path, monkeypatch):
    store, _embedder = _store(tmp_path, monkeypatch)
    state = {"route": {"model": "v1"}}
    scheduled = []
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_a, **_kw: state["route"])
    monkeypatch.setattr(store, "_qualified_document_routes_for_query", lambda *_a, **_kw: ((), "none", False))
    monkeypatch.setattr(store, "_request_workspace_reindex", lambda *args: scheduled.append(args))

    def search(*_args, **_kwargs):
        state["route"] = {"model": "v2"}
        return {"success": True, "results": [{"path": "a.txt", "text": "needle"}],
                "retrieval_mode": "lexical_fallback", "degraded": True,
                "fallback": "embedding_space_mismatch", "reindex_required": True,
                "embedding_space_id": "old-space"}

    monkeypatch.setattr(store, "_search_uncached", search)
    result = store.search("needle", workspace="ws", use_reranker=False)
    assert result["results"][0]["text"] == "needle"
    assert scheduled == []
    assert result.get("reindex_required") is not True
