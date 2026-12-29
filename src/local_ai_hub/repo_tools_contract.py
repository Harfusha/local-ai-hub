from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import threading
    from collections import OrderedDict
    from pathlib import Path
    from .repo_tools_models import GitSnapshot
    from collections.abc import Callable
    from .repo_tools_models import GitFileInventory
    from collections.abc import Iterable
    from .repo_tools_constants import _UNSET_GIT_INVENTORY
    import os

class RepoToolsContract:
    """Type contract shared by the repository tool mixins."""
    if TYPE_CHECKING:
        _git_files_cache: dict[str, tuple[float, tuple[str, ...], str | None]]
        _git_files_lock: threading.RLock
        _git_files_slow_until: dict[str, float]
        _git_grep_slow_until: dict[str, float]
        _git_snapshot_cache: dict[str, tuple[float, GitSnapshot]]
        _git_snapshot_slow_until: dict[str, float]
        _git_stats: dict[str, int]
        _hash_only_cache: OrderedDict[str, tuple[int, int, int, int, str, bool]]
        _hash_only_max_entries: int
        _resolved_paths: OrderedDict[tuple[str, str], tuple[Path, Path] | None]
        _resolved_paths_lock: threading.Lock
        _ripgrep_slow_until: dict[str, float]
        _rg: str | None
        _snapshot_bytes: int
        _snapshot_lock: threading.RLock
        _snapshots: OrderedDict[str, tuple[int, int, int, int, str, list[str], int]]
        config: dict[str, Any]
        extensions: set[str]
        git_files_cache_ttl: float
        git_files_slow_cooldown: float
        git_files_timeout: float
        git_grep_timeout: float
        ignore_dirs: set[str]
        ignore_extensions: set[str]
        max_file_bytes: int
        max_files: int
        max_hits: int
        max_search_terms: int
        max_snippets_per_file: int
        prefer_git: bool
        python_fallback_max_files: int
        ripgrep_slow_cooldown: float
        ripgrep_timeout: float
        snapshot_hits: int
        snapshot_misses: int
        snapshot_verified_rehashes: int
        snippet_lines: int
        special_filenames: set[str]
        use_git_grep: bool
        use_ripgrep: bool

        def _cache_identity(self, path: Path, stat: os.stat_result) -> tuple[tuple[int, int, int, int], bool]:
            ...

        def _exact_search_page(self, base: Path, query: str, limit: int, offset: int, context_lines: int | None, project_settings: Any | None, git_inventory: Any, force_include_paths: list[str] | tuple[str, ...], path_priority: Callable[[str], tuple[int, int, int]] | None, installation_intent_priority: bool) -> dict[str, Any]:
            ...

        @staticmethod
        def _format_search_snippet(lines: Any, start: int, end: int, *, max_line_chars: int=1000, max_total_chars: int=4000) -> str:
            ...

        def _git_files(self, root: Path, *, max_files: int | None=None, force: bool=False, pathspecs: tuple[str, ...]=(), inventory_status: dict[str, Any] | None=None, deadline: float | None=None, inventory_max_file_bytes: int | None=None, refresh_changes: bool=False, selected_pattern: str | None=None) -> GitFileInventory | None:
            ...

        def _git_grep_candidates(self, base: Path, terms: list[str], max_matches: int, *, whole_word: bool=False) -> tuple[list[tuple[str, int]] | None, bool]:
            ...

        @classmethod
        def _git_parse_status(cls, raw: bytes) -> list[tuple[str, str, str, str, str | None]]:
            ...

        def _git_snapshot_run(self, base: Path, *args: str) -> bytes:
            ...

        @staticmethod
        def _in_search_scope(base: Path, target: Path, scope: Path) -> bool:
            ...

        @staticmethod
        def _invalid_search_scope(base: Path, exc: ValueError) -> dict[str, Any]:
            ...

        @staticmethod
        def _inventory_path_safe(base: Path, path: Path) -> bool:
            ...

        def _is_ignored_relative_path(self, relative: Path) -> bool:
            ...

        def _iter_files_with_stat(self, root: str, max_depth: int=25, *, project_settings: Any | None=None, max_files: int | None=None, inventory_status: dict[str, Any] | None=None, inventory_deadline: float | None=None, inventory_max_file_bytes: int | None=None, after_path: str | None=None) -> Iterable[tuple[Path, os.stat_result]]:
            ...

        def _iter_project_search_files(self, base: Path, project_settings: Any, max_depth: int, *, git_inventory: Any=_UNSET_GIT_INVENTORY, candidate_limit: int | None=None, candidate_priority_terms: Iterable[str]=(), candidate_path_priority: Callable[[str], int] | None=None, phase_timings_ms: dict[str, float] | None=None, search_scope: Path | None=None) -> Iterable[Path]:
            ...

        @staticmethod
        def _line_matches(line: str, terms: list[str], literal: str) -> list[str]:
            ...

        @staticmethod
        def _path_control_matches(path: str, prefixes: tuple[str, ...]) -> bool:
            ...

        def _path_extension_is_searchable(self, path: str | os.PathLike[str], *, project_settings: Any | None=None) -> bool:
            ...

        def _project_file_allowed(self, base: Path, path: Path, project_settings: Any, *, force_include: bool=False, project_path_policy: Any | None=None) -> bool:
            ...

        @staticmethod
        def _project_path_matches(relative: str, patterns: tuple[str, ...]) -> bool:
            ...

        @staticmethod
        def _project_settings_values(project_settings: Any | None) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], int | None]:
            ...

        def _read_search_snapshots(self, jobs: list[tuple[Any, Path]]) -> Iterable[tuple[Any, str | None, list[str] | None, OSError | None]]:
            ...

        def _read_snapshot(self, path: Path, *, stat: os.stat_result | None=None, force: bool=False, max_bytes: int | None=None) -> tuple[str, list[str]]:
            ...

        @staticmethod
        def _resolve_inventory_path_safe_with_stat(base: Path, path: Path, *, resolved_base: Path | None=None) -> tuple[Path, Path, os.stat_result] | None:
            ...

        def _resolve_under_base(self, base: Path, raw: str | Path) -> tuple[Path, Path] | None:
            ...

        def _ripgrep_candidates(self, base: Path, terms: list[str], max_matches: int, *, candidate_paths: list[Path] | None=None, scope_path: Path | None=None, whole_word: bool=False) -> tuple[list[tuple[str, int]] | None, bool]:
            ...

        @staticmethod
        def _root(root: str) -> Path:
            ...

        @staticmethod
        def _search_scope(base: Path, path: str='') -> Path:
            ...

        def _search_terms(self, query: str) -> tuple[list[str], str]:
            ...

        def _terms(self, query: str) -> list[str]:
            ...

        def _validated_context_path(self, base: Path, value: Any, field: str, *, reject_symlink: bool=True) -> tuple[str, Path]:
            ...

        def git_snapshot(self, root: str) -> GitSnapshot:
            ...

        def invalidate_snapshot(self, path: Path) -> None:
            ...

        def iter_files(self, root: str, max_depth: int=25, *, project_settings: Any | None=None, max_files: int | None=None) -> Iterable[Path]:
            ...

        def search(self, root: str, query: str, limit: int=12, context_lines: int | None=None, *, project_settings: Any | None=None, path: str='', git_inventory: Any=_UNSET_GIT_INVENTORY, candidate_paths: list[str] | tuple[str, ...] | None=None, candidate_query: str | None=None, offset: int=0, exact_count: bool=False, force_include_paths: list[str] | tuple[str, ...]=(), path_priority: Callable[[str], tuple[int, int, int]] | None=None, candidate_path_priority: Callable[[str], int] | None=None, candidate_hint_paths: tuple[str, ...]=(), installation_intent_priority: bool=True) -> dict[str, Any]:
            ...
