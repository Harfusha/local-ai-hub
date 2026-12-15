from __future__ import annotations

from contextlib import closing
import hashlib

import pytest

from local_ai_hub.cache import stable_hash
from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_document_migration import migrate_document_batch
from local_ai_hub import model_capability_matrix


MODEL = "fixture/embedding-model"
REVISION = "1" * 40
TARGET_REVISION = "2" * 40


def _space(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class _EmbeddingService:
    def __init__(self, space: str) -> None:
        self.space_id = space
        self.response_space_id = space
        self.revision = REVISION
        self.calls: list[dict[str, object]] = []
        self.before_return = None

    def embed(self, texts, **kwargs):
        self.calls.append({"texts": list(texts), **kwargs})
        result = {
            "success": True,
            "model": MODEL,
            "backend": "sentence-transformers",
            "device": "cpu",
            "model_digest": None,
            "model_revision": self.revision,
            "embedding_space_id": self.response_space_id,
            "embedding_dimension": 3,
            "normalized": True,
            "embeddings": [[0.25, 0.5, 0.75] for _ in texts],
        }
        if self.before_return is not None:
            self.before_return(list(texts))
        return result


def _store(tmp_path, monkeypatch):
    old_space = _space("old-runtime")
    target_space = _space("new-runtime")
    service = _EmbeddingService(old_space)
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": MODEL, "embedding_dimension": 3},
        "features": {"rag": True, "local_models": True},
        "rag": {"dedup_near_duplicates": False},
    }

    def route(_config, *, operation, language=None):
        return {
            "operation": operation,
            "language": language,
            "model": MODEL,
            "backend": "sentence-transformers",
            "device": "cpu",
            "model_revision": service.revision,
        }

    monkeypatch.setattr(model_capability_matrix, "current_embedding_retrieval_route", route)
    store = RAGStore(config, services=service)
    root = tmp_path / "repository"
    root.mkdir()
    workspace = store.workspace_id(str(root.resolve()))
    return store, service, root, workspace, old_space, target_space


def _ingest(store, root, workspace, *, title, language, content):
    result = store.ingest_document(
        root=str(root.resolve()),
        workspace=workspace,
        title=title,
        content=content,
        metadata={"language": language},
    )
    assert result.get("success") is True, result
    assert result.get("embedded") is True, result
    return result


def _request_target(store, service, workspace, target):
    service.space_id = target
    service.response_space_id = target
    service.revision = TARGET_REVISION
    store._request_workspace_reindex(workspace, target)


def _document_vectors(store, workspace, title):
    with closing(store._connect()) as con:
        return con.execute(
            "SELECT chunk_no,text,embedding,embedding_space FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no",
            (workspace, f"doc:{title}"),
        ).fetchall()


def test_real_rag_store_migrates_document_vectors_in_bounded_language_batches(tmp_path, monkeypatch):
    import local_ai_hub.rag_document_migration as migration

    monkeypatch.setattr(migration, "_INDEX_EMBED_BATCH_SIZE", 2)
    store, service, root, workspace, old_space, target_space = _store(tmp_path, monkeypatch)
    _ingest(
        store, root, workspace, title="German source", language="de",
        content="g " * 1400,
    )
    _ingest(
        store, root, workspace, title="English source", language="en",
        content="This is a short English source for migration.",
    )
    service.calls.clear()
    _request_target(store, service, workspace, target_space)

    assert migrate_document_batch(store, workspace) is True
    german_after_first = _document_vectors(store, workspace, "German source")
    assert len(german_after_first) > 2
    assert sum(row[3] == target_space for row in german_after_first) == 2
    assert all(row[3] == old_space for row in _document_vectors(store, workspace, "English source"))
    with closing(store._connect()) as con:
        assert store._stored_workspace_reindex_target(con, workspace) == target_space
        old_route = store._document_route_id({
            "language": "de", "model": MODEL, "backend": "sentence-transformers",
            "device": "cpu", "model_revision": REVISION,
        })
        document_route = con.execute(
            "SELECT route_id FROM rag_documents WHERE workspace=? AND path=?",
            (workspace, "doc:German source"),
        ).fetchone()
        assert document_route[0] == old_route, "partial batches must not relabel a document route"

    while migrate_document_batch(store, workspace):
        pass

    all_calls = service.calls
    assert all(call["background"] is True for call in all_calls)
    assert all(call["_embedding_operation"] == "document" for call in all_calls)
    assert all(len(call["texts"]) <= 2 for call in all_calls)
    assert [call["language"] for call in all_calls] == ["de", "de", "en"]
    for title in ("German source", "English source"):
        rows = _document_vectors(store, workspace, title)
        assert rows and all(row[2] and row[3] == target_space for row in rows)
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == target_space
        assert store._stored_workspace_reindex_target(con, workspace) is None
        target_route = store._document_route_id({
            "language": "de", "model": MODEL, "backend": "sentence-transformers",
            "device": "cpu", "model_revision": TARGET_REVISION,
        })
        document_route = con.execute(
            "SELECT route_id FROM rag_documents WHERE workspace=? AND path=?",
            (workspace, "doc:German source"),
        ).fetchone()
        assert document_route[0] == target_route


def test_document_migration_rejects_an_embedding_from_the_wrong_space(tmp_path, monkeypatch):
    store, service, root, workspace, old_space, target_space = _store(tmp_path, monkeypatch)
    _ingest(
        store, root, workspace, title="Wrong space", language="en",
        content="A document whose runtime response uses the wrong vector space.",
    )
    _request_target(store, service, workspace, target_space)
    service.response_space_id = _space("unexpected-runtime")

    assert migrate_document_batch(store, workspace) is False
    rows = _document_vectors(store, workspace, "Wrong space")
    assert rows and all(row[3] == old_space for row in rows)
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == old_space
        assert store._stored_workspace_reindex_target(con, workspace) == target_space


def test_document_migration_compare_and_swap_skips_changed_source(tmp_path, monkeypatch):
    store, service, root, workspace, old_space, target_space = _store(tmp_path, monkeypatch)
    _ingest(
        store, root, workspace, title="Changed source", language="en",
        content="Original content before concurrent document replacement.",
    )
    _request_target(store, service, workspace, target_space)

    def change_document(_texts):
        new_text = "Replacement content changed while the provider was working."
        new_hash = hashlib.sha1(new_text.encode("utf-8"), usedforsecurity=False).hexdigest()
        old_route = store._document_route_id(store._embedding_retrieval_route("document", language="en"))
        source_hash = hashlib.sha1(b"replacement document hash", usedforsecurity=False).hexdigest()
        # Preserve the route/content relationship while changing all captured
        # document and chunk provenance between read and compare-and-swap.
        document_hash = source_hash
        file_hash = stable_hash({
            "content_hash": document_hash,
            "language": "en",
            "route_id": old_route,
        })
        with closing(store._connect()) as con:
            con.execute(
                "UPDATE rag_documents SET content_hash=? WHERE workspace=? AND path=?",
                (document_hash, workspace, "doc:Changed source"),
            )
            con.execute(
                "UPDATE files SET source_hash=?,content_hash=? WHERE workspace=? AND path=?",
                (document_hash, file_hash, workspace, "doc:Changed source"),
            )
            con.execute(
                "UPDATE chunks SET text=?,content_hash=? WHERE workspace=? AND path=? AND chunk_no=0",
                (new_text, new_hash, workspace, "doc:Changed source"),
            )
            con.commit()

    service.before_return = change_document

    assert migrate_document_batch(store, workspace) is False
    rows = _document_vectors(store, workspace, "Changed source")
    assert len(rows) == 1 and rows[0][1] == "Replacement content changed while the provider was working."
    assert rows[0][3] == old_space
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == old_space
        assert store._stored_workspace_reindex_target(con, workspace) == target_space
