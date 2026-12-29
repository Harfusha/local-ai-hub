from __future__ import annotations

from contextlib import closing
import heapq
import importlib
import json
import math
from pathlib import Path
import re
import sqlite3
import time
from threading import Event
from typing import Any, TypedDict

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
    _MAX_RERANK_CANDIDATES,
)
from .rag_search_helpers import _literal_scope_path_params, _search_limit_reached
from .rag_outcomes import unconfirmed_embedding_result
from .search_modes import search_execution_stopped
from .sqlite_support import connect_sqlite, write_transaction


RAGStore = None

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


class _RerankOptions(TypedDict, total=False):
    top_k: int
    priority: int
    allow_cpu_fallback: bool
    cancel_event: Event
    deadline: float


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

    def _search_uncached(self, query: str, workspace: str, top_k: int = 8, use_reranker: bool = True, priority: int = 3, scope_path: str | None = None, deadline: float | None = None, cancel_event: Any | None = None, *, lexical_only: bool = False, semantic_only: bool = False, embedding_query: str | None = None, embedding_language: str | None = None, allow_cpu_fallback: bool = True, embedding_query_variants: tuple[str, str] | None = None) -> dict[str, Any]:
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
        collector = getattr(getattr(self, "reranker", None), "training_collector", None)
        capture_root = None
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            # Use the same DB snapshot as the returned candidate rows; no raw client
            # root or workspace alias grants authority to capture content.
            if collector and collector.retrieval_capture_enabled and collector.capture_query_allowed(query):
                try:
                    binding = con.execute(
                        "SELECT value FROM rag_meta WHERE key=?",
                        (self._workspace_root_identity_key(workspace),),
                    ).fetchone()
                    if binding is not None:
                        capture_root = next((root for root in collector.personal_roots
                                             if self._project_root_identity(root) == binding[0]), None)
                except (OSError, sqlite3.Error, ValueError):
                    capture_root = None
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

        def deadline_result(stage: str) -> dict[str, Any]:
            cancelled = cancel_event is not None and cancel_event.is_set()
            code = "cancelled" if cancelled else "deadline_exceeded"
            return {
                "success": False, "workspace": workspace, "results": [],
                "cancelled": cancelled, "timed_out": not cancelled, "fully_indexed": False,
                "degraded": True, "fallback": code, "error_code": code, "fallbacks": [code],
                "reason": "search was cancelled" if cancelled else "search deadline was exceeded",
                "component_status": {"stopped_at": stage},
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
        # The existing cross-encoder can cover at most 64 windows (up to
        # four per candidate). Larger requested pages receive the exact
        # retrieval rank, not a silently truncated or mixed rerank page.
        managed_rerank_budget_skipped = managed and use_reranker and top_k > 16
        candidate_limit = max(16, top_k) if managed else (
            max(top_k, min(_MAX_RERANK_CANDIDATES, max(16, int(rag_cfg.get("rerank_candidates", 16)))))
            if not use_reranker else min(_MAX_RERANK_CANDIDATES, max(16, int(rag_cfg.get("rerank_candidates", 16))))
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

        with closing(self._connect()) as con:
            # Keep one read snapshot across keyset batches, but close each SQL
            # cursor before vector parsing/scoring so the statement VM is idle.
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
            if _search_limit_reached(deadline, cancel_event):
                return deadline_result("vector_setup")
            try:
                route_sql = self._document_route_sql(
                    con, "f", qualified_document_routes,
                    deadline=deadline, cancel_event=cancel_event,
                )
            except TimeoutError:
                return deadline_result("document_routes")
            while True:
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
                if last_path is not None:
                    # Seek into the composite index. The expanded OR scans
                    # all preceding chunks again on each page in SQLite.
                    predicates.append("(path, chunk_no) > (?, ?)")
                    params.extend((last_path, last_chunk_no))
                cursor = con.execute(
                    "SELECT chunks.path, chunks.chunk_no, chunks.embedding, chunks.content_hash FROM chunks AS chunks WHERE "
                    + " AND ".join(predicates)
                    + " ORDER BY path, chunk_no LIMIT ?",
                    (*params, batch_size),
                )
                try:
                    batch = cursor.fetchmany(batch_size)
                finally:
                    cursor.close()
                if _search_limit_reached(deadline, cancel_event):
                    return deadline_result("vector_scan")
                if not batch:
                    break
                rows_seen += len(batch)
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
                    return resp
            if uncertain_paths:
                return {
                    "success": True, "workspace": workspace, "results": [],
                    "degraded": True, "fallback": "source_read_uncertain",
                    "reason": "source files could not be read during indexing",
                }
            if has_stale_embedding_rows:
                return {
                    "success": True, "workspace": workspace, "results": [], "degraded": True,
                    "fallback": "embedding_space_mismatch",
                    "reason": "indexed vectors do not match the query embedding space",
                    "reindex_required": True,
                    **({"embedding_space_id": embedding_space} if embedding_space_resolved else {}),
                }
            return {"success": True, "workspace": workspace, "results": [], "warning": "workspace has no matching indexed chunks"}

        candidates = [
            entry[4]
            for entry in sorted(
                best,
                key=lambda item: (
                    -item[0], str(item[4]["path"]), int(item[4]["chunk_no"]), str(item[4]["content_hash"] or "")
                ),
            )
        ]

        # Hybrid search: combine vector candidates with FTS5 keyword hits via Reciprocal Rank Fusion (RRF)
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

        is_hybrid = bool(fts_candidates)
        if is_hybrid:
            k_rrf = 60.0
            combined: dict[tuple[str, int], dict[str, Any]] = {}
            for rank, c in enumerate(candidates):
                ckey = (c["path"], c["chunk_no"])
                item = dict(c)
                item["rrf_score"] = 1.0 / (k_rrf + rank + 1)
                combined[ckey] = item

            for rank, c in enumerate(fts_candidates):
                ckey = (c["path"], c["chunk_no"])
                rrf_delta = 1.0 / (k_rrf + rank + 1)
                if ckey in combined:
                    combined[ckey]["rrf_score"] += rrf_delta
                    combined[ckey]["fts_score"] = c.get("fts_score", 0.0)
                else:
                    item = dict(c)
                    item["rrf_score"] = rrf_delta
                    item["embedding_score"] = 0.0
                    combined[ckey] = item

            candidates = sorted(
                combined.values(),
                key=lambda item: (
                    -float(item.get("rrf_score", 0.0)), str(item.get("path", "")),
                    int(item.get("chunk_no", 0)), str(item.get("content_hash", "")),
                ),
            )
            candidates = candidates[:candidate_limit]

        # Hydrate text for winning candidates from DB
        needed_map: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for c in candidates:
            if "text" not in c or not c.get("text"):
                needed_map.setdefault((c["path"], c["chunk_no"]), []).append(c)
        if needed_map:
            with closing(self._connect()) as con:
                for (chunk_path, chunk_no), target_candidates in needed_map.items():
                    txt_row = con.execute(
                        "SELECT text FROM chunks WHERE workspace=? AND path=? AND chunk_no=?",
                        (workspace, chunk_path, chunk_no),
                    ).fetchone()
                    chunk_text = str(txt_row[0]) if txt_row else ""
                    for c in target_candidates:
                        c["text"] = chunk_text

        if managed and use_reranker and not managed_rerank_budget_skipped:
            from .rag_structural_retrieval import managed_candidates, managed_reranker_route
            rr_route = managed_reranker_route(self.reranker)
            if rr_route is not None:
                try:
                    structural = managed_candidates(self,workspace,candidates)
                except (RuntimeError, ValueError, sqlite3.Error):
                    return {"success":False,"workspace":workspace,"results":[],"degraded":True,
                            "fully_indexed":False,"error_code":"structural_evidence_changed"}
        reranked = False
        reranker_failed = False
        reranker_status = "NOT_REQUESTED" if not use_reranker else "NO_CANDIDATES"
        heuristic_fallback = False
        if managed_rerank_budget_skipped:
            reranker_status = "STRUCTURAL_WINDOW_BUDGET"
            fallbacks.append("reranker_window_budget")
        elif use_reranker and candidates:
            if _search_limit_reached(deadline, cancel_event):
                return deadline_result("candidate_selection")
            elif self.config.get("features", {}).get("reranker", True) and hasattr(self, "reranker") and self.reranker:
                reranker_device = str(
                    getattr(self.reranker, "active_device", None)
                    or getattr(self.reranker, "device", None)
                    or ""
                ).strip().lower()
                if reranker_device and reranker_device not in {"unknown", "none"} and (not managed or rr_route is not None):
                    try:
                        rerank_options: _RerankOptions = {
                            "top_k": top_k,
                            "priority": priority,
                            "allow_cpu_fallback": allow_cpu_fallback,
                        }
                        if cancel_event is not None:
                            rerank_options["cancel_event"] = cancel_event
                        if deadline is not None:
                            # Leave time to return the completed retrieval if
                            # the optional cross-encoder exhausts its budget.
                            remaining = max(0.0, deadline - time.perf_counter())
                            rerank_options["deadline"] = deadline - min(1.0, remaining * 0.1)
                        documents = [c.retrieval_text for c,_ in structural] if managed else [c["text"] for c in candidates]
                        code_rows: tuple[tuple[object, ...], ...] = ()
                        verified_indices: tuple[int, ...] = ()
                        if capture_root is not None:
                            try:
                                code_rows, verified_indices = self._capture_retrieval_bindings(
                                    collector, capture_root, workspace, candidates,
                                )
                            except Exception:
                                _observe_capture_skip(collector, "decision_unavailable")
                        stage_retrieval = bool(verified_indices)
                        # Keep full document ranking internally ONLY for an
                        # eligible scoped sample. The same scorer runs once.
                        if stage_retrieval:
                            rerank_options["top_k"] = len(candidates)
                        try:
                            if managed or rag_cfg.get("reranker_windowing") is True:
                                from .reranker_contracts import windowed_rerank

                                rr = windowed_rerank(self.reranker, (embedding_query or query) if managed else query, documents, **rerank_options)
                            else:
                                rr = self.reranker.rerank(query, documents, **rerank_options)
                        except AuxiliaryAdmissionError as exc:
                            # Preserve uncertain worker ownership through the same
                            # result handling used for returned reranker failures.
                            rr = exc.result()
                        if any(rr.get(flag) is True for flag in (
                            "outcome_unknown", "cleanup_unconfirmed", "in_progress",
                        )):
                            # The worker may still own a GPU lease. Do not mask
                            # an unsettled operation with a successful fallback.
                            return {
                                "success": False, "terminal": False, "retryable": False,
                                "outcome_unknown": True, "results": [], "reranked": False,
                                "error": "reranker completion is unconfirmed",
                                "error_code": "reranker_outcome_unknown",
                                **{key: rr[key] for key in (
                                    "cleanup_unconfirmed", "in_progress", "timed_out", "cancelled",
                                    "operation_not_started", "request_not_sent",
                                ) if type(rr.get(key)) is bool},
                            }
                        if cancel_event is not None and cancel_event.is_set():
                            return {
                                "success": False, "cancelled": True, "terminal": True,
                                "retryable": False, "error": "search cancelled while waiting for reranker",
                                "results": [], "reranked": False,
                            }
                        if rr.get("cancelled") is True:
                            return {
                                "success": False, "cancelled": True, "terminal": True,
                                "retryable": False, "error": rr.get("error") or "search cancelled",
                                "results": [], "reranked": False,
                            }
                        if rr.get("success"):
                            returned = rr.get("results")
                            expected_count = min(max(1, rerank_options["top_k"]), len(candidates))
                            if (not isinstance(returned, list) or len(returned) != expected_count
                                    or any(not isinstance(row, dict) or type(row.get("index")) is not int
                                           or not 0 <= row["index"] < len(candidates)
                                           or type(row.get("score")) not in (int, float)
                                           or not math.isfinite(row["score"]) for row in returned)
                                    or len({row["index"] for row in returned}) != len(returned)):
                                rr = {"success": False, "error_code": "reranker_scores_incomplete"}
                        if managed and rr.get("success"):
                            from .reranker_contracts import BGE_RERANKER
                            returned=rr.get("results")
                            if (rr_route is None or rr.get("model")!=BGE_RERANKER or str(rr.get("backend","")).casefold()!=rr_route[0]
                                    or str(rr.get("device","")).casefold()!=rr_route[1]
                                    or not isinstance(returned,list) or len(returned)!=min(rerank_options["top_k"],len(candidates))
                                    or any(type(r.get("index")) is not int or not 0<=r["index"]<len(candidates)
                                           or not isinstance(r.get("rerank_window"),dict) or not math.isfinite(float(r.get("score"))) for r in returned)
                                    or len({r["index"] for r in returned})!=len(returned)):
                                rr={"success":False,"error_code":"structural_reranker_identity_mismatch"}
                        if rr.get("success"):
                            if (stage_retrieval and capture_root is not None and collector is not None
                                    and not _search_limit_reached(deadline, cancel_event)):
                                try:
                                    # The indexed root is still authoritative after
                                    # scoring. A changed binding rejects the entire sample.
                                    with closing(self._connect()) as capture_con:
                                        current = capture_con.execute(
                                            "SELECT value FROM rag_meta WHERE key=?",
                                            (self._workspace_root_identity_key(workspace),),
                                        ).fetchone()
                                    if current is None or current[0] != self._project_root_identity(capture_root):
                                        _observe_capture_skip(collector, "workspace_binding_changed")
                                    else:
                                        collector.record_retrieval_candidate(capture_root, query, candidates, code_rows,
                                            rr["results"], {"model": rr.get("model"),
                                            "backend": rr.get("reranker_backend") or rr.get("backend"),
                                            "device": rr.get("reranker_device") or rr.get("device"),
                                            "ranking_protocol": "windowed" if managed or rag_cfg.get("reranker_windowing") is True else "direct",
                                            "query_variant": "embedding_query" if managed and embedding_query and embedding_query != query else "original"},
                                            verified_indices=verified_indices)
                                except Exception:
                                    _observe_capture_skip(collector, "decision_unavailable")
                            elif stage_retrieval:
                                _observe_capture_skip(collector, "deadline_or_cancelled")
                            ordered: list[dict[str, Any]] = []
                            for item in rr["results"][:top_k]:
                                base = dict(candidates[item["index"]])
                                base["rerank_score"] = item["score"]
                                if isinstance(item.get("rerank_window"), dict):
                                    base["rerank_window"] = item["rerank_window"]
                                ordered.append(base)
                            candidates = ordered
                            reranked = True
                            reranker_status = "OK"
                        else:
                            reranker_failed = True
                            code = rr.get("error_code")
                            reranker_status = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,80}", code) else "BACKEND_UNAVAILABLE"
                    except Exception as exc:
                        reranker_failed = True
                        reranker_status = "EXCEPTION_" + type(exc).__name__
                else:
                    reranker_status = "DEVICE_UNAVAILABLE"
            else:
                reranker_status = "DISABLED"

            if _search_limit_reached(deadline, cancel_event):
                return deadline_result("reranker")
            if not reranked:
                q_terms = [t.lower() for t in re.findall(r"\w+", query) if len(t) > 1]
                if q_terms:
                    for c in candidates:
                        h_score = float(c.get("rrf_score", c.get("embedding_score", 0.5)))
                        txt = str(c.get("text", "")).lower()
                        p_low = str(c.get("path", "")).lower()
                        if any(t in p_low for t in q_terms):
                            h_score *= 1.35
                        for t in q_terms:
                            if f"def {t}" in txt or f"class {t}" in txt or f"interface {t}" in txt:
                                h_score *= 1.5
                        if len(q_terms) >= 2 and all(t in txt for t in q_terms[:2]):
                            h_score *= 1.2
                        c["heuristic_rerank_score"] = round(h_score, 4)
                candidates = sorted(candidates, key=lambda x: x.get("heuristic_rerank_score", 0.0), reverse=True)
                heuristic_fallback = True

        if heuristic_fallback:
            fallbacks.append("heuristic_rerank")
        if reranker_failed:
            fallbacks.append("reranker")

        graphrag_enriched = False
        try:
            repository_id = self._get_workspace_repository_id(workspace)
            state_dir = Path(self.config.get("server", {}).get("state_dir", "state")).resolve()
            state_db = state_dir / "agent_state.sqlite"
            if repository_id and state_db.is_file():
                con_state = connect_sqlite(state_db)
                try:
                    cur_rel = con_state.cursor()
                    for c in candidates[:top_k]:
                        c_text = c.get("text", "")
                        words = set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{3,}\b", c_text[:1000]))
                        if not words:
                            continue
                        matched_rels: list[dict[str, Any]] = []
                        for w in list(words)[:15]:
                            rows_rel = cur_rel.execute(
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
                                (w, w, repository_id),
                            ).fetchall()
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
            "reranked": reranked,
            "degraded": bool(fallbacks),
            "fallback": fallbacks[0] if fallbacks else None,
            "fallbacks": fallbacks,
            "component_status": {
                "fts": fts_result["status"],
                "lexical_fallback": "FALLBACK_USED" if fts_failed else "not_used",
                "reranker": reranker_status,
            },
            "fallback_used": bool(fallbacks) or fts_failed,
            "reindex_required": has_stale_embedding_rows,
            **({"embedding_space_id": embedding_space} if has_stale_embedding_rows and embedding_space_resolved else {}),
            **({"vector_rows_scored":rows_seen,"vector_scan_complete":not bool(uncertain_paths) and not has_stale_embedding_rows} if managed else {}),
            **({"semantic_query_variant_count": 2, "semantic_variant_protocol": variant_protocol}
               if alternate_vec is not None else {}),
            "hybrid": is_hybrid,
            "graphrag_enriched": graphrag_enriched,
            "results": candidates[:top_k],
        }

