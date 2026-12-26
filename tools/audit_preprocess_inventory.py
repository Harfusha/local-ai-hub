"""Read-only inventory of registered preprocessing roots and file references."""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from local_ai_hub.preprocess_status import _metadata_only_worktree_alias, project_directory_available


def inventory(database: Path) -> list[dict]:
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        rows = connection.execute("""
            SELECT p.root,p.status,p.phase,COUNT(f.path),
                   SUM(CASE WHEN f.card_key IS NOT NULL AND f.card_key<>'' THEN 1 ELSE 0 END)
            FROM projects p LEFT JOIN file_refs f ON f.root=p.root
            GROUP BY p.root,p.status,p.phase ORDER BY p.root
        """).fetchall()
    result = []
    for root, status, phase, files, cards in rows:
        available = project_directory_available(root)
        metadata = _metadata_only_worktree_alias(root) if available is True else False
        result.append({"root": root, "status": status, "phase": phase,
                       "directory_available": available, "metadata_only_alias": metadata,
                       "file_references": files, "references_with_card_key": cards})
    return result


def rag_coverage(database: Path, rag_database: Path, *, seconds: float = 15,
                 classify_declarative: bool = False, vector_metadata: bool = False,
                 root: str | None = None) -> list[dict]:
    """Measure owned chunk presence for registered references without reading content.

    The supplied RAG database must be the selected store. Counts do not prove
    current source identity, embedding quality or successful retrieval.
    """
    deadline = time.perf_counter() + seconds
    if classify_declarative:
        from local_ai_hub.deterministic_build import DeterministicBuildMixin
    def connect(path: Path) -> sqlite3.Connection:
        return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=1)

    with closing(connect(database)) as projects, closing(connect(rag_database)) as rag:
        rows = projects.execute("""SELECT root,workspace,status,phase,paused,last_error,retry_after,
                                   inventory_request_generation,inventory_completed_generation
                                   FROM projects WHERE (? IS NULL OR root=?) ORDER BY root""", (root, root)).fetchall()
        result = []
        observed_at = time.time()
        for root, workspace, status, phase, paused, error, retry, requested, completed in rows:
            row = {"root": root, "status": status, "phase": phase, "rag_chunks_present": None,
                   "reference_coverage_complete": False, "registered_references": None,
                   "synced_references": None, "owned_chunked_references": None,
                   "synced_without_owned_chunks": None, "semantic_expected_without_chunks": None,
                   "declarative_without_chunks": None, "vector_metadata_complete_references": None,
                   "semantic_expected_without_vector_metadata": None, "vector_metadata_scope": None,
                   "paused": bool(paused), "has_error_detail": bool(error),
                   "retry_scheduled": (retry or 0) > observed_at,
                   "inventory_pending": (requested or 0) > (completed or 0)}
            result.append(row)
            if not workspace or time.perf_counter() >= deadline:
                continue
            rag.set_progress_handler(lambda: int(time.perf_counter() >= deadline), 1000)
            try:
                row["rag_chunks_present"] = rag.execute(
                    "SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,)
                ).fetchone() is not None
                projects.set_progress_handler(lambda: int(time.perf_counter() >= deadline), 1000)
                refs = projects.execute(
                    "SELECT path,content_hash,needs_hash,rag_hash FROM file_refs WHERE root=? ORDER BY path",
                    (root,),
                )
                total = synced = owned = synced_missing = semantic_missing = vector_complete = semantic_vector_missing = 0
                while batch := refs.fetchmany(400):
                    if time.perf_counter() >= deadline:
                        raise TimeoutError("RAG reference coverage budget exhausted")
                    paths = [item[0] for item in batch]
                    placeholders = ",".join("?" for _ in paths)
                    present = {item[0] for item in rag.execute(
                        f"""SELECT o.path FROM project_file_owners o
                            WHERE o.workspace=? AND o.root=? AND o.path IN ({placeholders})
                            AND EXISTS (SELECT 1 FROM chunks c WHERE c.workspace=o.workspace
                                AND c.path=o.path AND length(c.text)>0)""",
                        (workspace, root, *paths),
                    )}
                    vectors = set()
                    semantic = {path for path, content_hash, needs_hash, rag_hash in batch
                                if not needs_hash and content_hash and rag_hash == content_hash
                                and DeterministicBuildMixin.semantic_needed(root, path)} if classify_declarative else set()
                    if vector_metadata and present:
                        vector_paths = sorted(present & semantic if classify_declarative else present)
                    else:
                        vector_paths = []
                    if vector_paths:
                        slots = ",".join("?" for _ in vector_paths)
                        vectors = {item[0] for item in rag.execute(
                            f"""SELECT path FROM chunks WHERE workspace=? AND path IN ({slots})
                                GROUP BY path HAVING
                                SUM(CASE WHEN embedding IS NULL OR trim(embedding) IN ('','[]')
                                    OR COALESCE(embedding_space,'')='' THEN 1 ELSE 0 END)=0
                                AND COUNT(DISTINCT embedding_space)=1""",
                            (workspace, *vector_paths),
                        )}
                    for path, content_hash, needs_hash, rag_hash in batch:
                        is_synced = not needs_hash and bool(content_hash) and rag_hash == content_hash
                        total += 1
                        synced += int(is_synced)
                        owned += int(path in present)
                        vector_complete += int(path in vectors)
                        synced_missing += int(is_synced and path not in present)
                        if classify_declarative and is_synced:
                            needed = path in semantic
                            semantic_missing += int(needed and path not in present)
                            semantic_vector_missing += int(needed and path not in vectors)
                row.update(reference_coverage_complete=True, registered_references=total,
                           synced_references=synced, owned_chunked_references=owned,
                           synced_without_owned_chunks=synced_missing)
                if classify_declarative:
                    row.update(semantic_expected_without_chunks=semantic_missing,
                               declarative_without_chunks=synced_missing - semantic_missing)
                if vector_metadata:
                    row["vector_metadata_complete_references"] = vector_complete
                    row["vector_metadata_scope"] = "semantic_synced" if classify_declarative else "owned_references"
                    if classify_declarative:
                        row["semantic_expected_without_vector_metadata"] = semantic_vector_missing
            except (sqlite3.Error, TimeoutError) as exc:
                row["error_type"] = type(exc).__name__
            finally:
                rag.set_progress_handler(None, 0)
                projects.set_progress_handler(None, 0)
        return result


def stored_vector_witness(database: Path, rag_database: Path, root: str, *, seconds: float = 5) -> dict:
    """Score at most 32 stored vectors in one registered workspace and space.

    The query is a stored vector, not an embedding generated by the active
    model. This does not verify public search, route qualification or quality.
    """
    deadline = time.monotonic() + seconds
    result = {"scope": "stored_vector_scoring_only", "status": "unknown"}
    try:
        import numpy as np
        from local_ai_hub.rag_centroids import _decode_centroid_vector, _fine_cosine_scores

        def connect(path: Path) -> sqlite3.Connection:
            con = sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=1)
            con.execute("PRAGMA query_only=ON")
            con.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            return con

        with closing(connect(database)) as projects:
            row = projects.execute("SELECT workspace FROM projects WHERE root=?", (root,)).fetchone()
        if not row or not row[0]:
            return {**result, "status": "project_not_registered"}
        with closing(connect(rag_database)) as rag:
            first = rag.execute(
                "SELECT embedding_space,embedding FROM chunks WHERE workspace=? "
                "AND embedding IS NOT NULL AND embedding_space<>'' LIMIT 1", (row[0],),
            ).fetchone()
            if not first:
                return {**result, "status": "no_stored_vectors"}
            raw = first[1]
            dimension = len(raw) // 4 if isinstance(raw, (bytes, memoryview)) else len(json.loads(raw))
            if not 0 < dimension <= 8192:
                return {**result, "status": "invalid_query_vector"}
            query = _decode_centroid_vector(raw, dimension, np)
            if query is None or float(np.linalg.norm(query)) < 0.99:
                return {**result, "status": "invalid_query_vector"}
            rows = rag.execute(
                "SELECT embedding FROM chunks WHERE workspace=? AND embedding_space=? "
                "AND embedding IS NOT NULL LIMIT 32", (row[0], first[0]),
            ).fetchall()
        vectors = [v for (raw,) in rows if (v := _decode_centroid_vector(raw, dimension, np)) is not None]
        if not vectors:
            return {**result, "status": "no_valid_vectors"}
        scores = _fine_cosine_scores(np.stack([query, *vectors]), query)
        return {**result, "status": "scored", "sample_rows": len(rows),
                "valid_vectors": len(vectors), "dimension": dimension,
                "self_score": float(scores[0]), "self_is_top": bool(scores[0] >= np.max(scores) - 1e-5),
                "finite_scores": bool(np.isfinite(scores).all())}
    except (ImportError, OSError, sqlite3.Error, TypeError, ValueError, OverflowError) as exc:
        return {**result, "error_class": type(exc).__name__}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--rag-database", type=Path, help="Check persisted RAG chunk presence for registered workspaces")
    parser.add_argument("--classify-declarative", action="store_true",
                        help="Classify missing chunks assuming deterministic declarative skipping is enabled")
    parser.add_argument("--vector-metadata", action="store_true",
                        help="Inspect stored chunk vector presence and space labels without loading models")
    parser.add_argument("--root", help="Limit the RAG audit to one exact registered root")
    parser.add_argument("--stored-vector-witness", action="store_true",
                        help="Score a bounded stored-vector sample; requires --rag-database and --root")
    args = parser.parse_args()
    if args.stored_vector_witness:
        if not args.rag_database or not args.root:
            parser.error("--stored-vector-witness requires --rag-database and --root")
        print(json.dumps(stored_vector_witness(args.database, args.rag_database, args.root),
                         ensure_ascii=False, indent=2))
        return
    result = rag_coverage(args.database, args.rag_database, classify_declarative=args.classify_declarative,
                          vector_metadata=args.vector_metadata, root=args.root) if args.rag_database else inventory(args.database)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
