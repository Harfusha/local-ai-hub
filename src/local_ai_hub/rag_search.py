from __future__ import annotations

from contextlib import closing
import heapq
import importlib
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable, TypedDict

from .cache import stable_hash
from .rag_index import RAGIndexMixin
from .normalizer import normalize_query
from .rag_centroids import (
    _CENTROID_BUILD_LOCK,
    _centroid_cache_get,
    _centroid_cache_put,
    _centroid_threshold_reached,
)
from .rag_chunking import _fragment_hash
from .rag_constants import (
    ProjectPolicySyncError,
    RAG_CHUNKER_VERSION,
    _CENTROID_PROBES,
)
from .rag_search_helpers import (
    _literal_scope_path_params,
    _scope_path_index_bounds,
    _search_limit_reached,
    _semantic_embedding_query,
    fts_expanded_query_terms,
)
from .search_modes import stop_search, stopped_search_result
from .sqlite_support import sqlite_batches


# Bound by rag.py after composing the store from its mixins.
RAGStore: type[RAGSearchMixin] | None = None


class RAGFTSDeadlineExceeded(TimeoutError):
    """FTS execution was interrupted by the caller's deadline or cancellation."""


class _RetrievalOptions(TypedDict, total=False):
    lexical_only: bool
    semantic_only: bool
    embedding_query: str
    embedding_query_variants: tuple[str, str]
    embedding_language: str
    deadline: float | None
    cancel_event: Any | None


class RAGSearchMixin(RAGIndexMixin):
    def index_step(
        self,
        root: str,
        *,
        workspace: str | None = None,
        max_files: int = 2,
        should_yield: Any | None = None,
        dirty_paths: list[str] | None = None,
        document_languages: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        """Index only a few changed files so idle preprocessing stays preemptible.

        Each call commits independently. Repeated calls converge to the same state as
        :meth:`index`, while foreground work can take over between calls.
        """
        root_path = Path(root).resolve()
        if not root_path.exists() or not root_path.is_dir():
            return {"success": False, "error": f"root directory does not exist: {root_path}"}
        project_context = self.project_context(root_path)
        if not self._project_phase_allowed(project_context, "rag"):
            target_ws = workspace or self.workspace_id(str(root_path))
            removed = self.prune_missing(root, target_ws, [])
            return {
                "success": True, "workspace": target_ws,
                "skipped": True, "reason": "project phase disabled", "done": True,
                "removed_paths": removed,
                "processed_files": 0,
            }
        workspace = workspace or self.workspace_id(str(root_path))
        try:
            normalized_languages = self._document_languages(root_path, document_languages)
        except ValueError as exc:
            return {"success": False, "error_code": "invalid_document_language", "error": str(exc), "terminal": True, "retryable": False}
        with self._get_workspace_lock(workspace):
            try:
                self._sync_workspace_project_policy_identity(
                    root_path, workspace, project_context
                )
            except ProjectPolicySyncError as exc:
                return {"success": False, "error": str(exc), "retryable": exc.retryable}
            embedding_space = self._embedding_space_id()
            if callable(should_yield) and should_yield():
                return {"success": True, "workspace": workspace, "preempted": True, "done": False, "processed_files": 0}

            with closing(self._connect()) as con:
                old_rows = con.execute(
                    "SELECT f.path,f.mtime_ns,f.size,f.content_hash,f.source_hash,f.language,f.route_id,f.chunk_count "
                    "FROM files f WHERE f.workspace=? AND NOT EXISTS (SELECT 1 FROM rag_documents d "
                    "WHERE d.workspace=f.workspace AND d.path=f.path)",
                    (workspace,),
                ).fetchall()
                old_chunk_rows = con.execute(
                    "SELECT path,chunk_no,content_hash,embedding,embedding_space FROM chunks WHERE workspace=?",
                    (workspace,),
                ).fetchall()
                uncertain_retry_paths = self._workspace_read_uncertain_paths(con, workspace)
                stale_embedding_paths = {
                    str(row[0]).replace("\\", "/")
                    for row in old_chunk_rows
                    if str(row[4] or "") != embedding_space
                }
            old_files = {r[0]: {
                "mtime_ns": int(r[1]), "size": int(r[2]), "content_hash": r[3],
                "source_hash": r[4], "language": r[5], "route_id": r[6],
                "chunk_count": int(r[7]),
            } for r in old_rows}
            old_chunk_counts: dict[str, int] = {}
            for chunk_row in old_chunk_rows:
                path_key = str(chunk_row[0])
                old_chunk_counts[path_key] = old_chunk_counts.get(path_key, 0) + 1

            current_meta: dict[str, tuple[Path, int, int]] = {}
            for path in self._iter_files(root_path, project_context):
                try:
                    st = path.stat()
                    rel = str(path.relative_to(root_path)).replace("\\", "/")
                    current_meta[rel] = (path, int(st.st_mtime_ns), int(st.st_size))
                except OSError:
                    continue
            deleted = sorted(set(old_files) - set(current_meta))
            changed_all = [
                rel for rel, (_p, mt, sz) in current_meta.items()
                if rel not in old_files or old_files[rel]["mtime_ns"] != mt or old_files[rel]["size"] != sz
                or rel in stale_embedding_paths
                or rel in uncertain_retry_paths
                or old_files[rel]["chunk_count"] < 0
                or old_files[rel]["chunk_count"] != old_chunk_counts.get(rel, 0)
                or (
                    (normalized_languages[rel] if rel in normalized_languages else old_files[rel]["language"])
                    != old_files[rel]["language"]
                )
                or self._document_route_id(
                    self._embedding_retrieval_route(
                        "document",
                        language=(normalized_languages[rel] if rel in normalized_languages else old_files[rel]["language"]),
                    )
                    if (normalized_languages[rel] if rel in normalized_languages else old_files[rel]["language"])
                    else None
                ) != old_files[rel]["route_id"]
            ]
            norm_dirty: set[str] = set()
            if dirty_paths:
                for dp in dirty_paths:
                    try:
                        p_obj = Path(dp)
                        if p_obj.is_absolute():
                            norm_dirty.add(str(p_obj.relative_to(root_path)).replace("\\", "/"))
                        else:
                            norm_dirty.add(str(dp).replace("\\", "/"))
                    except Exception:
                        norm_dirty.add(str(dp).replace("\\", "/"))
            # Apply dirty priority after merging deletions, before the per-step limit.
            pending = sorted(
                set(changed_all) | set(deleted) | (norm_dirty & current_meta.keys()),
                key=lambda rel: (rel not in norm_dirty, rel),
            )
            selected = pending[: max(1, int(max_files))]
            selected_changed = [rel for rel in selected if rel in current_meta]
            selected_deleted = [rel for rel in selected if rel in deleted]
            staged = self.index_paths_step(
                str(root_path), workspace=workspace, paths=selected_changed,
                should_yield=should_yield, deleted_paths=selected_deleted,
                document_languages={path: normalized_languages[path] for path in selected_changed
                                    if path in normalized_languages},
            )
            if not staged.get("success"):
                return staged
            completed_paths = {
                str(path).replace("\\", "/") for path in staged.get("processed_paths", [])
            }
            # A successful publication applies the supplied deletions atomically.
            # index_paths_step reports processed writes but does not echo deletions.
            committed_deletions = [] if staged.get("preempted") else selected_deleted
            completed_paths.update(committed_deletions)
            remaining_paths = set(pending) - completed_paths
            remaining = len(remaining_paths)
            return {
                "success": True, "workspace": workspace,
                "preempted": bool(staged.get("preempted", False)),
                "done": remaining == 0 and not staged.get("preempted", False),
                "processed_files": len(staged.get("processed_paths", [])) + len(committed_deletions),
                "remaining_changed_files": remaining,
                "deleted_files": len(committed_deletions),
                "embedded_chunks": staged.get("embedded_chunks", 0),
                "reused_chunks": staged.get("reused_chunks", 0),
            }

    @staticmethod
    def _dot(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b))

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        if len(a) != len(b):
            return 0.0
        if not all(math.isfinite(value) for value in (*a, *b)):
            return 0.0
        dot_product = (RAGStore or RAGSearchMixin)._dot
        dot = dot_product(a, b)
        na = math.sqrt(dot_product(a, a))
        nb = math.sqrt(dot_product(b, b))
        score = dot / (na * nb) if na and nb else 0.0
        return score if math.isfinite(score) else 0.0

    def _revision_from_connection(
        self, con: sqlite3.Connection, workspace: str, generation: int, now: float,
        publication: str | None,
    ) -> str:
        if publication is not None:
            return stable_hash({
                "index": self.index_fingerprint, "workspace": workspace,
                "generation": generation, "publication": publication,
            })
        if not hasattr(self, "_rev_cache"):
            self._rev_cache: dict[str, tuple[float, str, int]] = {}
            self._rev_lock = threading.Lock()
        with self._rev_lock:
            cached = self._rev_cache.get(workspace)
            if cached and now - cached[0] < 3.0 and cached[2] == generation:
                return cached[1]
        rows = con.execute(
            "SELECT path,content_hash,mtime_ns,size FROM files WHERE workspace=? ORDER BY path",
            (workspace,),
        ).fetchall()
        rev = stable_hash({"index": self.index_fingerprint, "generation": generation, "files": rows})
        with self._rev_lock:
            if len(self._rev_cache) > 256:
                oldest_keys = sorted(self._rev_cache.keys(), key=lambda k: self._rev_cache[k][0])[:128]
                for k in oldest_keys:
                    self._rev_cache.pop(k, None)
            self._rev_cache[workspace] = (now, rev, generation)
        return rev

    def revision(self, *, workspace: str) -> str:
        now = time.monotonic()
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            generation = self._workspace_index_generation(con, workspace)
            publication = self._workspace_publication(con, workspace, generation)
            return self._revision_from_connection(con, workspace, generation, now, publication)

    @staticmethod
    def _postprocess_search_payload(payload: dict[str, Any], top_k: int) -> dict[str, Any]:
        """Remove duplicate evidence after ranking without altering source text."""
        result = dict(payload)
        removed = 0
        limit = max(1, int(top_k))
        for list_key in ("results", "matches", "chunks", "evidence"):
            candidates = result.get(list_key)
            if not isinstance(candidates, list):
                continue
            seen: set[str] = set()
            unique: list[Any] = []
            for position, item in enumerate(candidates):
                if isinstance(item, dict):
                    identity = str(item.get("content_hash") or "")
                    if not identity:
                        text = item.get("text") or item.get("content") or item.get("excerpt")
                        identity = _fragment_hash(str(text)) if text else stable_hash(item)
                else:
                    identity = _fragment_hash(str(item))
                if identity in seen:
                    removed += 1
                    continue
                seen.add(identity)
                unique.append(item)
                if len(unique) >= limit:
                    removed += len(candidates) - position - 1
                    break
            result[list_key] = unique
        if removed:
            result["deterministic_postprocess"] = {"deduplicated": removed}
        return result

    def search(self, query: str, *, workspace: str, top_k: int = 8, priority: int = 3, scope_path: str | None = None, deadline: float | None = None, cancel_event: Any | None = None, semantic_only: bool = False, lexical_only: bool = False, language: str | None = None, source_root: str | None = None) -> dict[str, Any]:
        managed = getattr(self, "_managed_structural_identity", None) is not None
        execution_lock = threading.Lock()
        uncached_computations = 0
        verified_source_paths: set[str] = set()
        changed_source = False
        source_check_complete = False

        def delivery_stopped(info: Any) -> bool:
            # Partial uncached work has its own deadline policy. Cancellation
            # always stops delivery, including during local postprocessing.
            from_cache = isinstance(info, dict) and (info.get("hit") or info.get("coalesced"))
            return _search_limit_reached(deadline if from_cache else None, cancel_event)

        def finish(result: dict[str, Any]) -> dict[str, Any]:
            if (semantic_only and result.get("degraded") is True and not result.get("results")
                    and result.get("fallback") not in (None, "empty_index")):
                result["success"] = False
                result.setdefault("error_code", result["fallback"])
            if result.get("operation_not_started") is not True:
                result = self._postprocess_search_payload(result, top_k)
            if result.get("success") is True and delivery_stopped(result.get("search_cache")):
                stopped = route_wait_failure()
                for key in ("index_revision", "search_cache", "reindex_requested", "reindex_scheduled"):
                    if key in result:
                        stopped[key] = result[key]
                result = stopped
            if source_check_complete and not managed and result.get("success") is True:
                # Publication coverage cannot certify the whole checkout.
                # Count only final returned paths, using existing verification.
                returned_paths = {item["path"] for item in result.get("results", [])
                                  if isinstance(item, dict) and isinstance(item.get("path"), str)}
                verified_returned = returned_paths & verified_source_paths
                result["source_freshness"] = {
                    "workspace_state": "stale" if changed_source else "unknown",
                    "verified_returned_paths": len(verified_returned),
                    "unverified_returned_paths": len(returned_paths - verified_returned),
                }
            with execution_lock:
                count = uncached_computations
            result["retrieval_execution"] = {
                "scope": "uncached_retrieval", "computations": count,
                "retry_count": max(0, count - 1), "retry_count_measured": True,
            }
            return result

        def route_wait_failure() -> dict[str, Any]:
            cancelled = cancel_event is not None and cancel_event.is_set()
            return {"success": False, "workspace": workspace, "results": [], "degraded": True,
                    "fully_indexed": False, "cancelled": cancelled, "timed_out": not cancelled,
                    "fallback": "cancelled" if cancelled else "deadline_exceeded",
                    "error_code": "cancelled" if cancelled else "deadline_exceeded",
                    "reason": "search was cancelled" if cancelled else "search deadline was exceeded"}

        if _search_limit_reached(deadline, cancel_event):
            stopped = {**route_wait_failure(), "operation_not_started": True}
            if stopped["cancelled"]:
                stopped.update(terminal=True, retryable=False)
            return finish(stopped)
        if managed:
            from .rag_structural_retrieval import managed_query
            from .search_pagination import MAX_PAGE_SIZE
            try:
                query = managed_query(self, query, lexical_only=lexical_only)
                if type(top_k) is not int or not 1 <= top_k <= MAX_PAGE_SIZE:
                    raise ValueError("top_k exceeds managed structural page bounds")
            except (RuntimeError, ValueError, OSError):
                return {"success": False, "workspace": workspace, "results": [],
                        "error_code": "structural_query_invalid", "operation_not_started": True}
        clean_query = normalize_query(query)
        if semantic_only and lexical_only:
            return {"success": False, "terminal": True, "retryable": False,
                    "error": "semantic_only and lexical_only cannot both be enabled"}
        route_options = {"language": language} if language is not None else {}
        embedding_route = None if lexical_only else self._embedding_retrieval_route("query", **route_options)
        # Evaluation receipts describe quality; runtime vector identity decides
        # whether stored document vectors can be searched safely.
        effective_lexical_only = lexical_only
        embedding_route_identity = stable_hash(embedding_route) if isinstance(embedding_route, dict) else None
        embedding_query = _semantic_embedding_query(clean_query) if semantic_only else clean_query
        retrieval_options: _RetrievalOptions = {"lexical_only": True} if lexical_only else (
            {"semantic_only": True, "embedding_query": embedding_query} if semantic_only else {}
        )
        variant_identity = {}
        if managed and not lexical_only:
            embedding_query = query
            retrieval_options["embedding_query"] = query
            # Managed default only. The private override allows paired
            # benchmarks to retain the original one-vector baseline.
            if getattr(self, "_managed_question_variants_override", True) is True:
                from .rag_structural_retrieval import SEMANTIC_VARIANT_PROTOCOL, managed_question_variant

                alternate = managed_question_variant(query, language)
                if alternate is not None:
                    try:
                        managed_query(self, alternate, lexical_only=False)
                    except (RuntimeError, ValueError, OSError):
                        # Optional variant must meet the same tokenizer cap.
                        alternate = None
                if alternate is not None:
                    variants = (query, alternate)
                    retrieval_options["embedding_query_variants"] = variants
                    variant_identity = {"semantic_variant_protocol": SEMANTIC_VARIANT_PROTOCOL,
                                        "semantic_query_variants": variants}
        if language is not None:
            retrieval_options["embedding_language"] = language
        document_route_identity = "none"
        if isinstance(embedding_route, dict):
            try:
                _document_routes, document_route_identity, _has_document_routes = (
                    self._qualified_document_routes_for_query(
                        workspace, embedding_route, deadline=deadline, cancel_event=cancel_event,
                    )
                )
            except TimeoutError:
                return finish(route_wait_failure())
        embedding_disabled = self._embedding_route_disabled()
        cache_identity_known = (
            lexical_only or (not embedding_disabled and self._embedding_space_cache_identity_known())
        )
        query_space = None if lexical_only or embedding_disabled else self._embedding_space_id()

        def shadow_pending(con: sqlite3.Connection, generation: int, publication: str | None) -> bool:
            return getattr(self, "_nomic_namespace_selected", False) and (
                generation < 1 or publication is None or con.execute(
                    "SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,)
                ).fetchone() is None
            )

        def pending_result(*, started: bool) -> dict[str, Any]:
            if _search_limit_reached(deadline, cancel_event):
                return finish(route_wait_failure())
            return finish({
                "success": False, "workspace": workspace, "results": [],
                "degraded": True, "fully_indexed": False, "index_state": "pending",
                "fallback": "nomic_shadow_index_not_ready",
                "error_code": "nomic_shadow_index_not_ready",
                "reindex_required": True, **({} if started else {"operation_not_started": True}),
            })

        if _search_limit_reached(deadline, cancel_event):
            return finish(route_wait_failure())
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            generation = self._workspace_index_generation(con, workspace)
            publication = self._workspace_publication(con, workspace, generation)
            if shadow_pending(con, generation, publication):
                return pending_result(started=False)
            stored_chunker_version = self._stored_workspace_chunker_version(con, workspace)
            revision = self._revision_from_connection(
                con, workspace, generation, time.monotonic(), publication,
            )
        if _search_limit_reached(deadline, cancel_event):
            return finish(route_wait_failure())
        cache_dimension = {} if lexical_only or embedding_disabled else self._embedding_dimension_cache_identity()

        def cache_key(space: str | None, dimension: dict[str, Any], index_generation: int) -> str:
            return stable_hash({
                "workspace": workspace, "revision": revision, "generation": index_generation,
                "query": clean_query, "top_k": top_k,
                **({"managed_route": self._managed_structural_identity} if managed else {}),
                "semantic_only": semantic_only, "lexical_only": effective_lexical_only,
                "language": language,
                "embedding_retrieval_route": embedding_route_identity,
                "document_route_evidence": document_route_identity,
                "semantic_query": embedding_query,
                **variant_identity,
                "scope_path": scope_path,
                "chunker_version": self._rag_chunker_version() if managed else RAG_CHUNKER_VERSION,
                "stored_chunker_version": stored_chunker_version,
                "embedding_space": space if cache_identity_known else None,
                "embedding_dimension": dimension,
            })

        key = cache_key(query_space, cache_dimension, generation)
        observed_identity: dict[str, Any] = {}

        def is_transient_fallback(result: Any) -> bool:
            return isinstance(result, dict) and (
                result.get("retrieval_mode") == "lexical_fallback"
                or result.get("fallback") in ("embedding_backend", "embedding_identity_unavailable")
            )

        def uncached_search() -> dict[str, Any]:
            nonlocal uncached_computations
            with execution_lock:
                uncached_computations += 1
            options = retrieval_options.copy()
            if deadline is not None or cancel_event is not None:
                options["deadline"] = deadline
                options["cancel_event"] = cancel_event
            try:
                return self._search_uncached(
                    clean_query, workspace, top_k, priority, scope_path, **options,
                )
            except RAGFTSDeadlineExceeded:
                cancelled = cancel_event is not None and cancel_event.is_set()
                code = "cancelled" if cancelled else "deadline_exceeded"
                return {
                    "success": False, "workspace": workspace, "results": [],
                    "degraded": True, "fully_indexed": False, "terminal": True,
                    "retryable": False, "cancelled": cancelled, "timed_out": not cancelled,
                    "error_code": code, "fallback": code,
                    "component_status": {"stopped_at": "fts5"},
                }

        def compute_search() -> dict[str, Any]:
            raw_result = uncached_search()
            if stop_search(raw_result):
                return {**raw_result, "success": False, "_cacheable": False}
            if is_transient_fallback(raw_result):
                return {**raw_result, "_cacheable": False}
            deadline_fallbacks = ("deadline_exceeded",)
            if isinstance(raw_result, dict) and raw_result.get("success") is True and (
                _search_limit_reached(deadline, cancel_event)
                or raw_result.get("fallback") in deadline_fallbacks
                or any(flag in (raw_result.get("fallbacks") or ()) for flag in deadline_fallbacks)
            ):
                # A partial result must not be published under either embedding identity.
                return {**raw_result, "_cacheable": False}
            if not lexical_only:
                observed_identity["space"] = self._embedding_space_id()
                observed_identity["dimension"] = self._embedding_dimension_cache_identity()
            return raw_result

        def get_cached_search(search_key: str, compute: Callable[[], dict[str, Any]]) -> tuple[dict[str, Any], bool, bool]:
            wait_options: dict[str, Any] = {}
            if deadline is not None:
                wait_options["wait_timeout_seconds"] = max(0.01, deadline - time.perf_counter())
            if cancel_event is not None:
                wait_options["cancel_event"] = cancel_event
            return self.search_flight.get_or_compute(search_key, compute, **wait_options)

        if _search_limit_reached(deadline, cancel_event):
            return finish(route_wait_failure())
        if cache_identity_known:
            raw, hit, coalesced = get_cached_search(key, compute_search)
            actual_space = observed_identity.get("space")
            actual_dimension = observed_identity.get("dimension")
            if (
                actual_dimension is not None
                and (actual_space != query_space or actual_dimension != cache_dimension)
            ):
                self.search_flight.cache.delete(key)
                key = cache_key(str(actual_space) if actual_space else None, actual_dimension, generation)
                computed_raw = raw
                raw, hit, coalesced = get_cached_search(key, lambda: computed_raw)
            if hit and is_transient_fallback(raw):
                self.search_flight.cache.delete(key)
        else:
            raw = uncached_search()
            hit, coalesced = False, False

        # A concurrent publication permits one fresh read within the original
        # deadline. Apply the same outcome and snapshot checks to both reads.
        for attempt in range(2):
            cache_info = {"hit": hit, "coalesced": coalesced, "revision": revision}
            if stop_search(raw):
                result = {**stopped_search_result(raw), "index_revision": revision, "search_cache": cache_info}
                result.pop("_cacheable", None)
                return finish(result)
            if cancel_event is not None and cancel_event.is_set():
                return finish({
                    "success": False, "cancelled": True, "terminal": True, "retryable": False,
                    "error": "search cancelled", "results": [],
                    "index_revision": revision, "search_cache": cache_info,
                })
            # A cache hit or coalesced read may outlive this caller's budget.
            # Preserve a stopped owner's outcome above and the valid shared entry.
            if (hit or coalesced) and _search_limit_reached(deadline, cancel_event):
                return finish({**route_wait_failure(), "index_revision": revision, "search_cache": cache_info})
            with closing(self._connect()) as con:
                con.execute("BEGIN")
                latest_generation = self._workspace_index_generation(con, workspace)
                latest_publication = self._workspace_publication(con, workspace, latest_generation)
                if latest_generation == generation and latest_publication == publication:
                    latest_chunker_index_current = self._workspace_chunker_index_is_current(con, workspace)
                    if delivery_stopped(cache_info):
                        return finish({**route_wait_failure(), "index_revision": revision, "search_cache": cache_info})
                    source_stats = {}
                    if source_root and not managed and isinstance(raw, dict) and raw.get("results"):
                        # Read metadata from the same publication, including on cache hits.
                        # Uploaded documents without a project owner have no checkout path.
                        base, bound = self._verified_workspace_root_binding(
                            workspace=workspace, root=source_root, metadata_only=True, connection=con,
                        )
                        if bound:
                            for item in raw["results"]:
                                rel = item.get("path") if isinstance(item, dict) else None
                                if not isinstance(rel, str) or rel in source_stats:
                                    continue
                                row = con.execute(
                                    "SELECT f.size, f.mtime_ns, f.source_hash FROM project_file_owners p "
                                    "JOIN files f ON f.workspace=p.workspace AND f.path=p.path "
                                    "WHERE p.workspace=? AND p.root=? AND p.path=?",
                                    (workspace, str(base), rel),
                                ).fetchone()
                                if row is not None:
                                    source_stats[rel] = tuple(row)
                    break
                # A replacement publication can be empty or incomplete even
                # when the original snapshot was searchable.
                if shadow_pending(con, latest_generation, latest_publication):
                    return pending_result(started=True)
                revision = self._revision_from_connection(
                    con, workspace, latest_generation, time.monotonic(), latest_publication,
                )
            if _search_limit_reached(deadline, cancel_event):
                return finish(route_wait_failure())
            if attempt:
                return finish({
                    "success": False, "workspace": workspace, "results": [], "fully_indexed": False,
                    "status_code": 409, "retryable": True, "terminal": False,
                    "error_code": "index_changed_during_search", "error": "Index changed during both search attempts",
                    "index_revision": revision, "search_cache": {**cache_info, "revision": revision},
                })
            generation, publication = latest_generation, latest_publication
            raw = uncached_search()
            hit, coalesced = False, False
        result = dict(raw) if isinstance(raw, dict) else {"success": False, "error": "search failed"}
        result["index_revision"] = revision
        result["search_cache"] = {"hit": hit, "coalesced": coalesced, "revision": revision}
        # LAH-025: Explicitly mark lexical fallback as degraded and report fully_indexed=False
        if (
            result.get("retrieval_mode") == "lexical_fallback"
            or result.get("result_source") == "lexical_fallback"
            or result.get("fallback") in (
                "embedding_backend", "embedding_identity_unavailable", "embedding_space_mismatch",
                "document_embedding_identity_mismatch", "missing_vectors", "bm25_fts", "lexical",
            )
            or result.get("fallback") == "source_read_uncertain"
            or (isinstance(result.get("fallbacks"), (list, tuple))
                and "source_read_uncertain" in result["fallbacks"])
            or (result.get("fallback_used") is True and (
                not isinstance(result.get("component_status"), dict)
                or result["component_status"].get("lexical_fallback") != "not_used"
            ))
        ):
            result["degraded"] = True
            result["fully_indexed"] = False
        elif "fully_indexed" not in result:
            result["fully_indexed"] = True
        if not latest_chunker_index_current:
            result["degraded"] = True
            result["fully_indexed"] = False
            result["reindex_required"] = True
            result["index_state"] = "stale"
            result["stale_reason"] = "chunker_version_mismatch"
        # Lexical matches survive route changes, but a pending rebuild target
        # still needs validation against the current route before it is queued.
        lexical_fallback = result.get("retrieval_mode") == "lexical_fallback"
        validate_target = result.get("reindex_required") is True and bool(result.get("embedding_space_id"))
        if isinstance(embedding_route, dict) and (not lexical_fallback or validate_target):
            latest_query_route = self._embedding_retrieval_route("query", **route_options)
            latest_query_identity = (
                stable_hash(latest_query_route) if isinstance(latest_query_route, dict) else None
            )
            try:
                _latest_document_routes, latest_document_route_identity, _has_document_routes = (
                    self._qualified_document_routes_for_query(
                        workspace, embedding_route, deadline=deadline, cancel_event=cancel_event,
                    )
                )
            except TimeoutError:
                self.search_flight.cache.delete(key)
                if lexical_fallback:
                    result["reindex_required"] = not latest_chunker_index_current
                    result.pop("embedding_space_id", None)
                    result["reindex_scheduled"] = False
                else:
                    result.update(route_wait_failure())
                if managed and result.get("results"):
                    result.update({"success": False, "results": [], "fully_indexed": False,
                                   "error_code": "structural_route_evidence_changed"})
                return finish(result)
            if (latest_query_identity != embedding_route_identity
                    or latest_document_route_identity != document_route_identity):
                self.search_flight.cache.delete(key)
                if not lexical_fallback:
                    result["results"] = []
                    result["fallback"] = (
                        "query_embedding_qualification_changed"
                        if latest_query_identity != embedding_route_identity
                        else "document_embedding_qualification_changed"
                    )
                    result["reason"] = "embedding route evidence changed during search"
                result["degraded"] = True
                result["fully_indexed"] = False
                # The old target cannot authorize a rebuild for the new route.
                # A separately stale chunker still needs its own rebuild.
                result["reindex_required"] = not latest_chunker_index_current
                result.pop("embedding_space_id", None)
                result.pop("reindex_scheduled", None)
                result.pop("reindex_requested", None)
                result.pop("reindex_schedule_error", None)
                if managed:
                    # The route changed even if the invalidated results were
                    # already cleared above. Never report a successful managed
                    # search under unverified route evidence.
                    result.update({"success": False, "results": [], "fully_indexed": False,
                                   "error_code": "structural_route_evidence_changed"})
                return finish(result)
        if result.get("reindex_required") is True and (
            result.get("fallback") == "embedding_space_mismatch"
            or "embedding_space_rebuild_pending" in (result.get("fallbacks") or ())
        ):
            target_space = result.get("embedding_space_id")
            result["reindex_requested"] = False
            if managed:
                result["reindex_scheduled"] = False
            elif isinstance(target_space, str) and target_space:
                if _search_limit_reached(deadline, cancel_event):
                    return finish({**route_wait_failure(), "index_revision": revision, "search_cache": cache_info,
                                   "reindex_requested": False, "reindex_scheduled": False})
                try:
                    self._request_workspace_reindex(workspace, target_space)
                    # This persists a target for maintenance to consume. No
                    # worker or job handle is created by the request itself.
                    result["reindex_requested"] = True
                    result["reindex_scheduled"] = False
                except Exception as exc:
                    result["reindex_scheduled"] = False
                    result["reindex_schedule_error"] = str(exc)
            else:
                result["reindex_scheduled"] = False
        if managed:
            if result.get("reindex_required") is True:
                result["reindex_scheduled"] = False
            from .rag_structural_retrieval import verify_managed_results
            try:
                result = verify_managed_results(self, workspace, result, generation, publication,
                                                deadline=deadline, cancel_event=cancel_event)
            except (RuntimeError, ValueError, OSError, sqlite3.Error):
                self.search_flight.cache.delete(key)
                if _search_limit_reached(deadline, cancel_event):
                    return route_wait_failure()
                return {"success": False, "workspace": workspace, "results": [], "degraded": True,
                        "fully_indexed": False, "error_code": "structural_evidence_changed",
                        "retryable": True, "reindex_scheduled": False}
        if source_stats and result.get("success") is True:
            from .repo_tools_inventory import RepoToolsInventoryMixin

            import hashlib
            import os

            stale = set()
            changed = set()
            content_changed = False
            remaining_bytes = 32 * 1024 * 1024
            for rel, expected in source_stats.items():
                if _search_limit_reached(deadline, cancel_event):
                    return finish(route_wait_failure())
                resolved = RepoToolsInventoryMixin._resolve_inventory_path_safe_with_stat(
                    base, base / rel, resolved_base=base,
                )
                if resolved is None or (resolved[2].st_size, resolved[2].st_mtime_ns) != expected[:2]:
                    stale.add(rel)
                    changed.add(rel)
                    continue
                size, mtime_ns, source_hash = expected
                if not source_hash or size > min(8 * 1024 * 1024, remaining_bytes):
                    stale.add(rel)
                    continue
                remaining_bytes -= size
                try:
                    with resolved[1].open("rb") as source:
                        data = source.read(size + 1)
                        after = os.fstat(source.fileno())
                    if len(data) != size or (after.st_size, after.st_mtime_ns) != (size, mtime_ns):
                        stale.add(rel)
                        changed.add(rel)
                    elif hashlib.sha1(data).hexdigest() != source_hash:
                        stale.add(rel)
                        changed.add(rel)
                        content_changed = True
                    else:
                        verified_source_paths.add(rel)
                except OSError:
                    stale.add(rel)
            if stale:
                result["results"] = [item for item in result["results"]
                                     if not isinstance(item, dict) or item.get("path") not in stale]
                # An unverifiable hit cannot clear an independent rebuild
                # requirement already established for this publication.
                rebuild = bool(changed) or result.get("reindex_required") is True
                result.update(degraded=True, fully_indexed=False, reindex_required=rebuild,
                              index_state="stale" if rebuild else "unverified")
                reason = ("source_content_changed" if content_changed else
                          "source_metadata_changed" if changed else "source_verification_unavailable")
                result.setdefault("stale_reason", reason)
            changed_source = bool(changed)
        source_check_complete = True
        return finish(result) if isinstance(result, dict) else result

    @staticmethod
    def _search_path_exclusion(
        con: sqlite3.Connection, excluded_paths: set[str] | None, column: str
    ) -> str:
        paths = excluded_paths or set()
        if "*" in paths:
            return " AND 0"
        if not paths:
            return ""
        con.execute("CREATE TEMP TABLE rag_uncertain_paths(path TEXT PRIMARY KEY)")
        con.executemany(
            "INSERT OR IGNORE INTO rag_uncertain_paths(path) VALUES(?)",
            [(path,) for path in sorted(paths)],
        )
        con.commit()
        return f" AND {column} NOT IN (SELECT path FROM rag_uncertain_paths)"

    @staticmethod
    def _fts_error_status(error: sqlite3.Error) -> str:
        message = str(error).lower()
        if any(token in message for token in ("database is locked", "database is busy", "locked", "busy", "timeout")):
            return "FTS_TIMEOUT/LOCKED"
        if "malformed" in message or "corrupt" in message:
            return "FTS_INDEX_CORRUPT"
        if any(token in message for token in ("syntax error", "unterminated", "no such column")):
            return "FTS_QUERY_INVALID"
        if any(token in message for token in ("no such table", "no such module", "fts5 is not available")):
            return "FTS_UNAVAILABLE"
        return "FTS_UNAVAILABLE"

    def _search_fts_candidates(
        self, query: str, workspace: str, limit: int = 16,
        scope_path: str | None = None, embedding_space: str | None = None,
        excluded_paths: set[str] | None = None,
        *, deadline: float | None = None, cancel_event: Any | None = None,
    ) -> dict[str, Any]:
        try:
            tokens = fts_expanded_query_terms(query, max_terms=16)
            if not tokens:
                return {"status": "MATCHES_EMPTY", "candidates": []}
            fts_expr = " OR ".join(f'"{t}"' for t in tokens[:16])
            space_filter = " AND c.embedding_space=?" if embedding_space is not None else ""
            space_params = (embedding_space,) if embedding_space is not None else ()
            with closing(self._connect()) as con:
                bounded = deadline is not None or cancel_event is not None
                if bounded:
                    con.set_progress_handler(
                        lambda: int(_search_limit_reached(deadline, cancel_event)), 1000,
                    )
                path_filter = self._search_path_exclusion(con, excluded_paths, "c.path")
                if scope_path:
                    scope_params = _literal_scope_path_params(scope_path)
                    # Workspace and path are unindexed FTS columns. The
                    # maintained rowid map lets a scoped search visit only
                    # rows belonging to this workspace before testing MATCH.
                    mapped = con.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts_path_rows'"
                    ).fetchone()
                    if mapped:
                        try:
                            version = con.execute(
                                "SELECT value FROM rag_meta WHERE key='chunk_fts_path_rows_version'"
                            ).fetchone()
                        except sqlite3.Error:
                            version = None
                    else:
                        version = None
                    if version and version[0] == "1":
                        bounds = _scope_path_index_bounds(scope_params[0])
                        values = ",".join("(?,?)" for _ in bounds)
                        bound_params = tuple(value for pair in bounds for value in pair)
                        fts_rows = con.execute(
                            f"""WITH scope_bounds(lo,hi) AS (VALUES {values}),
                               scoped AS MATERIALIZED (
                                 SELECT m.fts_rowid,m.workspace,m.path
                                 FROM scope_bounds b
                                 CROSS JOIN chunk_fts_path_rows m ON m.path>=b.lo AND m.path<b.hi
                                 WHERE m.workspace=? AND (m.path=? OR m.path LIKE ? ESCAPE '!')
                               ), limits AS (SELECT min(fts_rowid) lo,max(fts_rowid) hi FROM scoped)
                               SELECT c.path, c.chunk_no, c.text, c.content_hash, bm25(chunk_fts)
                               FROM limits l
                               CROSS JOIN chunk_fts ON chunk_fts.rowid>=l.lo AND chunk_fts.rowid<=l.hi
                               CROSS JOIN scoped m ON m.fts_rowid=chunk_fts.rowid
                               JOIN chunks c ON c.workspace=m.workspace AND c.path=m.path
                                 AND c.chunk_no=chunk_fts.chunk_no
                               WHERE chunk_fts.workspace=m.workspace AND chunk_fts.path=m.path
                                 {space_filter}{path_filter} AND chunk_fts MATCH ?
                               ORDER BY chunk_fts.rank LIMIT ?""",
                            (*bound_params, workspace, *scope_params, *space_params, fts_expr, limit),
                        ).fetchall()
                    else:
                        fts_rows = con.execute(
                            f"""SELECT c.path, c.chunk_no, c.text, c.content_hash, bm25(chunk_fts)
                               FROM chunk_fts
                               JOIN chunks c ON c.workspace=chunk_fts.workspace AND c.path=chunk_fts.path AND c.chunk_no=chunk_fts.chunk_no
                               WHERE chunk_fts.workspace=? AND (chunk_fts.path=? OR chunk_fts.path LIKE ? ESCAPE '!'){space_filter}{path_filter} AND chunk_fts MATCH ?
                               ORDER BY chunk_fts.rank LIMIT ?""",
                            (workspace, *scope_params, *space_params, fts_expr, limit),
                        ).fetchall()
                else:
                    # The FTS workspace column is UNINDEXED. Bound MATCH by the
                    # workspace's mapped rowids while retaining the workspace
                    # predicate for interleaved rows. Bounds and MATCH must use
                    # one read snapshot as index publications can run concurrently.
                    con.execute("BEGIN")
                    bounds = None
                    try:
                        version = con.execute(
                            "SELECT value FROM rag_meta WHERE key='chunk_fts_path_rows_version'"
                        ).fetchone()
                        if version and version[0] == "1":
                            # The map is keyed by (workspace, path, fts_rowid), so
                            # MIN/MAX alone scans every path even for a missing term.
                            # Only use hit bounds when the entire posting list fits.
                            # Both routes still rank and filter within this snapshot.
                            hits = con.execute(
                                "SELECT min(rowid),max(rowid),count(*) FROM "
                                "(SELECT rowid FROM chunk_fts WHERE chunk_fts MATCH ? LIMIT 65)",
                                (fts_expr,),
                            ).fetchone()
                            if bounded and _search_limit_reached(deadline, cancel_event):
                                raise RAGFTSDeadlineExceeded("RAG FTS5 search exceeded its budget")
                            if hits[2] <= 64:
                                bounds = hits[:2]
                            else:
                                bounds = con.execute(
                                    "SELECT min(fts_rowid),max(fts_rowid) FROM chunk_fts_path_rows WHERE workspace=?",
                                    (workspace,),
                                ).fetchone()
                    except sqlite3.Error:
                        if _search_limit_reached(deadline, cancel_event):
                            raise
                        # Legacy index without the optional map uses the original query.
                    if bounds is not None and bounds[0] is None:
                        return {"status": "MATCHES_EMPTY", "candidates": []}
                    rowid_filter = " AND chunk_fts.rowid BETWEEN ? AND ?" if bounds is not None else ""
                    rowid_params = tuple(bounds) if bounds is not None else ()
                    fts_rows = con.execute(
                        f"""SELECT c.path, c.chunk_no, c.text, c.content_hash, bm25(chunk_fts)
                           FROM chunk_fts
                           JOIN chunks c ON c.workspace=chunk_fts.workspace AND c.path=chunk_fts.path AND c.chunk_no=chunk_fts.chunk_no
                           WHERE chunk_fts.workspace=?{space_filter}{path_filter} AND chunk_fts MATCH ?{rowid_filter}
                           ORDER BY chunk_fts.rank LIMIT ?""",
                        (workspace, *space_params, fts_expr, *rowid_params, limit),
                    ).fetchall()
                if bounded and _search_limit_reached(deadline, cancel_event):
                    raise RAGFTSDeadlineExceeded("RAG FTS5 search exceeded its budget")
                candidates = [
                    {
                        "path": r[0], "chunk_no": r[1], "text": r[2], "content_hash": r[3],
                        "fts_score": float(r[4]),
                    }
                    for r in fts_rows
                ]
                return {"status": "MATCHES_FOUND" if candidates else "MATCHES_EMPTY", "candidates": candidates}
        except sqlite3.Error as exc:
            if _search_limit_reached(deadline, cancel_event):
                raise RAGFTSDeadlineExceeded("RAG FTS5 search exceeded its budget") from exc
            return {"status": self._fts_error_status(exc), "candidates": []}

    def _search_token_overlap(
        self, query: str, workspace: str, limit: int = 16,
        scope_path: str | None = None, embedding_space: str | None = None,
        excluded_paths: set[str] | None = None,
        *, deadline: float | None = None, cancel_event: Any | None = None,
    ) -> list[dict[str, Any]]:
        terms = [t.lower() for t in re.findall(r"\w+", query) if len(t) > 1]
        if not terms or limit <= 0:
            return []

        def token_hits(text: str) -> int:
            lowered = str(text).lower()
            hits = 0
            for term in terms:
                hits += term in lowered
            return hits

        # Preserve duplicate-term weight, but test the same normalized
        # substring only once per row. The original scorer remains the
        # all-unique path, and the denominator stays the full term count.
        term_weights: dict[str, int] = {}
        for term in terms:
            term_weights[term] = term_weights.get(term, 0) + 1
        score_tokens = token_hits
        if len(term_weights) < len(terms):
            def weighted_token_hits(text: str) -> int:
                lowered = str(text).lower()
                hits = 0
                for term, weight in term_weights.items():
                    if term in lowered:
                        hits += weight
                return hits

            score_tokens = weighted_token_hits

        scope_filter = ""
        scope_params: tuple[str, ...] = ()
        if scope_path:
            scope_filter = " AND (path=? OR path LIKE ? ESCAPE '!')"
            scope_params = _literal_scope_path_params(scope_path)
        space_filter = " AND embedding_space=?" if embedding_space is not None else ""
        space_params = (embedding_space,) if embedding_space is not None else ()
        best: list[tuple[int, int, int]] = []
        bounded = deadline is not None or cancel_event is not None
        budget_error = "RAG token overlap search exceeded its budget"
        if _search_limit_reached(deadline, cancel_event):
            raise TimeoutError(budget_error)

        with closing(self._connect()) as con:
            if bounded:
                con.set_progress_handler(lambda: int(_search_limit_reached(deadline, cancel_event)), 1000)
            try:
                path_filter = self._search_path_exclusion(con, excluded_paths, "path")
                con.execute("BEGIN")
                con.create_function("rag_token_hits", 1, score_tokens)
                # The subquery boundary keeps one score evaluation per scanned row.
                ranked = con.execute(
                    f"""SELECT rowid, hits FROM (
                            SELECT rowid, rag_token_hits(text) AS hits FROM chunks
                            WHERE workspace=?{scope_filter}{space_filter}{path_filter}
                            LIMIT -1 OFFSET 0
                        ) WHERE hits>0""",
                    (workspace, *scope_params, *space_params),
                )
                with closing(ranked):
                    for seq, (row_id, hits) in enumerate(ranked):
                        if bounded and seq % 64 == 0 and _search_limit_reached(deadline, cancel_event):
                            raise TimeoutError(budget_error)
                        entry = (hits, -seq, row_id)
                        if len(best) < limit:
                            heapq.heappush(best, entry)
                        elif entry > best[0]:
                            heapq.heapreplace(best, entry)
                        # Later equal scores cannot outrank the retained perfect matches.
                        if len(best) == limit and best[0][0] == len(terms):
                            break

                chunks: dict[int, tuple[str, int, str, str]] = {}
                for batch in sqlite_batches([entry[2] for entry in best]):
                    placeholders = ",".join("?" for _ in batch)
                    chunks.update(
                        (row[0], row[1:]) for row in con.execute(
                            f"SELECT rowid,path,chunk_no,text,content_hash FROM chunks WHERE rowid IN ({placeholders})",
                            batch,
                        )
                    )
            except sqlite3.OperationalError as exc:
                if bounded and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                    raise TimeoutError(budget_error) from exc
                raise

        if _search_limit_reached(deadline, cancel_event):
            raise TimeoutError(budget_error)
        results = []
        for hits, _seq, row_id in sorted(best, reverse=True):
            path, chunk_no, text, content_hash = chunks[row_id]
            results.append({
                "path": path, "chunk_no": chunk_no, "text": text,
                "content_hash": content_hash, "fts_score": hits / len(terms),
            })
        return results

    def _centroid_index_for_search(
        self, workspace: str, embedding_space: str, query_vector: Any,
        route_pairs: tuple[tuple[str, str], ...],
        *, deadline: float | None = None, cancel_event: Any | None = None,
    ) -> tuple[int, tuple[tuple[str, int], ...]] | None:
        try:
            np = importlib.import_module("numpy")
        except Exception:
            return None
        dimension = int(getattr(query_vector, "size", len(query_vector) if isinstance(query_vector, (list, tuple)) else 0))
        if dimension <= 0 or dimension > 4096:
            return None
        with closing(self._connect()) as con:
            route_sql = self._document_route_sql(
                con, "f", route_pairs, deadline=deadline, cancel_event=cancel_event,
            )
            generation = self._workspace_index_generation(con, workspace)
            row = con.execute(
                "SELECT COUNT(*) FROM chunks c WHERE c.workspace=? AND c.embedding_space=? "
                "AND c.embedding_space<>'' AND EXISTS (SELECT 1 FROM files f "
                "WHERE f.workspace=c.workspace AND f.path=c.path "
                f"AND ({route_sql}))",
                (workspace, embedding_space),
            ).fetchone()
            chunk_count = int(row[0]) if row else 0
        if not _centroid_threshold_reached(chunk_count):
            return None
        key = (str(self.db_path.resolve()), workspace, embedding_space, dimension, generation, route_pairs)
        cached = _centroid_cache_get(key)
        if cached is None:
            with _CENTROID_BUILD_LOCK:
                cached = _centroid_cache_get(key)
                if cached is None:
                    cached = self._build_centroid_index(
                        workspace, embedding_space, dimension, generation, chunk_count, route_pairs,
                        deadline=deadline, cancel_event=cancel_event,
                    )
                    if cached is not None and not _centroid_cache_put(key, cached):
                        return None
                    cached = _centroid_cache_get(key)
        if cached is None:
            return None
        centers, buckets, _ = cached
        query = np.asarray(query_vector, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(query))
        if query.size != dimension or not math.isfinite(norm) or norm <= 1e-9:
            return None
        similarities = np.dot(centers, query / norm)
        ordered = np.argsort(-similarities, kind="stable")
        selected: list[tuple[str, int]] = []
        for cluster_id in ordered[: min(_CENTROID_PROBES, len(centers))]:
            selected.extend(buckets.get(int(cluster_id), ()))
        return (generation, tuple(selected)) if selected else None

