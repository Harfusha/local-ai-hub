"""Cross-stage contracts for the persistent retrieval store."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from abc import abstractmethod
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path
    import sqlite3
    import threading
    from typing import Any, Protocol

    from .cache import SingleFlightCache

    class EmbeddingService(Protocol):
        def _run_embedding_route(self, owner: Any, run: Any, *, wait_timeout: float | None = None) -> Any: ...
        def embed(
            self,
            texts: list[str],
            *,
            priority: int = 3,
            query: bool = False,
            background: bool | None = None,
            wait_timeout: float | None = None,
            cancel_event: threading.Event | None = None,
            _embedding_operation: str | None = None,
            language: str | None = None,
            execution_budget: dict[str, Any] | None = None,
            _selected_embedder: Any = None,
        ) -> dict[str, Any]: ...

    class DocumentReranker(Protocol):
        def rerank(
            self,
            query: str,
            documents: list[str],
            top_k: int | None = None,
            priority: int = 3,
            allow_cpu_fallback: bool | None = None,
            qualification: dict[str, Any] | None = None,
            cancel_event: Any | None = None,
            deadline: float | None = None,
            execution_budget: dict[str, Any] | None = None,
        ) -> dict[str, Any]: ...


class RAGState:
    """Storage owns initialization. The final store supplies all stage hooks.

    The contracts have no runtime implementations so an isolated stage cannot
    accidentally call a placeholder or open a database during construction.
    """

    if TYPE_CHECKING:
        config: dict[str, Any]
        db_path: Path
        services: EmbeddingService | None
        reranker: DocumentReranker | None
        index_fingerprint: str
        _managed_structural_identity: dict[str, Any] | None
        search_flight: SingleFlightCache
        _workspace_locks_guard: threading.Lock
        _workspace_repository_ids: dict[str, str]
        _index_flights_lock: threading.Lock
        _index_flights: dict[tuple[Any, ...], dict[str, Any]]
        _index_wait_timeout_seconds: float
        _sqlite_busy_seconds: float
        _sqlite_write_retries: int

        @abstractmethod
        def _chunks(self, text: str, path: str = "") -> list[str]: ...

        @abstractmethod
        def _connect(self, *, wal: bool = True) -> sqlite3.Connection: ...

        @abstractmethod
        def _delete_chunk_fts_paths(self, con: Any, workspace: str, paths: Iterable[str]) -> None: ...

        @abstractmethod
        def _get_workspace_lock(self, workspace: str | None = None) -> threading.RLock: ...

        @abstractmethod
        def _insert_chunk_fts_rows(self, con: Any, rows: list[tuple[str, str, int, str]]) -> None: ...

        @abstractmethod
        def _iter_files(
            self, root: Path, project_context: Any | None = None, discovery_errors: set[str] | None = None
        ) -> Iterable[Path]: ...

        @abstractmethod
        def _paths_with_stored_vectors(self, workspace: str, paths: list[str]) -> set[str]: ...

        @staticmethod
        @abstractmethod
        def _project_document_languages(project_context: Any | None) -> Mapping[str, str]: ...

        @abstractmethod
        def _project_path_decision(
            self,
            root: str | Path,
            path: str | Path,
            project_context: Any | None,
            *,
            phase: str,
            size_bytes: int,
            path_policy: Any | None = None,
        ) -> tuple[bool, str | None]: ...

        @abstractmethod
        def _project_phase_allowed(self, project_context: Any | None, phase: str) -> bool: ...

        @abstractmethod
        def project_config_api(self) -> Any | None: ...

        @abstractmethod
        def project_context(self, root: str | Path) -> Any | None: ...

        @abstractmethod
        def prune_missing(
            self,
            root: str,
            workspace: str,
            current_paths: list[str],
            *,
            inventory_path_excluded: Callable[[str, bool], bool] | None = None,
        ) -> int: ...

        @staticmethod
        @abstractmethod
        def workspace_id(root: str) -> str: ...

        @abstractmethod
        def _get_workspace_repository_id(self, workspace: str) -> str: ...

        @abstractmethod
        def _centroid_index_for_search(
            self,
            workspace: str,
            embedding_space: str,
            query_vector: Any,
            route_pairs: tuple[tuple[str, str], ...],
            *,
            deadline: float | None = None,
            cancel_event: Any | None = None,
        ) -> tuple[int, tuple[tuple[str, int], ...]] | None: ...

        @staticmethod
        @abstractmethod
        def _cosine(a: list[float], b: list[float]) -> float: ...

        @abstractmethod
        def _search_fts_candidates(
            self,
            query: str,
            workspace: str,
            limit: int = 16,
            scope_path: str | None = None,
            embedding_space: str | None = None,
            excluded_paths: set[str] | None = None,
            *,
            deadline: float | None = None,
            cancel_event: Any | None = None,
        ) -> dict[str, Any]: ...

        @staticmethod
        @abstractmethod
        def _search_path_exclusion(con: sqlite3.Connection, excluded_paths: set[str] | None, column: str) -> str: ...

        @abstractmethod
        def _search_token_overlap(
            self,
            query: str,
            workspace: str,
            limit: int = 16,
            scope_path: str | None = None,
            embedding_space: str | None = None,
            excluded_paths: set[str] | None = None,
            *,
            deadline: float | None = None,
            cancel_event: Any | None = None,
        ) -> list[dict[str, Any]]: ...

        @abstractmethod
        def _build_centroid_index(
            self,
            workspace: str,
            embedding_space: str,
            dimension: int,
            generation: int,
            chunk_count: int,
            route_pairs: tuple[tuple[str, str], ...],
            *,
            deadline: float | None = None,
            cancel_event: Any | None = None,
        ) -> tuple[Any, dict[int, tuple[tuple[str, int], ...]], int] | None: ...

        @staticmethod
        @abstractmethod
        def _document_route_sql(
            con: sqlite3.Connection,
            alias: str,
            route_pairs: tuple[tuple[str, str], ...],
            *,
            deadline: float | None = None,
            cancel_event: Any | None = None,
        ) -> str: ...

        @abstractmethod
        def _qualified_document_routes_for_query(
            self,
            workspace: str,
            query_route: dict[str, Any] | None,
            *,
            deadline: float | None = None,
            cancel_event: Any | None = None,
        ) -> tuple[tuple[tuple[str, str], ...], str, bool]: ...

        @abstractmethod
        def _search_uncached(
            self,
            query: str,
            workspace: str,
            top_k: int = 8,
            use_reranker: bool = True,
            priority: int = 3,
            scope_path: str | None = None,
            deadline: float | None = None,
            cancel_event: Any | None = None,
            *,
            lexical_only: bool = False,
            semantic_only: bool = False,
            embedding_query: str | None = None,
            embedding_language: str | None = None,
            allow_cpu_fallback: bool = True,
            embedding_query_variants: tuple[str, str] | None = None,
        ) -> dict[str, Any]: ...

        @abstractmethod
        def index_paths_step(
            self,
            root: str,
            *,
            workspace: str,
            paths: list[str],
            should_yield: Any | None = None,
            content_overrides: dict[str, str] | None = None,
            expected_source_sha256: dict[str, str] | None = None,
            document_languages: dict[str, str | None] | None = None,
            deleted_paths: list[str] | None = None,
            _invalidated_sources: dict[str, str] | None = None,
            _space_override: str | None = None,
            _identity_retry: bool = False,
        ) -> dict[str, Any]: ...

        @abstractmethod
        def search(
            self,
            query: str,
            *,
            workspace: str,
            top_k: int = 8,
            use_reranker: bool = True,
            priority: int = 3,
            scope_path: str | None = None,
            deadline: float | None = None,
            cancel_event: Any | None = None,
            semantic_only: bool = False,
            lexical_only: bool = False,
            language: str | None = None,
            source_root: str | None = None,
        ) -> dict[str, Any]: ...
