from __future__ import annotations

from contextlib import ExitStack, closing
import heapq
import importlib
import json
import math
from pathlib import Path
import re
import sqlite3
import time
from typing import Any

from .auxiliary_execution import AuxiliaryAdmissionError
from .cache import stable_hash
from .rag_index import RAGIndexMixin
from .rag_centroids import (
    _decode_centroid_vector,
    _fine_cosine_scores,
)
from .rag_chunking import _reverse_text_order
from .rag_constants import (
    _CENTROID_COUNT,
    _CENTROID_ENTRY_MAX_BYTES,
    _CENTROID_FILTER_ENABLED,
    _CENTROID_ITERATIONS,
    _CENTROID_SAMPLE_SIZE,
    _MAX_RETRIEVAL_CANDIDATES,
)
from .rag_search_helpers import _literal_scope_path_params, _search_limit_reached
from .rag_outcomes import unconfirmed_embedding_result
from .search_modes import search_execution_stopped
from .hybrid_fusion import (
    classify_query_intent,
    reciprocal_rank_fusion,
    prepare_deterministic_boost,
    deduplicate_candidates,
)
from .sqlite_support import connect_sqlite, sqlite_batches, write_transaction


RAGStore = None


def _fuse_retrieval_rankings(
    dense_candidates: list[dict[str, Any]],
    lexical_candidates: list[dict[str, Any]],
    *,
    weights: dict[str, float],
    limit: int,
) -> list[dict[str, Any]]:
    """Fuse independently ranked retrieval candidates while preserving metadata."""
    def candidate_id(candidate: dict[str, Any]) -> str:
        return json.dumps(
            [str(candidate["path"]), int(candidate["chunk_no"])],
            ensure_ascii=False,
            separators=(",", ":"),
        )

    dense_by_id: dict[str, dict[str, Any]] = {}
    lexical_by_id: dict[str, dict[str, Any]] = {}
    for candidate in dense_candidates:
        dense_by_id.setdefault(candidate_id(candidate), candidate)
    for candidate in lexical_candidates:
        lexical_by_id.setdefault(candidate_id(candidate), candidate)

    fused = reciprocal_rank_fusion(
        lexical_ranking=list(lexical_by_id),
        dense_ranking=list(dense_by_id),
        ast_ranking=(),
        k=60,
        weights=weights,
        limit=len(dense_by_id) + len(lexical_by_id),
    )
    combined: list[dict[str, Any]] = []
    for result in fused:
        dense = dense_by_id.get(result.doc_id)
        lexical = lexical_by_id.get(result.doc_id)
        item = dict(dense if dense is not None else lexical or {})
        item["rrf_score"] = result.composite_score
        if result.dense_rank is not None:
            item["dense_rank"] = result.dense_rank
        if result.lexical_rank is not None:
            item["lexical_rank"] = result.lexical_rank
            if dense is not None and lexical is not None:
                item["fts_score"] = lexical.get("fts_score", 0.0)
        if dense is None:
            item["embedding_score"] = 0.0
        item["sources"] = [
            source for source, present in (
                ("dense", dense is not None),
                ("lexical", lexical is not None),
            ) if present
        ]
        combined.append(item)

    return sorted(
        combined,
        key=lambda item: (
            -float(item.get("rrf_score", 0.0)), str(item.get("path", "")),
            int(item.get("chunk_no", 0)), str(item.get("content_hash", "")),
        ),
    )[:limit]


# File-first traversal qualifies each document route once for large scans.
_FILE_DRIVEN_SCAN_MIN_CHUNKS = 8192

def rank_lexical_candidates(query: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Refine a bounded lexical window using recognized technical source anchors."""
    from .rag_search_helpers import technical_query_aliases
    from .hybrid_fusion import split_identifier_tokens

    aliases = set(technical_query_aliases(query))
    if len(aliases) < 4 or not candidates:
        return candidates

    def lexical_priority(entry: tuple[int, dict[str, Any]]) -> float:
        rank, item = entry
        path_terms = {term.casefold() for term in split_identifier_tokens(str(item.get("path", "")))}
        text_terms = {term.casefold() for term in split_identifier_tokens(str(item.get("text", ""))[:4000])}
        path_hits = len(aliases & path_terms)
        text_hits = len(aliases & text_terms)
        return (1.0 + 0.65 * min(path_hits, 2) + 0.12 * min(text_hits, 3)) / (8 + rank)

    return [item for _, item in sorted(enumerate(candidates), key=lexical_priority, reverse=True)]


_MAX_QUALIFIED_DOCUMENT_ROUTE_PAIRS = 4096


def _embedding_failure_fields(result: Any) -> dict[str, Any]:
    """Project bounded failure metadata without exposing provider exception text."""
    value = result if isinstance(result, dict) else {}
    code = value.get("error_code")
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", code):
        code = "embedding_request_failed"
    fields: dict[str, Any] = {"embedding_error_code": code}
    retryable = value.get("retryable")
    if type(retryable) is bool:
        fields["embedding_retryable"] = retryable
    failure_kind = value.get("failure_kind")
    if isinstance(failure_kind, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", failure_kind):
        fields["embedding_failure_kind"] = failure_kind
    return fields


def _observe_capture_skip(collector: Any, reason: str) -> None:
    try:
        collector._skip_retrieval_candidate(reason)
    except Exception:
        pass  # An optional diagnostic must not affect retrieval.


def _cached_graph_relations(cursor: sqlite3.Cursor, word: str, repository_id: str,
                            cache: dict[tuple[str, str], list[Any]]) -> list[Any]:
    key = (repository_id, word)
    if key not in cache:
        rows = cursor.execute(
            """
            SELECT source_entity, relation, target_entity, weight
            FROM agent_entity_relations
            WHERE (source_entity = ? OR target_entity = ?)
              AND CASE WHEN json_valid(metadata) THEN
                CASE
                  WHEN json_type(metadata, '$.tenant') IS NOT NULL
                    OR json_type(metadata, '$.tenant_key') IS NOT NULL
                    OR json_type(metadata, '$.provenance.tenant') IS NOT NULL
                    OR json_type(metadata, '$.provenance.tenant_key') IS NOT NULL
                  THEN 0
                  WHEN json_extract(metadata, '$.scope') = 'global' THEN 1
                  WHEN json_extract(metadata, '$.scope') = 'repository'
                    AND json_extract(metadata, '$.provenance.repository_id') = ?
                  THEN 1
                  ELSE 0
                END
              ELSE 0 END = 1
            LIMIT 5
            """,
            (word, word, repository_id),
        ).fetchall()
        cache[key] = rows
    return cache[key]


class RAGRetrievalMixin(RAGIndexMixin):
    @staticmethod
    def _document_route_sql(
        con: sqlite3.Connection, alias: str, route_pairs: tuple[tuple[str, str], ...],
        *, deadline: float | None = None, cancel_event: Any | None = None,
    ) -> str:
        if not route_pairs:
            return "0"
        if len(route_pairs) > _MAX_QUALIFIED_DOCUMENT_ROUTE_PAIRS:
            return "0"
        if alias != "f":
            raise ValueError("unsupported document-route SQL alias")
        con.execute(
            "CREATE TEMP TABLE IF NOT EXISTS rag_qualified_document_routes "
            "(language TEXT NOT NULL, route_id TEXT NOT NULL, "
            "PRIMARY KEY(language,route_id)) WITHOUT ROWID"
        )
        con.execute("DELETE FROM rag_qualified_document_routes")
        for offset in range(0, len(route_pairs), 128):
            if _search_limit_reached(deadline, cancel_event):
                raise TimeoutError("RAG document route qualification exceeded its budget")
            con.executemany(
                "INSERT INTO rag_qualified_document_routes(language,route_id) VALUES(?,?)",
                route_pairs[offset:offset + 128],
            )
        return (
            "EXISTS (SELECT 1 FROM rag_qualified_document_routes qr "
            "WHERE qr.language=f.language AND qr.route_id=f.route_id)"
        )

    def _qualified_document_routes_for_query(
        self, workspace: str, query_route: dict[str, Any] | None,
        *, deadline: float | None = None, cancel_event: Any | None = None,
    ) -> tuple[tuple[tuple[str, str], ...], str, bool]:
        if _search_limit_reached(deadline, cancel_event):
            raise TimeoutError("RAG document route discovery exceeded its budget")
        with closing(self._connect()) as con:
            con.set_progress_handler(
                lambda: int(_search_limit_reached(deadline, cancel_event)), 1000,
            )
            try:
                rows = con.execute(
                    "SELECT DISTINCT language,route_id FROM files WHERE workspace=? "
                    "AND language IS NOT NULL AND route_id IS NOT NULL ORDER BY language,route_id LIMIT ?",
                    (workspace, _MAX_QUALIFIED_DOCUMENT_ROUTE_PAIRS + 1),
                ).fetchall()
            except sqlite3.OperationalError as exc:
                if _search_limit_reached(deadline, cancel_event) or getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                    raise TimeoutError("RAG document route discovery exceeded its budget") from exc
                raise
            finally:
                con.set_progress_handler(None, 0)
        if len(rows) > _MAX_QUALIFIED_DOCUMENT_ROUTE_PAIRS:
            overflow_evidence = stable_hash({
                "overflow": True,
                "limit": _MAX_QUALIFIED_DOCUMENT_ROUTE_PAIRS,
                "sample": [(str(language), str(route_id)) for language, route_id in rows],
            })
            return (), overflow_evidence, True
        query_identity = self._document_vector_identity(query_route)
        observed_route = (
            query_route if query_route is not None and query_route.get("_observed_runtime") is True else None
        )
        valid: set[tuple[str, str]] = set()
        evidence = []
        route_cache: dict[str, tuple[dict[str, Any] | None, str | None]] = {}
        for index, (language_value, route_id_value) in enumerate(rows):
            if index % 16 == 0 and _search_limit_reached(deadline, cancel_event):
                raise TimeoutError("RAG document route qualification exceeded its budget")
            language, route_id = str(language_value), str(route_id_value)
            route: dict[str, Any] | None
            if observed_route is not None and language not in route_cache:
                # The embedding result has already established the actual
                # model/backend/device/digest. Rebuild only the persisted
                # language-scoped row identity; no quality receipt is needed.
                route = {
                    "language": language,
                    "model": observed_route.get("model"),
                    "backend": observed_route.get("backend"),
                    "device": observed_route.get("device"),
                    "model_digest": observed_route.get("model_digest"),
                    "model_revision": observed_route.get("model_revision"),
                }
                route_cache[language] = (route, stable_hash(route))
            elif language not in route_cache:
                route = self._embedding_retrieval_route("document", language=language)
                route_cache[language] = (route, stable_hash(route) if route else None)
            route, route_hash = route_cache[language]
            route_matches = (
                route is not None
                and self._document_route_id(route) == route_id
                and self._document_vector_identity(route) == query_identity
            )
            evidence.append((language, route_id, route_matches, route_hash))
            if route_matches:
                valid.add((language, route_id))
        return tuple(sorted(valid)), stable_hash(evidence), bool(rows)

    @staticmethod
    def _observed_query_embedding_route(result: dict[str, Any]) -> dict[str, Any] | None:
        model = result.get("model")
        backend = result.get("backend")
        device = result.get("device")
        digest = result.get("model_digest")
        if (
            not isinstance(model, str) or not model.strip()
            or not isinstance(backend, str) or not backend.strip()
            or not isinstance(device, str) or not device.strip()
        ):
            return None
        route = {
            "model": model.strip(), "backend": backend.strip(), "device": device.strip(),
            "_observed_runtime": True,
        }
        if isinstance(digest, str) and re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            route["model_digest"] = digest.lower()
        revision = result.get("model_revision")
        if isinstance(revision, str) and revision.strip():
            route["model_revision"] = revision.strip()
        return route

    def _build_centroid_index(
        self, workspace: str, embedding_space: str,
        dimension: int, generation: int, chunk_count: int,
        route_pairs: tuple[tuple[str, str], ...],
        *, deadline: float | None = None, cancel_event: Any | None = None,
    ) -> tuple[Any, dict[int, tuple[tuple[str, int], ...]], int] | None:
        if _search_limit_reached(deadline, cancel_event):
            raise TimeoutError("RAG centroid build exceeded its budget")
        try:
            np = importlib.import_module("numpy")
        except Exception:
            return None
        sample_count = min(_CENTROID_SAMPLE_SIZE, chunk_count)
        if sample_count < 2:
            return None
        positions = {
            round(index * (chunk_count - 1) / max(1, sample_count - 1))
            for index in range(sample_count)
        }
        def check_budget() -> None:
            if _search_limit_reached(deadline, cancel_event):
                raise TimeoutError("RAG centroid build exceeded its budget")

        with closing(self._connect()) as con:
            con.execute("BEGIN")
            if self._workspace_index_generation(con, workspace) != generation:
                return None
            route_sql = self._document_route_sql(
                con, "f", route_pairs, deadline=deadline, cancel_event=cancel_event,
            )
            query = (
                "SELECT c.path,c.chunk_no,c.embedding FROM chunks c WHERE c.workspace=? "
                "AND c.embedding_space=? AND c.embedding_space<>'' AND EXISTS ("
                "SELECT 1 FROM files f WHERE f.workspace=c.workspace AND f.path=c.path "
                "AND f.language IS NOT NULL "
                f"AND ({route_sql})) ORDER BY c.path,c.chunk_no"
            )
            sample = []
            sample_path_bytes = 0
            check_budget()
            con.set_progress_handler(lambda: int(_search_limit_reached(deadline, cancel_event)), 1000)
            cursor = None
            position = 0
            try:
                cursor = con.execute(query, (workspace, embedding_space))
                while True:
                    check_budget()
                    batch = cursor.fetchmany(512)
                    if not batch:
                        break
                    for path, _, raw in batch:
                        if position % 64 == 0:
                            check_budget()
                        if position in positions:
                            vector = _decode_centroid_vector(raw, dimension, np)
                            if vector is None:
                                return None
                            sample.append(vector)
                            sample_path_bytes += len(str(path).encode("utf-8"))
                        position += 1
            finally:
                if cursor is not None:
                    cursor.close()
                con.set_progress_handler(None, 0)
            check_budget()
            if len(sample) < 2:
                return None
            training = np.stack(sample).astype(np.float32, copy=False)
            centers = [training[0].copy()]
            while len(centers) < min(_CENTROID_COUNT, len(training)):
                check_budget()
                nearest = np.max(np.dot(training, np.stack(centers).T), axis=1)
                candidate = training[int(np.argmin(nearest))]
                if float(np.max(np.dot(np.stack(centers), candidate))) > 0.99999:
                    break
                centers.append(candidate.copy())
            centers_array = np.stack(centers).astype(np.float32, copy=False)
            for _ in range(_CENTROID_ITERATIONS):
                check_budget()
                labels = np.argmax(np.dot(training, centers_array.T), axis=1)
                updated = []
                for cluster_id in range(len(centers_array)):
                    members = training[labels == cluster_id]
                    if len(members):
                        center = members.mean(axis=0)
                        norm = float(np.linalg.norm(center))
                        if norm > 1e-9:
                            updated.append(center / norm)
                if not updated:
                    return None
                centers_array = np.stack(updated).astype(np.float32, copy=False)
            check_budget()

            estimated_entry_bytes = int(
                centers_array.nbytes
                + chunk_count * (sample_path_bytes // max(1, len(sample)) + 256)
            )
            if estimated_entry_bytes > _CENTROID_ENTRY_MAX_BYTES:
                return None

            buckets: dict[int, list[tuple[str, int]]] = {index: [] for index in range(len(centers_array))}
            retained_bytes = int(centers_array.nbytes)
            check_budget()
            con.set_progress_handler(lambda: int(_search_limit_reached(deadline, cancel_event)), 1000)
            cursor = None
            try:
                cursor = con.execute(query, (workspace, embedding_space))
                while True:
                    check_budget()
                    batch = cursor.fetchmany(256)
                    if not batch:
                        break
                    vectors: list[object] = []
                    for _, _, raw in batch:
                        if len(vectors) % 64 == 0:
                            check_budget()
                        vector = _decode_centroid_vector(raw, dimension, np)
                        if vector is None:
                            return None
                        vectors.append(vector)
                    labels = np.argmax(np.dot(np.stack(vectors), centers_array.T), axis=1)
                    for (path, chunk_no, _), cluster_id in zip(batch, labels):
                        check_budget()
                        path = str(path)
                        retained_bytes += len(path.encode("utf-8")) + 256
                        if retained_bytes > _CENTROID_ENTRY_MAX_BYTES:
                            return None
                        buckets[int(cluster_id)].append((path, int(chunk_no)))
            finally:
                if cursor is not None:
                    cursor.close()
                con.set_progress_handler(None, 0)
            check_budget()
            if self._workspace_index_generation(con, workspace) != generation:
                return None
        return centers_array, {key: tuple(value) for key, value in buckets.items()}, retained_bytes

    def _capture_retrieval_bindings(self, collector: Any, root: str, workspace: str,
                                    candidates: list[dict[str, Any]]) -> tuple[tuple[tuple[object, ...], ...], tuple[int, ...]]:
        """Bind only individually authorized, current ordinary source chunks."""
        paths = list(dict.fromkeys(c.get("path") for c in candidates))
        if (not 2 <= len(candidates) <= 128 or not paths
                or not all(isinstance(path, str) for path in paths)):
            collector._skip_retrieval_candidate("source_binding_unavailable")
            return (), ()
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            current = con.execute("SELECT value FROM rag_meta WHERE key=?",
                                  (self._workspace_root_identity_key(workspace),)).fetchone()
            if current is None or current[0] != self._project_root_identity(root):
                collector._skip_retrieval_candidate("workspace_binding_changed")
                return (), ()
            marks = ",".join("?" for _ in paths)
            rows = con.execute(
                f"SELECT f.path,f.mtime_ns,f.size,f.source_hash FROM files f WHERE f.workspace=? "
                f"AND f.path IN ({marks}) AND NOT EXISTS (SELECT 1 FROM rag_documents d "
                "WHERE d.workspace=f.workspace AND d.path=f.path)", (workspace, *paths),
            ).fetchall()
            ordinary_paths = {row[0] for row in rows}
            for _ in set(paths) - ordinary_paths:
                collector._omit_retrieval_source("source_binding_unavailable")
            qualified = collector.qualified_retrieval_sources(root, tuple(tuple(row) for row in rows))
            # Do not fetch a capture excerpt for a path that failed the scope
            # or current-file gate. The ordinary retrieval slate stays intact.
            pairs = []
            for i, candidate in enumerate(candidates):
                if candidate.get("path") not in qualified:
                    continue
                chunk = candidate.get("chunk_no")
                if type(chunk) is not int or chunk < 0:
                    collector._omit_retrieval_source("chunk_binding_unavailable")
                    continue
                pairs.append((i, candidate["path"], chunk))
            if len(pairs) < 2:
                collector._skip_retrieval_candidate("insufficient_verified_documents")
                return (), ()
            pair_marks = ",".join("(?,?)" for _ in pairs)
            chunk_rows = con.execute(
                f"SELECT path,chunk_no,content_hash,text FROM chunks WHERE workspace=? "
                f"AND (path,chunk_no) IN (VALUES {pair_marks})",
                (workspace, *(v for _, path, chunk in pairs for v in (path, chunk))),
            ).fetchall()
            exact = {(r[0], r[1]): (r[2], r[3]) for r in chunk_rows}
            verified = []
            seen = set()
            for i, path, chunk in pairs:
                candidate = candidates[i]
                if (path, chunk) in seen or exact.get((path, chunk)) != (
                    candidate.get("content_hash"), candidate.get("text")
                ):
                    collector._omit_retrieval_source("chunk_binding_unavailable")
                    continue
                seen.add((path, chunk))
                verified.append(i)
        if len(verified) < 2:
            collector._skip_retrieval_candidate("insufficient_verified_documents")
            return (), ()
        verified_paths = {candidates[i]["path"] for i in verified}
        return tuple(qualified[path] for path in sorted(verified_paths)), tuple(verified)

    def _search_uncached(self, query: str, workspace: str, top_k: int = 8, priority: int = 3, scope_path: str | None = None, deadline: float | None = None, cancel_event: Any | None = None, *, lexical_only: bool = False, semantic_only: bool = False, embedding_query: str | None = None, embedding_language: str | None = None, embedding_query_variants: tuple[str, str] | None = None) -> dict[str, Any]:
        managed = getattr(self, "_managed_structural_identity", None) is not None
        embedding_inputs = [embedding_query if embedding_query is not None else query]
        if embedding_query_variants is not None:
            from .rag_structural_retrieval import managed_question_variant

            expected = managed_question_variant(embedding_inputs[0], embedding_language)
            if (not managed or lexical_only or getattr(self, "_managed_question_variants_override", True) is not True
                    or expected is None or embedding_query_variants != (embedding_inputs[0], expected)):
                return {"success": False, "workspace": workspace, "results": [],
                        "error_code": "invalid_structural_query_variants", "operation_not_started": True}
            embedding_inputs = list(embedding_query_variants)
        variant_vectors = None
        variant_protocol = None
        query_route = None
        if not lexical_only:
            route_options = {"language": embedding_language} if embedding_language is not None else {}
            query_route = self._embedding_retrieval_route("query", **route_options)
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            uncertain_paths = self._workspace_read_uncertain_paths(con, workspace)
            has_chunks = con.execute(
                "SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,)
            ).fetchone() is not None
            # An explicit service space can bypass inference only when the index
            # also lacks vectors in that space. Older searches could leave a stale marker.
            active_space = getattr(self.services, "space_id", None)
            if semantic_only and query_route is not None and isinstance(active_space, str) and active_space:
                stored_space = self._stored_workspace_embedding_space(con, workspace)
                if (stored_space and stored_space != active_space
                        and not self._workspace_has_vectors_in_space(con, workspace, active_space)):
                    return {
                        "success": True, "workspace": workspace, "results": [],
                        "degraded": True, "fallback": "embedding_space_mismatch",
                        "reason": "indexed vectors do not match the active query embedding space",
                        "reindex_required": True, "embedding_space_id": active_space,
                    }

        if (semantic_only or managed) and not has_chunks:
            if uncertain_paths:
                return {
                    "success": True, "workspace": workspace, "results": [],
                    "degraded": True, "fallback": "source_read_uncertain",
                    "index_state": "stale", "reindex_required": True,
                }
            return {
                "success": True, "workspace": workspace, "results": [],
                "degraded": True, "fallback": "empty_index", "index_state": "empty",
            }

        def visible(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [item for item in candidates if "*" not in uncertain_paths and str(item.get("path", "")) not in uncertain_paths]

        # Bound overfetch even when a repository contains many identical files.
        # Managed structural occurrences have distinct source provenance.
        lexical_window = max(16, top_k * 2) if managed else max(top_k, 64, min(256, top_k * 8))

        def distinct_lexical(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
            if top_k <= 0:
                return []
            # Lexical fallback never reaches the hybrid boost.
            candidates = rank_lexical_candidates(query, candidates)
            if managed:
                return candidates[:top_k]
            selected: list[dict[str, Any]] = []
            seen: set[str] = set()
            for item in candidates:
                identity = str(item.get("content_hash") or item.get("text") or
                               (item.get("path"), item.get("chunk_no")))
                if identity in seen:
                    continue
                seen.add(identity)
                selected.append(item)
                if len(selected) >= top_k:
                    break
            return selected

        vector_timing: dict[str, Any] | None = None
        vector_score_started: float | None = None

        def vector_timing_metadata() -> dict[str, Any]:
            if vector_timing is None:
                return {}
            scoring_seconds = vector_timing["decode_score_seconds"]
            if vector_score_started is not None:
                scoring_seconds += time.perf_counter() - vector_score_started
            return {"vector_scan_timing": {
                **vector_timing,
                "sql_fetch_seconds": round(vector_timing["sql_fetch_seconds"], 6),
                "decode_score_seconds": round(scoring_seconds, 6),
            }}

        def deadline_result(stage: str) -> dict[str, Any]:
            cancelled = cancel_event is not None and cancel_event.is_set()
            code = "cancelled" if cancelled else "deadline_exceeded"
            return {
                "success": False, "workspace": workspace, "results": [],
                "cancelled": cancelled, "timed_out": not cancelled, "fully_indexed": False,
                "degraded": True, "fallback": code, "error_code": code, "fallbacks": [code],
                "reason": "search was cancelled" if cancelled else "search deadline was exceeded",
                "component_status": {"stopped_at": stage},
                **vector_timing_metadata(),
            }

        remaining = deadline - time.perf_counter() if deadline is not None else None
        if (remaining is not None and remaining <= 0) or (cancel_event is not None and cancel_event.is_set()):
            return deadline_result("preflight")

        query_result: dict[str, Any]
        if lexical_only:
            query_result = {"success": False, "error_code": "embedding_disabled", "retryable": False}
        elif query_route is None and self._embedding_route_disabled():
            # No configured route means no model dispatch, including on cold start.
            query_result = {"success": False, "error_code": "embedding_route_unavailable", "retryable": False}
        elif self.services is None:
            query_result = {"success": False, "error_code": "embedding_backend_unavailable", "retryable": False}
        else:
            try:
                embed_options: dict[str, Any] = {}
                if remaining is not None:
                    embed_options["wait_timeout"] = remaining
                if cancel_event is not None:
                    embed_options["cancel_event"] = cancel_event
                if embedding_language is not None:
                    embed_options["language"] = embedding_language
                if query_route is not None:
                    embed_options["_embedding_operation"] = "query"
                query_result = self.services.embed(
                    embedding_inputs,
                    priority=priority, query=True, **embed_options,
                )
            except AuxiliaryAdmissionError as exc:
                # Preserve worker ownership and cancellation evidence before
                # deciding whether lexical fallback is safe.
                query_result = exc.result()
            except Exception as exc:
                reason = getattr(exc, "reason", None)
                if not isinstance(reason, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", reason):
                    reason = "embedding_request_failed"
                retryable = getattr(exc, "retryable", None)
                query_result = {
                    "success": False,
                    "error_code": reason,
                    "failure_kind": type(exc).__name__,
                    **({"retryable": retryable} if type(retryable) is bool else {}),
                }
            unconfirmed = unconfirmed_embedding_result(query_result)
            if unconfirmed is not None:
                query_result = unconfirmed
            if search_execution_stopped(query_result):
                return {**query_result, "success": False, "workspace": workspace, "results": []}
            if _search_limit_reached(deadline, cancel_event):
                return deadline_result("embedding")
        if query_result.get("success") and query_route is None:
            query_route = self._observed_query_embedding_route(query_result)
            if query_route is None:
                query_result = {
                    **query_result, "success": False,
                    "error_code": "query_embedding_identity_unavailable",
                }
                query_result.pop("embeddings", None)
        if query_result.get("success"):
            # Compare the actual query encoder using the same identity rules
            # as document indexing. Missing pinned identity cannot establish
            # that these vectors share an embedding space.
            route_mismatch = (
                query_route is not None
                and not self._embedding_route_matches(query_route, query_result)
            )
            if route_mismatch:
                query_result = {
                    **query_result,
                    "success": False,
                    "error_code": "query_embedding_identity_mismatch",
                    "error": "query_embedding_identity_mismatch",
                }
        qualified_document_routes: tuple[tuple[str, str], ...] = ()
        document_route_mismatch = False
        if query_result.get("success") and query_route is not None:
            try:
                qualified_document_routes, _route_evidence, has_indexed_routes = (
                    self._qualified_document_routes_for_query(
                        workspace, query_route, deadline=deadline, cancel_event=cancel_event,
                    )
                )
            except TimeoutError:
                return deadline_result("document_routes")
            if has_indexed_routes and not qualified_document_routes:
                # Never compare incompatible vectors. Ordinary searches can
                # still use the independently maintained lexical index.
                document_route_mismatch = True
                query_result = {"success": False, "error_code": "document_embedding_identity_mismatch"}
        if query_result.get("success"):
            embeddings = query_result.get("embeddings")
            try:
                if not isinstance(embeddings, (list, tuple)) or not embeddings:
                    raise TypeError("embedding result has no query vector")
                query_vector = [float(value) for value in embeddings[0]]
                valid_query_vector = (
                    bool(query_vector)
                    and all(math.isfinite(value) for value in query_vector)
                )
                if valid_query_vector:
                    query_norm = math.sqrt(sum(value * value for value in query_vector))
                    valid_query_vector = math.isfinite(query_norm) and query_norm > 1e-9
            except (IndexError, KeyError, TypeError, ValueError, OverflowError):
                valid_query_vector = False
            if not valid_query_vector:
                query_result = {
                    **query_result, "success": False,
                    "error_code": "invalid_query_embedding",
                }
        if embedding_query_variants is not None:
            from .rag_structural_retrieval import SEMANTIC_VARIANT_PROTOCOL, managed_variant_vectors

            variant_protocol = SEMANTIC_VARIANT_PROTOCOL
            if query_result.get("success") is True and self._managed_structural_identity is not None:
                variant_vectors = managed_variant_vectors(query_result.get("embeddings"),
                                                           self._managed_structural_identity["dimension"])
            if variant_vectors is None:
                # The variant route is all-or-nothing. Never emit a partial raw
                # or lexical result as if the two-variant rank succeeded.
                return {"success": False, "workspace": workspace, "results": [], "degraded": True,
                        "error_code": query_result.get("error_code") or "invalid_structural_query_variants"}
        if managed and query_result.get("success"):
            space = self._embedding_space_id(query_result)
            with closing(self._connect()) as con:
                con.execute("BEGIN")
                try:
                    route_sql = self._document_route_sql(con, "f", qualified_document_routes,
                                                         deadline=deadline,cancel_event=cancel_event)
                except TimeoutError:
                    return deadline_result("document_routes")
                con.set_progress_handler(lambda: int(_search_limit_reached(deadline, cancel_event)),1000)
                try:
                    invalid = (not self._embedding_space_is_resolved(query_result)
                               or self._stored_workspace_embedding_space(con,workspace)!=space
                               or con.execute("SELECT 1 FROM chunks c WHERE c.workspace=? AND "
                                              "(COALESCE(c.embedding_space,'')<>? OR c.embedding IS NULL OR "
                                              "NOT EXISTS (SELECT 1 FROM files f WHERE f.workspace=c.workspace AND f.path=c.path AND ("+route_sql+"))) LIMIT 1",
                                              (workspace,space)).fetchone() is not None)
                except sqlite3.OperationalError:
                    if _search_limit_reached(deadline,cancel_event):
                        return deadline_result("structural_route_check")
                    raise
                finally:
                    con.set_progress_handler(None,0)
            if invalid:
                document_route_mismatch=True
                query_result={"success":False,"error_code":"structural_embedding_space_mismatch"}
        if not query_result.get("success"):
            if variant_protocol is not None:
                return {"success": False, "workspace": workspace, "results": [], "degraded": True,
                        "error_code": query_result.get("error_code") or "invalid_structural_query_variants"}
            failure_fields = _embedding_failure_fields(query_result)
            failure_code = failure_fields["embedding_error_code"]
            if semantic_only:
                return {"success": True, "workspace": workspace, "results": [], "degraded": True,
                        "fallback": (
                            "embedding_identity_unavailable"
                            if failure_code == "query_embedding_identity_unavailable"
                            else "document_embedding_identity_mismatch" if document_route_mismatch
                            else "embedding_backend"
                        ), "reason": failure_code,
                        **({"reindex_required": True} if document_route_mismatch else {}), **failure_fields}
            lexical_backend = "fts5"
            fts_raw = self._search_fts_candidates(
                query, workspace, lexical_window, scope_path,
                excluded_paths=uncertain_paths,
                deadline=deadline, cancel_event=cancel_event,
            )
            if _search_limit_reached(deadline, cancel_event):
                return deadline_result("fts5")
            fts_result = (
                fts_raw if isinstance(fts_raw, dict)
                else {"status": "MATCHES_FOUND" if fts_raw else "MATCHES_EMPTY", "candidates": fts_raw}
            )
            candidates = visible(fts_result["candidates"])
            fallback_used = False
            if not candidates:
                lexical_backend = "token_overlap"
                try:
                    candidates = visible(self._search_token_overlap(
                        query, workspace, lexical_window, scope_path,
                        excluded_paths=uncertain_paths, deadline=deadline, cancel_event=cancel_event,
                    ))
                except TimeoutError:
                    return deadline_result("token_overlap")
                fallback_used = True
            results = [
                {
                    "path": c["path"],
                    "chunk_no": c["chunk_no"],
                    "text": c.get("text", ""),
                    "content_hash": c.get("content_hash", ""),
                    "score": float(c.get("fts_score", 0.5)),
                }
                for c in distinct_lexical(candidates)
            ]
            window_exhausted = len(candidates) >= lexical_window and len(results) < top_k
            if lexical_only:
                return {
                    "success": True,
                    "workspace": workspace,
                    "results": results,
                    **({"lexical_candidate_window_exhausted": True} if window_exhausted else {}),
                    "retrieval_mode": "lexical",
                    "lexical_backend": lexical_backend,
                    "degraded": bool(uncertain_paths),
                    "fully_indexed": not bool(uncertain_paths),
                    **({"fallback": "source_read_uncertain"} if uncertain_paths else {}),
                    "component_status": {"fts": fts_result["status"]},
                    "fallback_used": fallback_used,
                }
            return {
                "success": True,
                "workspace": workspace,
                "results": results,
                **({"lexical_candidate_window_exhausted": True} if window_exhausted else {}),
                "degraded": True,
                "fallback": "source_read_uncertain" if uncertain_paths else "bm25_fts",
                "retrieval_mode": "lexical_fallback",
                "lexical_backend": lexical_backend,
                "component_status": {
                    "fts": fts_result["status"],
                    "lexical_fallback": "FALLBACK_USED" if fallback_used else "not_used",
                },
                "fallback_used": fallback_used,
                "reason": failure_code,
                **({"reindex_required": True} if document_route_mismatch else {}),
                **failure_fields,
            }
        query_vec = variant_vectors[0] if variant_vectors is not None else query_result["embeddings"][0]
        alternate_vec = variant_vectors[1] if variant_vectors is not None else None
        embedding_space = self._embedding_space_id(query_result)
        embedding_space_resolved = self._embedding_space_is_resolved(query_result)
        stored_embedding_space: str | None = None
        stored_embedding_space_read = False
        fallbacks: list[str] = []
        if uncertain_paths:
            fallbacks.append("source_read_uncertain")
        if query_result.get("degraded"):
            fallbacks.append(str(query_result.get("fallback") or "embedding_backend"))

        rag_cfg = self.config.get("rag", {})
        configured_candidates = int(rag_cfg.get("hybrid_candidates", rag_cfg.get("candidate_pool", 32)))
        candidate_limit = max(16, top_k) if managed else min(
            _MAX_RETRIEVAL_CANDIDATES, max(16, top_k, configured_candidates)
        )
        query_dim = len(query_vec) if isinstance(query_vec, (list, tuple)) else int(getattr(query_vec, "size", 0))
        configured_batch = int(rag_cfg.get("search_batch_size", 512))
        batch_size = min(8192, max(32, configured_batch))
        if query_dim > 0:
            batch_size = min(batch_size, max(32, (1024 * 1024) // query_dim))
        best: list[tuple[float, tuple[int, ...], int, tuple[int, ...], dict[str, Any]]] = []
        rows_seen = 0
        try:
            import numpy
        except Exception:
            np = None
        else:
            np = numpy

        centroid_index = None
        # Workspace-wide centroids cannot guarantee coverage after a path
        # scope or read-uncertainty exclusion is applied. Keep those queries
        # exact so the prefilter cannot hide their only matching chunks.
        if (
            _CENTROID_FILTER_ENABLED
            and not managed
            and np is not None
            and embedding_space_resolved
            and not scope_path
            and not uncertain_paths
        ):
            try:
                centroid_index = self._centroid_index_for_search(
                    workspace, embedding_space, query_vec, qualified_document_routes,
                    deadline=deadline, cancel_event=cancel_event,
                )
            except Exception:
                centroid_index = None

        if np is not None:
            q = np.asarray(query_vec, dtype=np.float32).reshape(-1)
            dimension = int(q.size)
            q_norm = float(np.linalg.norm(q))
            if q_norm > 1e-9:
                q = q / q_norm
            else:
                q = np.zeros(dimension, dtype=np.float32)
            if alternate_vec is not None:
                alternate_q = np.asarray(alternate_vec, dtype=np.float32)
                alternate_q /= float(np.linalg.norm(alternate_q))

        def offer(row: Any, score: float) -> None:
            if "*" in uncertain_paths or str(row[0]) in uncertain_paths:
                return
            score = float(score)
            if not math.isfinite(score):
                score = 0.0
            # Only a strictly lower score cannot win, regardless of ties.
            if len(best) >= candidate_limit and score < best[0][0]:
                return
            item = {
                "path": row[0], "chunk_no": row[1], "content_hash": row[3],
                "embedding_score": score,
            }
            entry = (
                score,
                _reverse_text_order(str(row[0])),
                -int(row[1]),
                _reverse_text_order(str(row[3] or "")),
                item,
            )
            if len(best) < candidate_limit:
                heapq.heappush(best, entry)
            elif entry[:4] > best[0][:4]:
                heapq.heapreplace(best, entry)

        with closing(self._connect()) as con, ExitStack() as scan_resources:
            # Keep one read snapshot. Stream the file-driven scan to avoid
            # repeating index seeks and query setup for every batch.
            path_filter = self._search_path_exclusion(con, uncertain_paths, "path")
            con.execute("BEGIN")
            scope_params = _literal_scope_path_params(scope_path) if scope_path else None
            centroid_active = False
            if centroid_index is not None:
                centroid_generation, centroid_rows = centroid_index
                if self._workspace_index_generation(con, workspace) == centroid_generation:
                    con.execute(
                        "CREATE TEMP TABLE IF NOT EXISTS rag_centroid_candidates "
                        "(path TEXT NOT NULL, chunk_no INTEGER NOT NULL, PRIMARY KEY(path,chunk_no)) WITHOUT ROWID"
                    )
                    con.execute("DELETE FROM rag_centroid_candidates")
                    con.executemany(
                        "INSERT OR IGNORE INTO rag_centroid_candidates(path,chunk_no) VALUES(?,?)",
                        centroid_rows,
                    )
                    centroid_active = True
            last_path: str | None = None
            last_chunk_no: int | None = None
            last_rowid: int | None = None
            # Large ordinary scans qualify routes per file before loading chunks.
            # Keep scoped, uncertain, centroid and managed scans on their existing
            # identity-preserving paths. Probe only a bounded covering index.
            ordinary_scan = not managed and not scope_path and not uncertain_paths and not centroid_active
            file_scan = ordinary_scan and con.execute(
                "SELECT 1 FROM chunks INDEXED BY idx_chunks_workspace "
                "WHERE workspace=? LIMIT 1 OFFSET ?",
                (workspace, _FILE_DRIVEN_SCAN_MIN_CHUNKS - 1),
            ).fetchone() is not None
            rowid_scan = ordinary_scan and not file_scan
            if _search_limit_reached(deadline, cancel_event):
                return deadline_result("vector_setup")
            try:
                route_sql = self._document_route_sql(
                    con, "f", qualified_document_routes,
                    deadline=deadline, cancel_event=cancel_event,
                )
            except TimeoutError:
                return deadline_result("document_routes")
            file_cursor = None
            vector_timing = {"sql_fetch_seconds": 0.0, "decode_score_seconds": 0.0,
                             "rows_fetched": 0, "fetch_batches": 0}
            while True:
                if vector_score_started is not None:
                    vector_timing["decode_score_seconds"] += time.perf_counter() - vector_score_started
                    vector_score_started = None
                if _search_limit_reached(deadline, cancel_event):
                    return deadline_result("vector_scan")
                predicates = ["workspace=?", "embedding_space=?", "embedding_space<>''"]
                params: list[Any] = [workspace, embedding_space]
                predicates.append(
                    "EXISTS (SELECT 1 FROM files f WHERE f.workspace=chunks.workspace "
                    "AND f.path=chunks.path "
                    "AND (" + route_sql + "))"
                )
                if centroid_active:
                    predicates.append(
                        "EXISTS (SELECT 1 FROM rag_centroid_candidates cc "
                        "WHERE cc.path=chunks.path AND cc.chunk_no=chunks.chunk_no)"
                    )
                if path_filter:
                    predicates.append(path_filter.removeprefix(" AND "))
                if scope_params is not None:
                    predicates.append("(path=? OR path LIKE ? ESCAPE '!')")
                    params.extend(scope_params)
                if rowid_scan and last_rowid is not None:
                    predicates.append("chunks.rowid < ?")
                    params.append(last_rowid)
                elif not rowid_scan and last_path is not None:
                    # Seek into the composite index. The expanded OR scans
                    # all preceding chunks again on each page in SQLite.
                    predicates.append("(path, chunk_no) > (?, ?)")
                    params.extend((last_path, last_chunk_no))
                fetch_started = time.perf_counter()
                scan_source = (
                    "chunks AS chunks INDEXED BY idx_chunks_workspace" if rowid_scan else "chunks AS chunks"
                )
                scan_rowid = ", chunks.rowid" if rowid_scan else ""
                scan_order = "chunks.rowid DESC" if rowid_scan else "path, chunk_no"
                if file_scan:
                    # CROSS JOIN fixes the loop order. Seek files by path and
                    # chunks by (workspace, space, path), avoiding per-chunk
                    # file/route lookups. Keep the same read transaction.
                    file_predicates = [
                        "f.workspace=?", "chunks.workspace=f.workspace",
                        "chunks.embedding_space=?", "chunks.embedding_space<>''",
                        "chunks.path=f.path", "(" + route_sql + ")",
                    ]
                    file_params: list[Any] = [workspace, embedding_space]
                    sql = (
                        "SELECT chunks.path, chunks.chunk_no, chunks.embedding, chunks.content_hash "
                        "FROM files AS f CROSS JOIN chunks AS chunks INDEXED BY idx_chunks_embedding_space "
                        "WHERE " + " AND ".join(file_predicates) +
                        " ORDER BY f.path, chunks.chunk_no"
                    )
                    bindings = tuple(file_params)
                else:
                    sql = (
                        "SELECT chunks.path, chunks.chunk_no, chunks.embedding, chunks.content_hash" + scan_rowid
                        + " FROM " + scan_source + " WHERE " + " AND ".join(predicates)
                        + " ORDER BY " + scan_order + " LIMIT ?"
                    )
                    bindings = (*params, batch_size)
                try:
                    if file_scan:
                        con.set_progress_handler(lambda: int(_search_limit_reached(deadline, cancel_event)), 1000)
                    if file_scan:
                        if file_cursor is None:
                            file_cursor = con.execute(sql, bindings)
                            scan_resources.callback(file_cursor.close)
                        cursor = file_cursor
                    else:
                        cursor = con.execute(sql, bindings)
                    try:
                        batch = cursor.fetchmany(batch_size)
                    finally:
                        if not file_scan:
                            cursor.close()
                except sqlite3.OperationalError:
                    if _search_limit_reached(deadline, cancel_event):
                        return deadline_result("vector_scan")
                    raise
                finally:
                    if file_scan:
                        con.set_progress_handler(None, 0)
                vector_timing["sql_fetch_seconds"] += time.perf_counter() - fetch_started
                vector_timing["fetch_batches"] += 1
                vector_timing["rows_fetched"] += len(batch)
                if _search_limit_reached(deadline, cancel_event):
                    return deadline_result("vector_scan")
                if not batch:
                    break
                vector_score_started = time.perf_counter()
                rows_seen += len(batch)
                if rowid_scan:
                    last_rowid = int(batch[-1][4])
                else:
                    last_path, last_chunk_no = str(batch[-1][0]), int(batch[-1][1])

                if np is not None:
                    if all(isinstance(row[2], (bytes, memoryview)) and len(row[2]) == dimension * 4 for row in batch):
                        packed = b"".join(bytes(row[2]) for row in batch)
                        matrix = np.frombuffer(packed, dtype=np.float32).reshape(len(batch), dimension)
                    else:
                        matrix = np.zeros((len(batch), dimension), dtype=np.float32)
                        for index, row in enumerate(batch):
                            raw = row[2]
                            try:
                                if isinstance(raw, (bytes, memoryview)):
                                    vector = np.frombuffer(raw, dtype=np.float32)
                                elif isinstance(raw, str):
                                    vector = np.asarray(json.loads(raw), dtype=np.float32).reshape(-1)
                                else:
                                    continue
                                if vector.size == dimension:
                                    matrix[index] = vector
                            except (TypeError, ValueError, OverflowError, json.JSONDecodeError):
                                continue
                    if managed and (not np.isfinite(matrix).all()
                                    or not np.all(np.isclose(np.einsum("ij,ij->i",matrix,matrix), 1.0, rtol=0.01))):
                        return {"success":False,"workspace":workspace,"results":[],"degraded":True,
                                "fully_indexed":False,"error_code":"structural_vector_invalid"}
                    if alternate_vec is not None:
                        # Both exact scores use the same immutable matrix.
                        # Each scoring call owns its output norm array.
                        row_norms = np.linalg.norm(matrix, axis=1)
                        scores = _fine_cosine_scores(matrix, q, row_norms.copy())
                        scores = np.maximum(scores, _fine_cosine_scores(matrix, alternate_q, row_norms))
                        del row_norms
                    else:
                        scores = _fine_cosine_scores(matrix, q)
                    # The complete batch has already been scored and validated.
                    # Equal (or unordered) maxima must still use the existing
                    # deterministic path/chunk/hash tie selection.
                    if len(best) >= candidate_limit and float(np.max(scores)) < best[0][0]:
                        continue
                    local_count = min(candidate_limit, len(batch))
                    if local_count < len(batch):
                        kth = len(batch) - local_count
                        partition = np.argpartition(scores, kth)
                        cutoff = scores[partition[kth]]
                        above = np.flatnonzero(scores > cutoff)
                        tied = np.flatnonzero(scores == cutoff)
                        remaining = local_count - len(above)
                        if tied.size > remaining:
                            tie_paths = np.asarray([str(batch[int(index)][0]) for index in tied], dtype=np.str_)
                            tie_chunks = np.fromiter(
                                (int(batch[int(index)][1]) for index in tied), dtype=np.int64, count=len(tied)
                            )
                            tie_hashes = np.asarray(
                                [str(batch[int(index)][3] or "") for index in tied], dtype=np.str_
                            )
                            tie_order = np.lexsort((tie_hashes, tie_chunks, tie_paths))
                            tied = tied[tie_order[:remaining]]
                        candidate_indices = np.concatenate((above, tied))
                    else:
                        candidate_indices = np.arange(len(batch), dtype=np.intp)
                    for index in candidate_indices:
                        offer(batch[int(index)], float(scores[int(index)]))
                else:
                    import struct

                    for index, row in enumerate(batch):
                        raw = row[2]
                        vector = []
                        try:
                            if isinstance(raw, (bytes, memoryview)) and len(raw) % 4 == 0:
                                vector = struct.unpack(f"{len(raw) // 4}f", raw)
                            elif isinstance(raw, str):
                                vector = [float(value) for value in json.loads(raw)]
                            else:
                                vector = []
                            score = self._cosine(query_vec, vector) if len(vector) == len(query_vec) else 0.0
                            if alternate_vec is not None and len(vector) == len(alternate_vec):
                                score = max(score, self._cosine(alternate_vec, vector))
                        except (TypeError, ValueError, OverflowError, struct.error, json.JSONDecodeError):
                            score = 0.0
                        if managed and (len(vector)!=len(query_vec) or not all(math.isfinite(v) for v in vector)
                                        or not math.isclose(math.fsum(v*v for v in vector),1.0,rel_tol=0.01)):
                            return {"success":False,"workspace":workspace,"results":[],"degraded":True,
                                    "fully_indexed":False,"error_code":"structural_vector_invalid"}
                        offer(row, score)
            has_stale_embedding_rows = self._workspace_has_stale_vectors(con, workspace, embedding_space)
            if _search_limit_reached(deadline, cancel_event):
                return deadline_result("vector_metadata")
            can_repair_metadata = not managed and embedding_space_resolved and rows_seen > 0 and not has_stale_embedding_rows
            if can_repair_metadata:
                try:
                    stored_embedding_space = self._stored_workspace_embedding_space(con, workspace)
                    stored_embedding_space_read = True
                except sqlite3.Error:
                    pass

        if can_repair_metadata:
            try:
                if not stored_embedding_space_read or stored_embedding_space != embedding_space:
                    with closing(self._connect()) as con, write_transaction(
                        con, max_duration_seconds=5.0, rollback_label="RAG embedding metadata"
                    ):
                        if (self._stored_workspace_embedding_space(con, workspace) != embedding_space
                                and self._workspace_has_vectors_in_space(con, workspace, embedding_space)
                                and not self._workspace_has_stale_vectors(con, workspace, embedding_space)):
                            self._store_workspace_embedding_space(con, workspace, embedding_space)
            except sqlite3.Error:
                fallbacks.append("embedding_space_metadata")

        if has_stale_embedding_rows:
            if managed:
                return {"success":False,"workspace":workspace,"results":[],"degraded":True,
                        "fully_indexed":False,"error_code":"structural_embedding_space_mismatch",
                        "reindex_required":True,"reindex_scheduled":False}
            fallbacks.append("embedding_space_rebuild_pending")

        if rows_seen == 0:
            fallback_label = "source_read_uncertain" if uncertain_paths else ("embedding_space_mismatch" if has_stale_embedding_rows else None)
            if not semantic_only:
                lexical_backend = "fts5"
                fts_raw = self._search_fts_candidates(
                    query, workspace, lexical_window, scope_path,
                    excluded_paths=uncertain_paths,
                    deadline=deadline, cancel_event=cancel_event,
                )
                if _search_limit_reached(deadline, cancel_event):
                    return deadline_result("fts5")
                fts_result = (
                    fts_raw if isinstance(fts_raw, dict)
                    else {"status": "MATCHES_FOUND" if fts_raw else "MATCHES_EMPTY", "candidates": fts_raw}
                )
                candidates = visible(fts_result["candidates"])
                fallback_used = False
                if not candidates:
                    lexical_backend = "token_overlap"
                    try:
                        candidates = visible(self._search_token_overlap(
                            query, workspace, lexical_window, scope_path,
                            excluded_paths=uncertain_paths, deadline=deadline, cancel_event=cancel_event,
                        ))
                    except TimeoutError:
                        return deadline_result("token_overlap")
                    fallback_used = True
                if candidates:
                    results = [
                        {
                            "path": c["path"],
                            "chunk_no": c["chunk_no"],
                            "text": c.get("text", ""),
                            "content_hash": c.get("content_hash", ""),
                            "score": float(c.get("fts_score", 0.5)),
                        }
                        for c in distinct_lexical(candidates)
                    ]
                    resp = {
                        "success": True,
                        "workspace": workspace,
                        "results": results,
                        **({"lexical_candidate_window_exhausted": True}
                           if len(candidates) >= lexical_window and len(results) < top_k else {}),
                        "degraded": True,
                        "fallback": fallback_label or "bm25_fts",
                        "retrieval_mode": "lexical_fallback",
                        "lexical_backend": lexical_backend,
                        "component_status": {
                            "fts": fts_result["status"],
                            "lexical_fallback": "FALLBACK_USED" if fallback_used else "not_used",
                        },
                        "fallback_used": fallback_used,
                    }
                    if has_stale_embedding_rows:
                        resp["reindex_required"] = True
                        if embedding_space_resolved:
                            resp["embedding_space_id"] = embedding_space
                    return {**resp, **vector_timing_metadata()}
            if uncertain_paths:
                return {
                    **vector_timing_metadata(),
                    "success": True, "workspace": workspace, "results": [],
                    "degraded": True, "fallback": "source_read_uncertain",
                    "reason": "source files could not be read during indexing",
                }
            if has_stale_embedding_rows:
                return {
                    **vector_timing_metadata(),
                    "success": True, "workspace": workspace, "results": [], "degraded": True,
                    "fallback": "embedding_space_mismatch",
                    "reason": "indexed vectors do not match the query embedding space",
                    "reindex_required": True,
                    **({"embedding_space_id": embedding_space} if embedding_space_resolved else {}),
                }
            return {"success": True, "workspace": workspace, "results": [], "warning": "workspace has no matching indexed chunks", **vector_timing_metadata()}

        candidates = [
            entry[4]
            for entry in sorted(
                best,
                key=lambda item: (
                    -item[0], str(item[4]["path"]), int(item[4]["chunk_no"]), str(item[4]["content_hash"] or "")
                ),
            )
        ]

        # Deterministic Hybrid Fusion: combine dense vector hits and FTS5 BM25
        # hits using intent-aware weighted Reciprocal Rank Fusion (RRF), plus
        # bounded exact-symbol/path/heading boosts and deduplication.
        fts_raw = (
            {"status": "NOT_REQUESTED", "candidates": []}
            if semantic_only
            else self._search_fts_candidates(query, workspace, candidate_limit, scope_path, embedding_space, uncertain_paths,
                                             **({"deadline":deadline,"cancel_event":cancel_event} if managed else {}))
        )
        fts_result = (
            fts_raw if isinstance(fts_raw, dict)
            else {"status": "MATCHES_FOUND" if fts_raw else "MATCHES_EMPTY", "candidates": fts_raw}
        )
        fts_candidates = visible(fts_result["candidates"])
        fts_failed = fts_result["status"] not in {"NOT_REQUESTED", "MATCHES_FOUND", "MATCHES_EMPTY"}
        if fts_failed:
            fallbacks.append(f"fts_{fts_result['status'].lower().replace('/', '_')}")

        intent_weights = classify_query_intent(query)
        candidates = _fuse_retrieval_rankings(
            candidates,
            fts_candidates,
            weights=intent_weights,
            limit=candidate_limit,
        )

        # Batch-hydrate missing chunk text (avoids N+1 SQLite round trips).
        needed_keys = list({
            (c["path"], int(c["chunk_no"]))
            for c in candidates
            if "text" not in c or not c.get("text")
        })
        if needed_keys:
            hydrated: dict[tuple[str, int], str] = {}
            with closing(self._connect()) as con:
                for batch in sqlite_batches(needed_keys):
                    clauses = " OR ".join("(path=? AND chunk_no=?)" for _ in batch)
                    params: list[Any] = [workspace]
                    for chunk_path, chunk_no in batch:
                        params.extend((chunk_path, chunk_no))
                    for row_path, row_no, row_text in con.execute(
                        f"SELECT path, chunk_no, text FROM chunks WHERE workspace=? AND ({clauses})",
                        params,
                    ).fetchall():
                        hydrated[(str(row_path), int(row_no))] = str(row_text or "")
            for c in candidates:
                if "text" not in c or not c.get("text"):
                    c["text"] = hydrated.get((c["path"], int(c["chunk_no"])), "")

        # Bounded deterministic boost for exact identifiers, file paths, and headings.
        if not semantic_only and candidates:
            score_candidate = prepare_deterministic_boost(query)
            for c in candidates:
                boost = score_candidate(str(c.get("path", "")), str(c.get("text", "")))
                c["hybrid_boost"] = round(boost, 4)
                c["hybrid_score"] = float(c.get("rrf_score", 0.0)) * boost
            candidates = sorted(
                candidates,
                key=lambda item: (
                    -float(item.get("hybrid_score", item.get("rrf_score", 0.0))),
                    str(item.get("path", "")),
                    int(item.get("chunk_no", 0)),
                    str(item.get("content_hash", "")),
                ),
            )
            if not managed:
                candidates = deduplicate_candidates(candidates, max(top_k, candidate_limit), near_dup_hamming=3, query=query)
            else:
                candidates = candidates[:max(top_k, candidate_limit)]
        elif candidates and not managed:
            candidates = deduplicate_candidates(candidates, max(top_k, candidate_limit), near_dup_hamming=3, query=query)

        graphrag_enriched = False
        try:
            repository_id = self._get_workspace_repository_id(workspace)
            state_dir = Path(self.config.get("server", {}).get("state_dir", "state")).resolve()
            state_db = state_dir / "agent_state.sqlite"
            if repository_id and state_db.is_file():
                con_state = connect_sqlite(state_db)
                try:
                    cur_rel = con_state.cursor()
                    relation_cache: dict[tuple[str, str], list[Any]] = {}
                    for c in candidates[:top_k]:
                        c_text = c.get("text", "")
                        words = set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{3,}\b", c_text[:1000]))
                        if not words:
                            continue
                        matched_rels: list[dict[str, Any]] = []
                        for w in list(words)[:15]:
                            if _search_limit_reached(deadline, cancel_event):
                                return deadline_result("result_assembly")
                            rows_rel = _cached_graph_relations(cur_rel, w, repository_id, relation_cache)
                            for r_row in rows_rel:
                                matched_rels.append({
                                    "source": r_row[0], "relation": r_row[1], "target": r_row[2], "weight": float(r_row[3]),
                                })
                            # The response exposes only this ordered prefix.
                            # Keep the existing per-word scoped query and row
                            # validation, but do not fetch later discarded rows.
                            if len(matched_rels) >= 5:
                                break
                        if matched_rels:
                            c["graph_relations"] = matched_rels[:5]
                            graphrag_enriched = True
                finally:
                    con_state.close()
        except Exception:
            pass

        if _search_limit_reached(deadline, cancel_event):
            return deadline_result("result_assembly")
        return {
            "success": True,
            "workspace": workspace,
            "degraded": bool(fallbacks),
            "fallback": fallbacks[0] if fallbacks else None,
            "fallbacks": fallbacks,
            "component_status": {
                "fts": fts_result["status"],
                "lexical_fallback": "FALLBACK_USED" if fts_failed else "not_used",
            },
            "fallback_used": bool(fallbacks) or fts_failed,
            "reindex_required": has_stale_embedding_rows,
            **({"embedding_space_id": embedding_space} if has_stale_embedding_rows and embedding_space_resolved else {}),
            **vector_timing_metadata(),
            **({"vector_rows_scored":rows_seen,"vector_scan_complete":not bool(uncertain_paths) and not has_stale_embedding_rows} if managed else {}),
            **({"semantic_query_variant_count": 2, "semantic_variant_protocol": variant_protocol}
               if alternate_vec is not None else {}),
            "hybrid": is_hybrid,
            "intent_weights": intent_weights,
            "graphrag_enriched": graphrag_enriched,
            "results": candidates[:top_k],
        }

