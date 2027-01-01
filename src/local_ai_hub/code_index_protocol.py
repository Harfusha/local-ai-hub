"""Structural contract shared by the code-index mixins.

Keep signatures aligned with their implementations in the code-index modules.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol

from .cache import MemoryLRUCache
from .code_index_compact_graph import CompactCodeGraph
from .code_index_parse_blobs import ParseBlobLRU
from .sqlite_support import SQLiteChangeObserver


class CodeIndexProtocol(Protocol):
    MIN_FILE_GROWTH_BYTES: int
    config: dict[str, Any]
    repo_tools: Any
    db_path: Path
    max_index_bytes: int
    parse_blob_max: int
    _read_only: bool
    _lock: threading.RLock
    _write_lock: threading.RLock
    _cache_guard: threading.RLock
    _cache_observer: SQLiteChangeObserver
    _observed_data_version: int | None
    _vacuum_retry_after: float
    _active_roots_provider: Any
    _parse_diagnostic: threading.local
    _query_cache_generation_key: str
    _status_cache: dict[str, Any]
    _parse_blob_l1: ParseBlobLRU
    _query_l1: MemoryLRUCache
    _symbol_l1: MemoryLRUCache
    _impact_result_l1: MemoryLRUCache
    _impact_path_format_l1: MemoryLRUCache
    _impact_candidate_count_l1: MemoryLRUCache
    _reindex_notifications: MemoryLRUCache

    def _advance_query_cache_generation(self) -> None: ...

    def _apply_query_freshness(
        self, result: dict[str, Any], *, verify_content: bool, indexed_source_hashes: dict[str, str] | None = ...
    ) -> dict[str, Any]: ...

    @staticmethod
    def _block_end_line(
        start_index: int, pairs: dict[int, int], next_open: list[int | None], max_lines: int
    ) -> int: ...

    @staticmethod
    def _brace_metadata(lines: list[str]) -> tuple[dict[int, int], list[int | None]]: ...

    def _cache_generation(self) -> int: ...

    def _candidate_freshness(
        self,
        root: str,
        paths: list[str],
        *,
        content_hash: bool = ...,
        indexed_source_hashes: dict[str, str] | None = ...,
    ) -> dict[str, Any]: ...

    def _connect(self, *, register_archive_function: bool = ..., wal: bool = ...) -> sqlite3.Connection: ...

    @staticmethod
    def _estimate_write_growth(
        file_count: int,
        parse_blob_rows: Iterable[tuple[Any, ...]],
        symbols: Iterable[tuple[Any, ...]],
        refs: Iterable[tuple[Any, ...]],
        edges: Iterable[tuple[Any, ...]],
    ) -> int: ...

    def _eviction_coverage(self, root: str) -> dict[str, Any] | None: ...

    @staticmethod
    def _file_stat_is_current(path: Path, expected_stat: Any) -> bool: ...

    def _indexed_file_snapshot(self, root: str, path: str) -> tuple[Path, Any] | dict[str, Any]: ...

    def _initialize_db(self) -> None: ...

    @staticmethod
    def _is_test_path(path: str) -> bool: ...

    @staticmethod
    def _lang(path: str) -> str: ...

    @staticmethod
    def _language_for_path(path: str, settings: Any | None) -> str: ...

    def _mark_file_unindexable(self, root: str, path: str, language: str) -> dict[str, Any]: ...

    def _migrate_parse_blob_batch(self, max_blobs: int = ...) -> dict[str, Any]: ...

    def _migrate_symbol_search_batch(self, max_postings: int = ...) -> dict[str, Any]: ...

    @staticmethod
    def _norm_rel(path: str) -> str: ...

    def _notify_code_index_evictions(self, budget_result: dict[str, Any]) -> None: ...

    def _parse_blob_get_with_report(
        self, content_hash: str, language: str
    ) -> tuple[tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]] | None: ...

    def _parse_blob_put(
        self,
        content_hash: str,
        language: str,
        syms: list[dict[str, Any]],
        refs: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        parse_outcome: dict[str, Any] | None = ...,
    ) -> None: ...

    def _parse_csharp(self, text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]: ...

    def _parse_file_content(
        self, text: str, lang: str, *, source_key: str | None = ...
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]: ...

    def _parse_file_content_report(
        self, text: str, lang: str, *, source_key: str | None = ...
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]: ...

    def _parse_generic(
        self, text: str, lang: str = ...
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]: ...

    def _parse_outcomes_for_paths(self, root: str, paths: list[str]) -> dict[str, Any]: ...

    def _parse_python(self, text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]: ...

    def _physical_storage_bytes(self) -> int: ...

    def _project_config_context(self, root: str) -> tuple[Any | None, Any | None]: ...

    @staticmethod
    def _query_terms(query: str) -> list[str]: ...

    def _reconcile_post_write_budget(self, paths: Iterable[tuple[str, str]]) -> dict[str, Any]: ...

    @staticmethod
    def _relation_update(
        graph: CompactCodeGraph, root: str, path: str, refs: list[tuple[Any, ...]], edges: list[tuple[Any, ...]]
    ) -> dict[str, Any]: ...

    def _remove_indexed_paths(self, root: str, paths: list[str]) -> None: ...

    @staticmethod
    def _replace_symbol_trigrams(con: sqlite3.Connection, root: str, paths: list[str]) -> None: ...

    def _reserve_write_budget(
        self, root: str, expected_growth_bytes: int, *, protected_roots: Iterable[str] = ...
    ) -> dict[str, Any]: ...

    def _schema(self, con: sqlite3.Connection) -> None: ...

    @staticmethod
    def _sync_file_rows(
        con: sqlite3.Connection, table: str, root: str, path: str, rows: list[tuple[Any, ...]]
    ) -> dict[str, int]: ...

    def _tree_source_key(self, root: str, path: str) -> str: ...

    def _verify_impact_candidates(
        self, result: dict[str, Any], changed: list[str], generation: int
    ) -> dict[str, Any]: ...

    def _write_budget_roots(self, root: str, protected_roots: Iterable[str] = ...) -> tuple[str, ...] | None: ...

    def enforce_size_limit(
        self,
        *,
        max_bytes: int | None = ...,
        dry_run: bool = ...,
        max_files: int = ...,
        protected_roots: Iterable[str] = ...,
        allow_overshoot_recovery: bool = ...,
    ) -> dict[str, Any]: ...

    def find_declaration(self, root: str, symbol_name: str, path: str | None = ...) -> dict[str, Any]: ...

    def find_symbol(
        self,
        root: str,
        name_path_pattern: str,
        depth: int = ...,
        include_body: bool = ...,
        include_info: bool = ...,
        include_kinds: list[str] | None = ...,
        exclude_kinds: list[str] | None = ...,
        substring_matching: bool = ...,
        relative_path: str | None = ...,
        limit: int = ...,
        exact_matching: bool = ...,
    ) -> dict[str, Any]: ...

    def measure_storage(self) -> dict[str, int]: ...

    def prune(
        self, root: str, current_paths: Iterable[str], *, stale_paths: Iterable[str] | None = ...
    ) -> dict[str, Any]: ...

    def prune_unreferenced_parse_blobs(
        self, *, dry_run: bool = ..., max_blobs: int = ..., target_bytes: int | None = ...
    ) -> dict[str, Any]: ...

    def query(
        self,
        root: str,
        query: str,
        limit: int = ...,
        offset: int = ...,
        *,
        verify_freshness: bool = ...,
        _indexed_source_hashes: dict[str, str] | None = ...,
    ) -> dict[str, Any]: ...
