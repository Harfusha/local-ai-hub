"""Shared state and cross-mixin contracts of DeterministicEngine."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import sqlite3
    import threading
    from abc import abstractmethod
    from collections import Counter
    from typing import Any

    from .cache import MemoryLRUCache, SQLiteCache
    from .diff_parsers import (
        extract_cs_diff_defs, extract_go_diff_defs, extract_py_diff_defs,
        extract_rust_diff_defs, extract_ts_diff_defs,
    )


class DeterministicState:
    """The index owns initialization. Other stages share the same engine instance."""

    if TYPE_CHECKING:
        _lock: threading.RLock
        _stats: Counter[str]
        _manifest_blob_l1: MemoryLRUCache
        _manifest_blob_max: int
        _osv_cache: SQLiteCache
        config: dict[str, Any]
        code_index: Any
        evidence: Any
        repo_tools: Any
        max_manifest_bytes: int
        max_query_results: int
        direct_confidence: float
        enabled: bool
        KNOWN_CVE_SIGNATURES: dict[str, tuple[str, str]]
        _extract_py_diff_defs = staticmethod(extract_py_diff_defs)
        _extract_ts_diff_defs = staticmethod(extract_ts_diff_defs)
        _extract_cs_diff_defs = staticmethod(extract_cs_diff_defs)
        _extract_go_diff_defs = staticmethod(extract_go_diff_defs)
        _extract_rust_diff_defs = staticmethod(extract_rust_diff_defs)

        @abstractmethod
        def _connect(self, *, wal: bool = True) -> sqlite3.Connection: ...

        @abstractmethod
        def _generation(self, root: str, con: sqlite3.Connection | None = None) -> int: ...

        @abstractmethod
        def _bump_generation(self, con: sqlite3.Connection, root: str) -> int: ...

        @abstractmethod
        def _query_cache_get(self, root: str, generation: int, key: str) -> dict[str, Any] | None: ...

        @abstractmethod
        def _query_cache_put(self, root: str, generation: int, key: str, value: dict[str, Any]) -> None: ...

        @staticmethod
        @abstractmethod
        def _root(root: str) -> str: ...

        @staticmethod
        @abstractmethod
        def _language(path: str) -> str: ...

        @staticmethod
        @abstractmethod
        def _is_test(path: str) -> bool: ...

        @staticmethod
        @abstractmethod
        def _terms(query: str) -> list[str]: ...

        @staticmethod
        @abstractmethod
        def fold_brace_blocks(code: str, target_symbols: set[str] | None = None) -> str: ...

        @abstractmethod
        def detect_dead_code(self, root: str, limit: int = 50) -> dict[str, Any]: ...

        @abstractmethod
        def extract_api_spec(self, root: str, framework: str | None = None) -> dict[str, Any]: ...

        @abstractmethod
        def get_test_source_links(self, root: str, source_paths: list[str]) -> list[str]: ...

        @abstractmethod
        def query(self, root: str, query: str, limit: int | None = None) -> dict[str, Any]: ...

        @abstractmethod
        def update_file(self, root: str, path: str, content_hash: str | None = None) -> dict[str, Any]: ...
