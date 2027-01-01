"""Bounded migration of standalone RAG document embeddings."""

from __future__ import annotations

from contextlib import closing
import re
import sqlite3
from typing import Any, Callable

from .cache import stable_hash
from .nomic_contract import is_nomic_v2_moe_model
from .rag_chunking import _fragment_hash, _serialize_embedding
from .rag_constants import _INDEX_EMBED_BATCH_SIZE
from .sqlite_support import write_transaction


_VALID_SPACE = re.compile(r"[0-9a-f]{64}")
_EMPTY_VECTOR_SQL = """embedding IS NOT NULL AND length(embedding)>0
    AND NOT (typeof(embedding)='text' AND trim(embedding)='[]')
    AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')"""


def _yield_requested(should_yield: Callable[[], bool] | None) -> bool:
    if not callable(should_yield):
        return False
    try:
        return bool(should_yield())
    except Exception:
        return True


def _pending_target(store: Any, workspace: str) -> str | None:
    with closing(store._connect()) as con:
        target = store._stored_workspace_reindex_target(con, workspace)
    if not isinstance(target, str) or _VALID_SPACE.fullmatch(target) is None:
        return None
    return target


def _stale_document_rows(
    con: sqlite3.Connection, workspace: str, target: str, limit: int,
) -> list[tuple[Any, ...]]:
    rows = con.execute(
        f"""SELECT d.path,d.language,d.route_id,d.content_hash,
                   f.route_id,f.content_hash,f.source_hash,f.language,f.chunk_count,
                   c.chunk_no,c.content_hash,c.text,c.embedding,c.embedding_space
            FROM rag_documents d
            JOIN files f ON f.workspace=d.workspace AND f.path=d.path
            JOIN chunks c ON c.workspace=d.workspace AND c.path=d.path
            WHERE d.workspace=? AND d.path LIKE 'doc:%'
              AND d.language IS NOT NULL AND trim(d.language)<>''
              AND NOT EXISTS (SELECT 1 FROM project_file_owners p
                              WHERE p.workspace=d.workspace AND p.path=d.path)
              AND d.route_id IS NOT NULL AND trim(d.route_id)<>''
              AND d.content_hash IS NOT NULL AND trim(d.content_hash)<>''
              AND f.language IS d.language AND f.route_id IS d.route_id
              AND f.source_hash IS d.content_hash
              AND c.text IS NOT NULL AND length(c.text)>0
              AND {_EMPTY_VECTOR_SQL}
              AND COALESCE(c.embedding_space,'')<>?
            ORDER BY d.language,d.path,c.chunk_no LIMIT ?""",
        (workspace, target, limit),
    ).fetchall()
    return [row for row in rows if row[1] == rows[0][1]]


def _complete_standalone(
    con: sqlite3.Connection, workspace: str, path: str, expected: int,
) -> bool:
    # The primary key guarantees distinct ordinals. Check siblings outside this
    # batch as well, or a gap/empty vector can look like a completed migration.
    row = con.execute(
        f"""SELECT count(*),min(chunk_no),max(chunk_no),
                   count(CASE WHEN typeof(chunk_no)='integer' AND length(text)>0
                              AND {_EMPTY_VECTOR_SQL} THEN 1 END)
            FROM chunks WHERE workspace=? AND path=?
              AND NOT EXISTS (SELECT 1 FROM project_file_owners WHERE workspace=? AND path=?)""",
        (workspace, path, workspace, path),
    ).fetchone()
    return type(expected) is int and expected > 0 and tuple(row) == (expected, 0, expected - 1, expected)


def migrate_document_batch(
    store: Any,
    workspace: str,
    *,
    should_yield: Callable[[], bool] | None = None,
) -> bool:
    """Re-embed at most one language-scoped batch of stale standalone documents.

    The embedding service runs before the write transaction. Publication uses a
    compare-and-swap over document, file, and chunk provenance so concurrent
    edits leave the current rows untouched.
    """
    if not isinstance(workspace, str) or not workspace.strip() or _yield_requested(should_yield):
        return False
    # Nomic needs the original submission and its own tokenizer/namespace.
    # Persisted legacy fragments cannot establish that source identity.
    if store._nomic_index_selected():
        return False
    target = _pending_target(store, workspace)
    if target is None:
        return False

    with closing(store._connect()) as con:
        rows = _stale_document_rows(con, workspace, target, max(1, int(_INDEX_EMBED_BATCH_SIZE)))
        if not rows:
            return False
        documents = {str(row[0]): row[:9] for row in rows}
        if not all(_complete_standalone(con, workspace, path, snapshot[8])
                   for path, snapshot in documents.items()):
            return False
    language = str(rows[0][1])
    for row in rows:
        if (
            _fragment_hash(str(row[11])) != row[10]
            or row[5] != stable_hash({
                "content_hash": row[3], "language": row[1], "route_id": row[2],
            })
        ):
            return False

    resolved_language, route = store._embedding_document_route(language)
    if (resolved_language != language or not isinstance(route, dict)
            or route.get("candidate_only") is True or is_nomic_v2_moe_model(route.get("model"))):
        return False
    route_id = store._document_route_id(route)
    if not isinstance(route_id, str) or not route_id:
        return False
    if _yield_requested(should_yield):
        return False

    try:
        result = store.services.embed(
            [str(row[11]) for row in rows],
            priority=1,
            query=False,
            background=True,
            _embedding_operation="document",
            language=language,
        )
    except Exception:
        return False
    if not isinstance(result, dict) or result.get("success") is not True:
        return False
    if not store._embedding_route_matches(route, result):
        return False
    if result.get("embedding_space_id") != target or store._embedding_space_id(result) != target:
        return False
    vectors = result.get("embeddings")
    if not isinstance(vectors, (list, tuple)) or len(vectors) != len(rows):
        return False
    dimension = result.get("embedding_dimension")
    configured = store.config.get("models", {}).get("embedding_dimension")
    if (type(dimension) is not int or dimension <= 0
            or (configured is not None and (type(configured) is not int or dimension != configured))
            or any(not isinstance(vector, (list, tuple)) or len(vector) != dimension for vector in vectors)):
        return False
    serialized = [_serialize_embedding(vector) for vector in vectors]
    if any(value is None for value in serialized) or _yield_requested(should_yield):
        return False

    with store._get_workspace_lock(workspace), closing(store._connect()) as con:
        if store._nomic_index_selected() or _yield_requested(should_yield):
            return False
        current_language, current_route = store._embedding_document_route(language)
        if (current_language != language or store._document_route_id(current_route) != route_id
                or not store._embedding_route_matches(current_route, result)):
            return False
        with write_transaction(
            con, max_duration_seconds=5.0,
            rollback_label="RAG document embedding migration",
        ):
            if store._stored_workspace_reindex_target(con, workspace) != target:
                return False

            # Check every captured source row before the first update.
            for path, snapshot in documents.items():
                if not _complete_standalone(con, workspace, path, snapshot[8]):
                    return False
                current_document = con.execute(
                    "SELECT language,route_id,content_hash FROM rag_documents WHERE workspace=? AND path=?",
                    (workspace, path),
                ).fetchone()
                if current_document is None or tuple(current_document) != (snapshot[1], snapshot[2], snapshot[3]):
                    return False
                current_file = con.execute(
                    "SELECT route_id,content_hash,source_hash,language,chunk_count FROM files WHERE workspace=? AND path=?",
                    (workspace, path),
                ).fetchone()
                if current_file is None or tuple(current_file) != (snapshot[4], snapshot[5], snapshot[6], snapshot[7], snapshot[8]):
                    return False
            for row in rows:
                current_chunk = con.execute(
                    "SELECT content_hash,text,embedding,embedding_space FROM chunks WHERE workspace=? AND path=? AND chunk_no=?",
                    (workspace, row[0], row[9]),
                ).fetchone()
                if current_chunk is None or tuple(current_chunk) != (row[10], row[11], row[12], row[13]):
                    return False

            for row, vector in zip(rows, serialized):
                updated_chunk = con.execute(
                    "UPDATE chunks SET embedding=?,embedding_space=? WHERE workspace=? AND path=? AND chunk_no=? AND content_hash=? AND text=? AND embedding IS ? AND embedding_space IS ?",
                    (vector, target, workspace, row[0], row[9], row[10], row[11], row[12], row[13]),
                )
                if updated_chunk.rowcount != 1:
                    raise RuntimeError("RAG chunk changed during migration publish")

            for path, snapshot in documents.items():
                remaining = con.execute(
                    f"SELECT 1 FROM chunks WHERE workspace=? AND path=? AND {_EMPTY_VECTOR_SQL} AND COALESCE(embedding_space,'')<>? LIMIT 1",
                    (workspace, path, target),
                ).fetchone()
                if remaining is not None:
                    continue
                document_hash = str(snapshot[3])
                language_value = str(snapshot[1])
                file_hash = stable_hash({
                    "content_hash": document_hash,
                    "language": language_value,
                    "route_id": route_id,
                })
                updated_document = con.execute(
                    "UPDATE rag_documents SET route_id=? WHERE workspace=? AND path=? AND language IS ? AND route_id IS ? AND content_hash=?",
                    (route_id, workspace, path, snapshot[1], snapshot[2], snapshot[3]),
                )
                if updated_document.rowcount != 1:
                    raise RuntimeError("RAG document changed during migration publish")
                updated_file = con.execute(
                    "UPDATE files SET route_id=?,content_hash=? WHERE workspace=? AND path=? AND language IS ? AND route_id IS ? AND content_hash=? AND source_hash=? AND chunk_count=?",
                    (route_id, file_hash, workspace, path, snapshot[7], snapshot[4], snapshot[5], snapshot[6], snapshot[8]),
                )
                if updated_file.rowcount != 1:
                    raise RuntimeError("RAG file changed during migration publish")

            store._bump_workspace_index_generation(con, workspace)
            if not store._workspace_has_stale_vectors(con, workspace, target):
                store._store_workspace_embedding_space(con, workspace, target)
                con.execute(
                    "DELETE FROM rag_meta WHERE key=? AND value=?",
                    (store._workspace_reindex_target_key(workspace), target),
                )
    return True
