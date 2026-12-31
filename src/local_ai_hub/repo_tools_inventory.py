from __future__ import annotations

from collections import OrderedDict
import hashlib
import operator
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING, Any, Iterable

from .process_utils import canonical_root, clean_git_env, hidden_run_kwargs, popen_managed, terminate_tree
from .repo_tools_constants import MAX_EXACT_GIT_PATH_BYTES, MAX_EXACT_GIT_PATHS
from .repo_tools_models import (
    FileTooLargeError,
    GitFileInventory,
    GitSnapshot,
    _BoundedSortedPaths,
)
from .repo_tools_path_helpers import (
    _matches_find_files_pattern,
    _record_security_inventory_issue,
    is_root_archive_path,
)


if TYPE_CHECKING:
    from .repo_tools import RepositoryTools as RepositoryTools
else:
    RepositoryTools = None

# Source formats not covered by the built-in audit patterns. Other files are
# outside the audit scope and do not imply missing source coverage.
_AUDIT_UNSUPPORTED_SOURCE = frozenset({
    ".java", ".kt", ".kts", ".rb", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp",
    ".sql", ".sh", ".bash", ".ps1", ".scala", ".dart", ".vue", ".svelte",
})


def _record_out_of_scope(status: dict[str, Any], path: Path) -> None:
    status["out_of_scope_files"] = status.get("out_of_scope_files", 0) + 1
    suffix = security_file_extension(path)
    if "audit_extensions" in status and suffix in _AUDIT_UNSUPPORTED_SOURCE:
        counts = status.setdefault("unsupported_source_types", {})
        counts[suffix] = counts.get(suffix, 0) + 1


def _record_ignored_file(status: dict[str, Any] | None, path: Path) -> None:
    if status is None:
        return
    status["ignored_files"] = status.get("ignored_files", 0) + 1
    if security_file_extension(path) in status.get("audit_extensions", ()):
        status["ignored_audit_files"] = status.get("ignored_audit_files", 0) + 1


def security_file_extension(path: Path) -> str:
    # Environment files commonly have no suffix or use a deployment name.
    name = path.name.lower()
    return ".env" if name == ".env" or name.startswith(".env.") else path.suffix.lower()


def _inventory_extension_allowed(path: Path, extensions: Any, special_names: set[str], audit: bool) -> bool:
    if audit:
        return security_file_extension(path) in extensions
    return not extensions or path.suffix.lower() in extensions or path.name.lower() in special_names


def _find_files_path_matches(root: Path, rel: str, pattern: str) -> bool:
    # Use the same lexical Path normalization and matcher as find_files, not
    # Git pathspec semantics (literal, case-sensitive, no basename alternative).
    candidate = root / rel
    try:
        relative = str(candidate.relative_to(root)).replace("\\", "/")
    except ValueError:
        return False
    return _matches_find_files_pattern(relative, candidate.name, pattern)


class _FindFilesRetention:
    """Keep a complete small root; on first unique overflow retain only matches."""

    def __init__(self, root: Path, limit: int, pattern: str | None):
        self.root = root
        self.limit = limit
        self.pattern = pattern
        self.scope_pattern: str | None = None
        self.full_paths: set[str] | None = set() if pattern is not None else None
        self.bounded = _BoundedSortedPaths(limit) if pattern is None else None

    def add(self, rel: str) -> None:
        if self.full_paths is not None:
            if rel in self.full_paths:
                return
            if len(self.full_paths) < self.limit:
                self.full_paths.add(rel)
                return
            # Convert before dropping any unique path. No second inventory.
            assert self.pattern is not None
            self.scope_pattern = self.pattern
            self.bounded = _BoundedSortedPaths(self.limit)
            for previous in self.full_paths:
                if _find_files_path_matches(self.root, previous, self.pattern):
                    self.bounded.add(previous)
            self.full_paths = None
        assert self.bounded is not None
        if self.scope_pattern is None or _find_files_path_matches(self.root, rel, self.scope_pattern):
            self.bounded.add(rel)

    def finish(self) -> tuple[list[str], bool]:
        if self.full_paths is not None:
            return sorted(self.full_paths), True
        assert self.bounded is not None
        return self.bounded.finish()


def _project_cached_git_inventory(root: Path, paths: tuple[str, ...], limit: int,
                                  selected_pattern: str | None, deadline: float | None) -> GitFileInventory:
    if len(paths) <= limit or selected_pattern is None:
        return GitFileInventory([root / rel for rel in paths[:limit]], complete=len(paths) <= limit)
    # The complete root may have grown through existing status deltas. A new
    # pattern-specific result must still obey the root path/byte and time bounds.
    scope = None if selected_pattern == "*" else selected_pattern
    bounded = _BoundedSortedPaths(limit) if scope is not None else None
    if len(paths) > MAX_EXACT_GIT_PATHS:
        return GitFileInventory([], complete=False, scope_pattern=scope, limit_reason="raw_scan")
    scanned_bytes = 0
    for rel in paths:
        scanned_bytes += len(rel.encode("utf-8", errors="surrogateescape")) + 1
        if scanned_bytes > MAX_EXACT_GIT_PATH_BYTES or (deadline is not None and time.monotonic() >= deadline):
            return GitFileInventory([], complete=False, scope_pattern=scope, limit_reason="raw_scan")
        if bounded is not None and scope is not None and _find_files_path_matches(root, rel, scope):
            bounded.add(rel)
    if deadline is not None and time.monotonic() >= deadline:
        return GitFileInventory([], complete=False, scope_pattern=scope, limit_reason="raw_scan")
    if bounded is None:
        return GitFileInventory([root / rel for rel in paths[:limit]], complete=False, limit_reason="retained_paths")
    rels, complete = bounded.finish()
    return GitFileInventory([root / rel for rel in rels], complete=complete, scope_pattern=scope,
                            limit_reason=None if complete else "retained_paths")


from .repo_tools_contract import RepoToolsContract


class RepoToolsInventoryMixin(RepoToolsContract):
    def __init__(self, config: dict[str, Any]):
        self.config = config
        rag = config.get("rag", {})
        search = config.get("search", {})
        self.extensions = {str(x).lower() for x in rag.get("extensions", [])}
        self.special_filenames = {str(x).lower() for x in search.get("special_filenames", [
            "dockerfile", "containerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
            "makefile", "gnumakefile", "justfile", "gemfile", "pipfile", ".env", ".env.example", ".env.sample",
            ".gitlab-ci.yml", ".gitlab-ci.yaml", "azure-pipelines.yml", "azure-pipelines.yaml",
            "pytest.ini", "tox.ini", "phpunit.xml", "phpunit.xml.dist", "phpstan.neon", "phpstan.neon.dist",
        ])}
        default_ignore_dirs = {
            ".git", ".svn", ".hg", ".idea", ".vscode", ".venv", "venv", "tool-envs", "node_modules",
            "vendor", "dist", "build", "bin", "obj", "coverage", ".next", ".cache",
            "library", "temp", "logs", "usersettings", "packagestore", "memorycaptures", "builds",
            ".serena", ".local-ai-hub", ".codegraphcontext", ".handoff",
            ".t03-main-preflight-overlay", ".system_generated",
            ".pytest_cache", ".mypy_cache", ".ruff_cache",
        }
        self.ignore_dirs = {str(name).lower() for name in rag.get("ignore_dirs", [])} | default_ignore_dirs
        self.ignore_extensions = {str(x).lower() for x in rag.get("ignore_extensions", [
            ".meta", ".asset", ".prefab", ".mat", ".unity", ".anim", ".controller",
            ".overridecontroller", ".physicmaterial", ".physicsmaterial2d", ".guiskin",
            ".mask", ".cubemap", ".flare", ".fontsettings", ".terrainlayer",
            ".mesh", ".fbx", ".obj", ".blend", ".tga", ".psd", ".png", ".jpg", ".jpeg",
            ".wav", ".mp3", ".ogg", ".shadergraph", ".shadersubgraph"
        ])}
        self.max_file_bytes = int(rag.get("max_file_bytes", 2_000_000))
        self.max_files = int(search.get("max_files", 8000))
        self.python_fallback_max_files = max(
            1, min(max(1, self.max_files), int(search.get("python_fallback_max_files", self.max_files)))
        )
        self.max_hits = int(search.get("max_hits", 80))
        self.max_search_terms = max(4, int(search.get("max_terms", 12)))
        self.snippet_lines = int(search.get("snippet_lines", 5))
        self.max_snippets_per_file = int(search.get("max_snippets_per_file", 3))
        self.prefer_git = bool(search.get("prefer_git_files", True))
        self.use_ripgrep = bool(search.get("use_ripgrep_if_available", True))
        self.ripgrep_timeout = max(0.5, float(search.get("ripgrep_timeout_seconds", 15.0)))
        self.ripgrep_slow_cooldown = max(1.0, float(search.get("ripgrep_slow_cooldown_seconds", 15.0)))
        self.git_grep_timeout = max(0.5, float(search.get("git_grep_timeout_seconds", min(10.0, self.ripgrep_timeout))))
        self.git_files_timeout = max(0.5, float(search.get("git_files_timeout_seconds", 15.0)))
        self.git_files_cache_ttl = max(0.0, float(search.get("git_files_cache_ttl_seconds", 3.0)))
        self.git_files_slow_cooldown = max(1.0, float(search.get("git_files_slow_cooldown_seconds", 15.0)))
        self.use_git_grep = bool(search.get("use_git_grep_fallback", True))
        self._rg = shutil.which("rg") if self.use_ripgrep else None
        self._git_files_lock = threading.RLock()
        self._git_files_cache: dict[str, tuple[float, tuple[str, ...], str | None]] = {}
        self._git_files_metadata_status: dict[str, tuple[tuple[str, str], ...]] = {}
        self._git_blob_cache: dict[str, tuple[float, dict[str, str]]] = {}
        self._git_snapshot_cache: dict[str, tuple[float, GitSnapshot]] = {}
        self._git_snapshot_slow_until: dict[str, float] = {}
        self._git_files_slow_until: dict[str, float] = {}
        self._git_files_flights: dict[str, threading.Lock] = {}
        self._git_grep_slow_until: dict[str, float] = {}
        self._ripgrep_slow_until: dict[str, float] = {}
        self._git_stats = {"file_list_hits": 0, "file_list_misses": 0, "file_list_timeouts": 0, "file_list_coalesced": 0, "grep_timeouts": 0, "grep_cooldown_skips": 0, "ripgrep_timeouts": 0, "ripgrep_cooldown_skips": 0, "python_search_fallbacks": 0, "snapshot_hits": 0, "snapshot_misses": 0, "snapshot_degraded": 0}
        snap = config.get("snapshot_cache", {})
        self.snapshot_max_entries = max(64, int(snap.get("max_entries", max(4096, self.max_files))))
        self.snapshot_max_bytes = max(8_000_000, int(snap.get("max_bytes", 256_000_000)))
        self._snapshot_lock = threading.RLock()
        self._snapshots: OrderedDict[str, tuple[int, int, int, int, str, list[str], int]] = OrderedDict()
        self._hash_only_cache: OrderedDict[str, tuple[int, int, int, int, str, bool]] = OrderedDict()
        self._hash_only_max_entries = 8192
        self._snapshot_bytes = 0
        self.snapshot_hits = 0
        self.snapshot_misses = 0
        self.snapshot_verified_rehashes = 0
        self._resolved_paths_lock = threading.Lock()
        self._resolved_paths: OrderedDict[tuple[str, str], tuple[Path, Path] | None] = OrderedDict()
        self._resolved_paths_max = 8192

    def _resolve_under_base(self, base: Path, raw: str | Path) -> tuple[Path, Path] | None:
        raw_str = str(raw)
        key = (str(base), raw_str)
        with self._resolved_paths_lock:
            if key in self._resolved_paths:
                self._resolved_paths.move_to_end(key)
                return self._resolved_paths[key]
        try:
            p = Path(raw_str)
            resolved = (base / p).resolve(strict=False) if not p.is_absolute() else p.resolve(strict=False)
            relative = resolved.relative_to(base)
            res: tuple[Path, Path] | None = (resolved, relative)
        except (OSError, RuntimeError, ValueError):
            res = None
        with self._resolved_paths_lock:
            if len(self._resolved_paths) >= self._resolved_paths_max:
                self._resolved_paths.popitem(last=False)
            self._resolved_paths[key] = res
        return res

    @staticmethod
    def _root(root: str) -> Path:
        canon = canonical_root(root)
        path = Path(canon)
        if not path.is_dir():
            raise ValueError(f"root directory does not exist: {path}")
        return path

    def _git_head_revision(self, root: Path, *, deadline: float | None = None) -> str | None:
        """Read the bounded current commit identity used to validate cached paths."""
        remaining = min(
            0.5,
            self.git_files_timeout,
            self.git_files_timeout if deadline is None else max(0.0, deadline - time.monotonic()),
        )
        if remaining <= 0:
            return None

        process = None
        timer = None
        timed_out = threading.Event()
        try:
            process = popen_managed(
                ["git", "--no-optional-locks", "-C", str(root), "rev-parse", "--verify", "HEAD"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **hidden_run_kwargs(text=False),
            )

            def kill_on_timeout() -> None:
                if process is not None and process.poll() is None:
                    timed_out.set()
                    try:
                        terminate_tree(process.pid, grace_seconds=0.1, process_handle=process)
                    except (OSError, ValueError):
                        pass

            timer = threading.Timer(remaining, kill_on_timeout)
            timer.daemon = True
            timer.start()
            if process.stdout is None:
                return None
            output = process.stdout.read(128)
            if not isinstance(output, bytes):
                return None
            if len(output) >= 128 or timed_out.is_set():
                return None
            try:
                return_code = process.wait(timeout=max(0.001, remaining))
            except (TypeError, subprocess.TimeoutExpired):
                return None
            if timed_out.is_set() or return_code != 0:
                return None
            revision = output.strip().decode("ascii")
            if len(revision) not in {40, 64} or any(
                character not in "0123456789abcdefABCDEF" for character in revision
            ):
                return None
            return revision.lower()
        except (OSError, UnicodeDecodeError, subprocess.TimeoutExpired):
            return None
        finally:
            if timer is not None:
                timer.cancel()
            if process is not None and process.poll() is None:
                try:
                    terminate_tree(process.pid, grace_seconds=0.1, process_handle=process)
                    process.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired, TypeError):
                    pass
            if process is not None and process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass

    def _git_status_changes(
        self,
        root: Path,
        *,
        deadline: float | None = None,
        pin_worktree: bool = False,
    ) -> list[tuple[str, str]] | None:
        """Return bounded changed paths from Git without enumerating the full inventory."""
        remaining = min(
            1.0,
            self.git_files_timeout,
            self.git_files_timeout if deadline is None else max(0.0, deadline - time.monotonic()),
        )
        if remaining <= 0:
            return None

        process = None
        timer = None
        timed_out = threading.Event()
        try:
            command = ["git", "--no-optional-locks", "-C", str(root)]
            environment: dict[str, Any] = {}
            if pin_worktree:
                # Priority evidence is relative to the registered project, not
                # an enclosing repo or a Git environment inherited from an agent.
                try:
                    root = self._root(str(root))
                    marker = root / ".git"
                    marker_stat = marker.stat(follow_symlinks=False)
                except (OSError, ValueError, RuntimeError):
                    return None
                if (not (stat.S_ISDIR(marker_stat.st_mode) or stat.S_ISREG(marker_stat.st_mode))
                        or (getattr(marker_stat, "st_file_attributes", 0)
                            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))):
                    return None
                command = ["git", "--no-optional-locks", "-C", str(root),
                           "--git-dir", str(marker), "--work-tree", str(root)]
                environment["env"] = clean_git_env()
            process = popen_managed(
                [*command, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **environment,
                **hidden_run_kwargs(text=False),
            )

            def kill_on_timeout() -> None:
                if process is not None and process.poll() is None:
                    timed_out.set()
                    try:
                        terminate_tree(process.pid, grace_seconds=0.1, process_handle=process)
                    except (OSError, ValueError):
                        pass

            timer = threading.Timer(remaining, kill_on_timeout)
            timer.daemon = True
            timer.start()
            if process.stdout is None:
                return None

            changes: list[tuple[str, str]] = []
            pending = bytearray()
            scanned_bytes = 0
            status_deadline = time.monotonic() + remaining
            while True:
                chunk = process.stdout.read(64 * 1024)
                if not chunk:
                    break
                scanned_bytes += len(chunk)
                if scanned_bytes > MAX_EXACT_GIT_PATH_BYTES:
                    return None
                pending.extend(chunk)
                while True:
                    separator = pending.find(0)
                    if separator < 0:
                        if len(pending) > 64 * 1024:
                            return None
                        break
                    record = bytes(pending[:separator])
                    del pending[:separator + 1]
                    if not record:
                        continue
                    if len(record) < 4 or record[2:3] != b" ":
                        return None
                    status = record[:2].decode("ascii", errors="strict")
                    relative = record[3:].decode("utf-8", errors="surrogateescape").replace("\\", "/")
                    windows_path = PureWindowsPath(relative)
                    if (
                        not relative
                        or relative.startswith("/")
                        or Path(relative).is_absolute()
                        or windows_path.drive
                        or ".." in relative.split("/")
                    ):
                        return None
                    changes.append((status, relative))
                    if len(changes) > MAX_EXACT_GIT_PATHS:
                        return None
            if pending or timed_out.is_set():
                return None
            try:
                return_code = process.wait(timeout=max(0.001, status_deadline - time.monotonic()))
            except (TypeError, subprocess.TimeoutExpired):
                return None
            if timed_out.is_set() or return_code != 0:
                return None
            return changes
        except (OSError, UnicodeDecodeError, subprocess.TimeoutExpired):
            return None
        finally:
            if timer is not None:
                timer.cancel()
            if process is not None and process.poll() is None:
                try:
                    terminate_tree(process.pid, grace_seconds=0.1, process_handle=process)
                    process.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired, TypeError):
                    pass
            if process is not None and process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass

    @staticmethod
    def _apply_git_status_changes(
        cached_paths: tuple[str, ...],
        changes: list[tuple[str, str]],
    ) -> tuple[str, ...] | None:
        """Apply path additions and removals; ignore content-only modifications."""
        paths = set(cached_paths)
        for status, relative in changes:
            if any(part.lower() == ".gitignore" for part in relative.split("/")):
                return None
            if "D" in status:
                paths.discard(relative)
            elif status == "??" or "A" in status:
                paths.add(relative)
        if len(paths) > MAX_EXACT_GIT_PATHS:
            return None
        return tuple(sorted(paths))

    def _git_files(self, root: Path, *, max_files: int | None = None, force: bool = False,
                   pathspecs: tuple[str, ...] = (),
                   inventory_status: dict[str, Any] | None = None,
                   deadline: float | None = None,
                   inventory_max_file_bytes: int | None = None,
                   refresh_changes: bool = False,
                   selected_pattern: str | None = None,
                   after_path: str | None = None) -> GitFileInventory | None:
        """Stream a bounded tracked + untracked Git inventory.

        At most ``max_files`` paths are retained (the default hard bound is
        ``MAX_EXACT_GIT_PATHS``); ``complete=False`` marks a further eligible path.
        The NUL-delimited subprocess output is consumed in fixed-size chunks.
        """
        if not self.prefer_git or not (root / ".git").exists():
            return None
        limit = self.max_files if max_files is None else max(0, int(max_files))
        if (not isinstance(pathspecs, tuple) or len(pathspecs) > 64 or any(
            type(value) is not str or not value or "\x00" in value
            or value.startswith(("/", "\\")) or Path(value).is_absolute() or PureWindowsPath(value).drive
            or any(part in {".", ".."} for part in value.replace("\\", "/").split("/"))
            for value in pathspecs
        )):
            return None
        if (type(selected_pattern) is not str or not selected_pattern or limit <= 0 or max_files is not None
                or not refresh_changes or pathspecs or inventory_status is not None or inventory_max_file_bytes is not None):
            selected_pattern = None
        key = str(root)
        if pathspecs:
            key += "\0hints"
        now = time.monotonic()
        root_resolved = root.resolve(strict=False)
        with self._git_files_lock:
            cached = self._git_files_cache.get(key)
            cache_valid = bool(
                after_path is None and not pathspecs and not force and cached
                and (self.git_files_cache_ttl <= 0 or now - cached[0] <= self.git_files_cache_ttl)
            )
            if cached is not None and cache_valid and not refresh_changes:
                self._git_stats["file_list_hits"] += 1
                return _project_cached_git_inventory(root_resolved, cached[1], limit, selected_pattern, deadline)
            if not cache_valid and now < self._git_files_slow_until.get(key, 0.0):
                return None
            flight = self._git_files_flights.setdefault(key, threading.Lock())

        remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
        if remaining is not None and remaining <= 0:
            return None
        wait_timeout = self.git_files_timeout + 0.25 if remaining is None else min(self.git_files_timeout + 0.25, remaining)
        if not flight.acquire(timeout=wait_timeout):
            with self._git_files_lock:
                self._git_stats["file_list_coalesced"] += 1
            return None
        process = None
        timer = None
        timed_out = threading.Event()
        try:
            now = time.monotonic()
            cached_paths = None
            with self._git_files_lock:
                cached = self._git_files_cache.get(key)
                cache_valid = bool(
                    after_path is None and not pathspecs and not force and cached
                    and (self.git_files_cache_ttl <= 0 or now - cached[0] <= self.git_files_cache_ttl)
                )
                if cached is not None and cache_valid and not refresh_changes:
                    self._git_stats["file_list_hits"] += 1
                    self._git_stats["file_list_coalesced"] += 1
                    return _project_cached_git_inventory(root_resolved, cached[1], limit, selected_pattern, deadline)
                if not cache_valid and now < self._git_files_slow_until.get(key, 0.0):
                    return None
                if cached is not None and cache_valid and refresh_changes:
                    cached_paths = cached[1]
                else:
                    self._git_stats["file_list_misses"] += 1

            # Metadata paging can reuse a complete full-root path snapshot only
            # while its HEAD and exact status evidence remain unchanged. A
            # changed status could add a path before the caller's cursor, so a
            # delta is not safe for continuing that cursor.
            metadata_page = inventory_status is not None and not pathspecs
            with self._git_files_lock:
                metadata_status = self._git_files_metadata_status.get(key)
            if metadata_page and after_path not in (None, "") and (
                cached is None or cached[2] is None or metadata_status is None
            ):
                _record_security_inventory_issue(inventory_status, root, "inventory_changed")
                return GitFileInventory([], complete=False)
            if metadata_page and cached is not None and cached[2] is not None and metadata_status is not None:
                changes = self._git_status_changes(root, deadline=deadline)
                current_head = self._git_head_revision(root, deadline=deadline)
                if changes == list(metadata_status) and current_head == cached[2]:
                    updated_paths = cached[1]
                    scanned_bytes = sum(
                        len(rel.encode("utf-8", errors="surrogateescape")) + 1
                        for rel in updated_paths
                    )
                    if len(updated_paths) <= MAX_EXACT_GIT_PATHS and scanned_bytes <= MAX_EXACT_GIT_PATH_BYTES:
                        projected: list[Path] = []
                        for rel in updated_paths:
                            if after_path not in (None, "") and rel <= after_path:
                                continue
                            if deadline is not None and time.monotonic() >= deadline:
                                _record_security_inventory_issue(inventory_status, root, "time_limit")
                                return GitFileInventory([], complete=False, limit_reason="raw_scan")
                            projected.append(root_resolved / rel)
                        with self._git_files_lock:
                            self._git_stats["file_list_hits"] += 1
                        return GitFileInventory(projected, complete=True)
                if after_path not in (None, ""):
                    _record_security_inventory_issue(inventory_status, root, "inventory_changed")
                    return GitFileInventory([], complete=False)

            if cached is not None and cached_paths is not None:
                changes = self._git_status_changes(root, deadline=deadline)
                current_head = self._git_head_revision(root, deadline=deadline)
                updated_paths = None
                if cached[2] is not None and current_head == cached[2] and changes is not None:
                    updated_paths = self._apply_git_status_changes(cached_paths, changes)
                if updated_paths is not None:
                    with self._git_files_lock:
                        # A delta cannot certify new clean commits. Only a full inventory renews TTL.
                        if self._git_files_cache.get(key) is cached:
                            self._git_files_cache[key] = (cached[0], updated_paths, cached[2])
                        self._git_stats["file_list_hits"] += 1
                    return _project_cached_git_inventory(root_resolved, updated_paths, limit, selected_pattern, deadline)

            metadata_snapshot = inventory_status is not None and after_path in (None, "") and not pathspecs
            cache_result = (
                after_path in (None, "") and not pathspecs and (
                    (inventory_status is None and (max_files is None or max_files >= self.max_files))
                    or metadata_snapshot
                )
            )
            head_before = self._git_head_revision(root, deadline=deadline) if cache_result else None
            command = ["git", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z"]
            if pathspecs:
                command.extend(["--", *(f":(literal){path}" for path in pathspecs)])
            process = popen_managed(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                **hidden_run_kwargs(text=False),
            )

            def kill_on_timeout() -> None:
                if process is not None and process.poll() is None:
                    timed_out.set()
                    try:
                        terminate_tree(process.pid, grace_seconds=0.1, process_handle=process)
                    except (OSError, ValueError):
                        pass

            git_timeout = self.git_files_timeout if deadline is None else min(self.git_files_timeout, max(0.0, deadline - time.monotonic()))
            if git_timeout <= 0:
                return None
            inventory_deadline = time.monotonic() + git_timeout
            timer = threading.Timer(git_timeout, kill_on_timeout)
            timer.daemon = True
            timer.start()
            inventory_limit = MAX_EXACT_GIT_PATHS if metadata_snapshot else limit
            inventory_paths = (
                _FindFilesRetention(root_resolved, limit, selected_pattern)
                if selected_pattern not in (None, "*") else _BoundedSortedPaths(inventory_limit)
            )
            snapshot_paths = _BoundedSortedPaths(MAX_EXACT_GIT_PATHS) if metadata_snapshot else None
            pending = bytearray()
            scanned_paths = 0
            scanned_bytes = 0
            scan_capped = False

            def consider(raw: bytes) -> bool:
                nonlocal scanned_paths, scanned_bytes, scan_capped
                if deadline is not None and time.monotonic() >= deadline:
                    scan_capped = True
                    _record_security_inventory_issue(inventory_status, root, "time_limit")
                    return False
                if not raw:
                    return True
                scanned_paths += 1
                scanned_bytes += len(raw) + 1
                if scanned_paths > MAX_EXACT_GIT_PATHS or scanned_bytes > MAX_EXACT_GIT_PATH_BYTES:
                    scan_capped = True
                    return False
                rel = raw.decode("utf-8", errors="surrogateescape").replace("\\", "/")
                if after_path is not None:
                    if rel <= after_path:
                        return True
                    # Git interleaves untracked and tracked runs. Continue counting
                    # every raw entry and admitting late smaller names, but defer
                    # metadata beyond the monotonically shrinking page boundary.
                    if isinstance(inventory_paths, _BoundedSortedPaths) and inventory_paths.beyond_confirmed_page(rel):
                        return True
                if ".." in rel.split("/") or rel.startswith("/"):
                    candidate = (root / rel).resolve(strict=False)
                    try:
                        candidate.relative_to(root)
                    except ValueError:
                        return True
                if snapshot_paths is not None:
                    snapshot_paths.add(rel)
                if max_files is not None and not metadata_snapshot:
                    relative = Path(rel)
                    if after_path is not None and is_root_archive_path(relative):
                        _record_ignored_file(inventory_status, relative)
                        return True
                    if any(part.lower() in self.ignore_dirs for part in relative.parts[:-1]):
                        if inventory_status is not None:
                            inventory_status["ignored_files"] = inventory_status.get("ignored_files", 0) + 1
                        return True
                    if relative.suffix.lower() in self.ignore_extensions:
                        _record_ignored_file(inventory_status, relative)
                        return True
                    extensions = inventory_status.get("audit_extensions", self.extensions) if inventory_status is not None else self.extensions
                    if not _inventory_extension_allowed(relative, extensions, self.special_filenames, inventory_status is not None and "audit_extensions" in inventory_status):
                        if inventory_status is not None:
                            _record_out_of_scope(inventory_status, relative)
                        return True
                    # Keep the no-follow leaf metadata from this traversal.
                    # Retained paths get a fresh independent check before yield.
                    checked = (self._resolve_inventory_path_safe_with_stat(
                        root, root / rel, resolved_base=root_resolved,
                    ) if inventory_status is not None else None)
                    if inventory_status is not None and checked is None:
                        try:
                            intentional_link = self._inventory_path_has_link(root, root / rel)
                            if intentional_link:
                                inventory_status["excluded_link_paths"] = int(inventory_status.get("excluded_link_paths", 0)) + 1
                            else:
                                _record_security_inventory_issue(inventory_status, root, "unavailable_path", root / rel)
                        except FileNotFoundError:
                            pass
                        except (OSError, ValueError):
                            _record_security_inventory_issue(inventory_status, root, "inventory_error", root / rel)
                        return True
                    try:
                        file_byte_limit = self.max_file_bytes if inventory_max_file_bytes is None else inventory_max_file_bytes
                        info = checked[2] if checked is not None else (root / rel).stat()
                        if info.st_size > file_byte_limit:
                            _record_security_inventory_issue(inventory_status, root, "oversized_file", root / rel)
                            return True
                    except FileNotFoundError:
                        return True
                    except OSError:
                        _record_security_inventory_issue(inventory_status, root, "inventory_error", root / rel)
                        return True
                inventory_paths.add(rel)
                return True

            assert process.stdout is not None
            while True:
                chunk = process.stdout.read(64 * 1024)
                if not chunk:
                    break
                pending.extend(chunk)
                while True:
                    separator = pending.find(0)
                    if separator < 0:
                        if len(pending) > 64 * 1024:
                            raise OSError("Git path exceeded bounded inventory buffer")
                        break
                    raw = bytes(pending[:separator])
                    del pending[:separator + 1]
                    if not consider(raw):
                        break
                if scan_capped:
                    break
            if pending and not scan_capped:
                consider(bytes(pending))
            rels, within_limit = inventory_paths.finish()
            scope_pattern = getattr(inventory_paths, "scope_pattern", None)
            if scan_capped:
                try:
                    terminate_tree(process.pid, grace_seconds=0.1, process_handle=process)
                except (OSError, ValueError):
                    pass
            try:
                return_code = process.wait(timeout=max(0.001, inventory_deadline - time.monotonic()))
            except TypeError:
                return None
            if timed_out.is_set() or (return_code != 0 and not scan_capped):
                if timed_out.is_set():
                    with self._git_files_lock:
                        self._git_stats["file_list_timeouts"] += 1
                        self._git_files_slow_until[key] = time.monotonic() + self.git_files_slow_cooldown
                return None
            # The final conversion/sort may cross the lookup deadline after the
            # last raw path, even if the child already exited successfully.
            if selected_pattern is not None and deadline is not None and time.monotonic() >= deadline:
                scan_capped = True
            complete = within_limit and not scan_capped
            inventory = GitFileInventory(
                [(root_resolved / rel) for rel in rels], complete=complete, scope_pattern=scope_pattern,
                limit_reason=(
                    ("raw_scan" if scan_capped else "retained_paths")
                    if (selected_pattern is not None or after_path is not None) and not complete else None
                    if (selected_pattern is not None or after_path is not None) and not complete else None
                ),
            )
            head_after = self._git_head_revision(root, deadline=deadline) if cache_result and scope_pattern is None else None
            status_after = self._git_status_changes(root, deadline=deadline) if metadata_snapshot and scope_pattern is None else None
            with self._git_files_lock:
                snapshot_rels: tuple[str, ...] | None = None
                snapshot_complete = False
                if snapshot_paths is not None and not scan_capped:
                    snapshot_values, snapshot_complete = snapshot_paths.finish()
                    if snapshot_complete:
                        snapshot_rels = tuple(snapshot_values)
                snapshot_names = snapshot_paths._retained if snapshot_paths is not None else set()
                status_matches_snapshot = bool(
                    status_after is not None
                    and not any(".gitignore" in relative.lower().split("/") for _status, relative in status_after)
                    and snapshot_rels is not None
                    and all(
                        ("D" not in status or relative not in snapshot_names)
                        and (not (status == "??" or "A" in status) or relative in snapshot_names)
                        for status, relative in status_after
                    )
                )
                cacheable = (
                    cache_result and scope_pattern is None and head_before is not None
                    and head_before == head_after
                    and (
                        not metadata_snapshot
                        or status_matches_snapshot
                    )
                )
                if cacheable:
                    cached_values = snapshot_rels if snapshot_rels is not None else tuple(rels)
                    self._git_files_cache[key] = (time.monotonic(), cached_values, head_after)
                    if metadata_snapshot and status_after is not None:
                        self._git_files_metadata_status[key] = tuple(status_after)
                    if len(self._git_files_cache) > 64:
                        for cache_key in list(self._git_files_cache.keys())[:-32]:
                            self._git_files_cache.pop(cache_key, None)
                            self._git_files_metadata_status.pop(cache_key, None)
                if scope_pattern is not None and cached is not None:
                    current = self._git_files_cache.get(key)
                    # No newer root scan can occur inside this flight. Concurrent
                    # cache pruning keeps the same captured cache timestamp/head.
                    if current is not None and current[0] == cached[0] and current[2] == cached[2]:
                        self._git_files_cache.pop(key, None)
                self._git_files_slow_until.pop(key, None)
            return inventory
        except ValueError:
            # The timeout terminator can close stdout while the reader is blocked.
            if not timed_out.is_set():
                raise
            with self._git_files_lock:
                self._git_stats["file_list_timeouts"] += 1
                self._git_files_slow_until[key] = time.monotonic() + self.git_files_slow_cooldown
            return None
        except (OSError, subprocess.TimeoutExpired) as exc:
            with self._git_files_lock:
                if isinstance(exc, subprocess.TimeoutExpired):
                    self._git_stats["file_list_timeouts"] += 1
                self._git_files_slow_until[key] = time.monotonic() + self.git_files_slow_cooldown
            return None
        finally:
            if timer is not None:
                timer.cancel()
            if process is not None and process.poll() is None:
                try:
                    terminate_tree(process.pid, grace_seconds=0.1, process_handle=process)
                    process.wait(timeout=1)
                except (OSError, subprocess.TimeoutExpired, TypeError):
                    pass
            if process is not None and process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass
            flight.release()

    def iter_files(
        self, root: str, max_depth: int = 25, *, project_settings: Any | None = None,
        max_files: int | None = None,
    ) -> Iterable[Path]:
        for path, _stat in self._iter_files_with_stat(
            root, max_depth=max_depth, project_settings=project_settings, max_files=max_files,
        ):
            yield path

    def security_inventory(
        self, root: str, *, deadline: float | None = None, max_file_bytes: int | None = None,
        audit_extensions: frozenset[str] | None = None,
    ) -> tuple[list[Path], dict[str, Any]]:
        """Return a bounded audit inventory together with explicit coverage."""
        status: dict[str, Any] = {
            "complete": True, "reasons": [], "examples": {}, "examples_truncated": False,
            "excluded_link_paths": 0, "ignored_files": 0, "out_of_scope_files": 0,
            "ignored_directories": 0,
        }
        if audit_extensions is not None:
            status["audit_extensions"] = audit_extensions
        bound = max(0, self.max_files)
        entries = list(self._iter_files_with_stat(
            root, max_files=bound + 1, inventory_status=status, inventory_deadline=deadline,
            inventory_max_file_bytes=max_file_bytes,
        ))
        if len(entries) > bound:
            _record_security_inventory_issue(status, self._root(root), "file_limit", entries[bound][0])
            entries = entries[:bound]
        status["_identity"] = {
            str(path): (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            for path, info in entries
        }
        status["reasons"] = list(dict.fromkeys(status["reasons"]))
        return [path for path, _ in entries], status

    def _is_ignored_relative_path(self, relative: Path) -> bool:
        if is_root_archive_path(relative):
            return True
        if any(part.lower() in self.ignore_dirs for part in relative.parts[:-1]):
            return True
        if relative.suffix.lower() in self.ignore_extensions:
            return True
        return bool(
            self.extensions
            and relative.suffix.lower() not in self.extensions
            and relative.name.lower() not in self.special_filenames
        )

    @staticmethod
    def _inventory_path_has_link(base: Path, path: Path) -> bool:
        relative = path.relative_to(base)
        if any(part in {".", ".."} for part in relative.parts):
            raise ValueError("invalid inventory path")
        current = base
        for part in relative.parts:
            current = current / part
            info = current.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                return True
        return False

    @staticmethod
    def _resolve_inventory_path_safe(
        base: Path,
        path: Path,
        *,
        resolved_base: Path | None = None,
    ) -> tuple[Path, Path] | None:
        """Resolve an inventory path after rejecting links and reparse points."""
        resolved = RepositoryTools._resolve_inventory_path_safe_with_stat(
            base, path, resolved_base=resolved_base,
        )
        if resolved is None:
            return None
        return resolved[0], resolved[1]

    @staticmethod
    def _resolve_inventory_path_safe_with_stat(
        base: Path,
        path: Path,
        *,
        resolved_base: Path | None = None,
    ) -> tuple[Path, Path, os.stat_result] | None:
        """Return the safe resolved path and final lstat metadata."""
        try:
            relative = path.relative_to(base)
            if any(part in {".", ".."} for part in relative.parts):
                return None
            current = base
            info: os.stat_result | None = None
            for part in relative.parts:
                current = current / part
                info = current.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                    return None
            if info is None:
                return None
            if resolved_base is None:
                resolved_base = base.resolve(strict=True)
            elif not resolved_base.is_absolute() or (
                os.fspath(base) != os.fspath(resolved_base) and not base.samefile(resolved_base)
            ):
                return None
            resolved_path = resolved_base / relative
            resolved_path.relative_to(resolved_base)
            return resolved_base, resolved_path, info
        except (OSError, RuntimeError, ValueError):
            return None

    @staticmethod
    def _inventory_path_safe(base: Path, path: Path) -> bool:
        """Reject links and Windows reparse points before traversal or stat."""
        return RepositoryTools._resolve_inventory_path_safe(base, path) is not None

    def _iter_files_with_stat(
        self, root: str, max_depth: int = 25, *, project_settings: Any | None = None,
        max_files: int | None = None, inventory_status: dict[str, Any] | None = None,
        inventory_deadline: float | None = None, inventory_max_file_bytes: int | None = None,
        after_path: str | None = None,
    ) -> Iterable[tuple[Path, os.stat_result]]:
        def incomplete(reason: str, path: Path | None = None) -> None:
            _record_security_inventory_issue(inventory_status, base, reason, path)

        def expired() -> bool:
            if inventory_deadline is not None and time.monotonic() >= inventory_deadline:
                incomplete("time_limit")
                return True
            return False

        base = self._root(root)
        base_resolved = base.resolve(strict=False)

        def safe(path: Path) -> os.stat_result | None:
            checked = self._resolve_inventory_path_safe_with_stat(base, path, resolved_base=base_resolved)
            if checked is not None:
                return checked[2]
            if inventory_status is not None:
                try:
                    intentional_link = self._inventory_path_has_link(base, path)
                    if not intentional_link:
                        incomplete("unavailable_path", path)
                except (OSError, ValueError):
                    incomplete("inventory_error", path)
            return None

        limit = self.max_files if max_files is None else max(0, int(max_files))
        if expired():
            return
        if project_settings is not None:
            yielded = 0
            for path in self._iter_project_search_files(base, project_settings, max_depth):
                if yielded >= limit:
                    incomplete("file_limit", path)
                    break
                yielded += 1
                try:
                    stat = path.stat()
                except OSError:
                    continue
                yield path, stat
            return
        git_files = (
            self._git_files(
                base, max_files=limit, force=True, inventory_status=inventory_status,
                deadline=inventory_deadline, inventory_max_file_bytes=inventory_max_file_bytes,
                after_path=after_path,
            )
            if inventory_status is not None
            else self._git_files(base, max_files=limit) if max_files is not None else self._git_files(base)
        )
        if git_files is not None:
            if isinstance(git_files, GitFileInventory):
                if after_path is not None and git_files.limit_reason == "raw_scan":
                    incomplete("inventory_raw_scan_limit")
                    return
                if not git_files.complete and not (inventory_status is not None and "time_limit" in inventory_status["reasons"]):
                    incomplete("file_limit")
            else:
                incomplete("inventory_coverage_unknown")
            candidates: list[Path] = git_files
        else:
            if after_path is not None and self.prefer_git and (base / ".git").exists():
                incomplete("git_inventory_unavailable")
                return
            candidates = []
            retained = _BoundedSortedPaths(limit) if after_path is not None else None
            visited_realpaths: set[str] = set()
            try:
                visited_realpaths.add(os.path.realpath(base))
            except Exception:
                incomplete("inventory_error")
            def walk_error(error: OSError) -> None:
                error_path = Path(error.filename) if error.filename else None
                if error_path is not None:
                    try:
                        if self._inventory_path_has_link(base, error_path):
                            if inventory_status is not None:
                                inventory_status["excluded_link_paths"] = int(inventory_status.get("excluded_link_paths", 0)) + 1
                            return
                    except (OSError, ValueError):
                        pass
                incomplete("inventory_error", error_path)
            walk_options: dict[str, Any] = {"followlinks": False}
            if inventory_status is not None:
                walk_options["onerror"] = walk_error
            limit_reached = False
            for dirpath, dirnames, filenames in os.walk(base, **walk_options):
                if expired():
                    return
                try:
                    relative_dir = Path(dirpath).relative_to(base)
                except ValueError:
                    incomplete("unavailable_path")
                    relative_dir = Path()
                original_dirnames = list(dirnames)
                dirnames[:] = sorted((
                    d for d in dirnames
                    if d.lower() not in self.ignore_dirs
                    and not is_root_archive_path(relative_dir / d)
                ), key=lambda name: (name.casefold(), name))
                if inventory_status is not None:
                    inventory_status["ignored_directories"] = inventory_status.get("ignored_directories", 0) + len(original_dirnames) - len(dirnames)
                try:
                    rel_parts = Path(dirpath).relative_to(base).parts
                    if len(rel_parts) >= max_depth:
                        if dirnames or filenames:
                            incomplete("depth_limit")
                        dirnames.clear()
                        continue
                except ValueError:
                    incomplete("unavailable_path")

                kept_dirnames: list[str] = []
                for d in dirnames:
                    if expired():
                        return
                    subdir = os.path.join(dirpath, d)
                    try:
                        if not safe(Path(subdir)):
                            continue
                        rpath = os.path.realpath(subdir)
                        if rpath in visited_realpaths:
                            continue
                        visited_realpaths.add(rpath)
                        kept_dirnames.append(d)
                    except Exception:
                        incomplete("inventory_error", Path(subdir))
                        continue
                dirnames[:] = kept_dirnames

                for name in sorted(filenames, key=lambda value: (value.casefold(), value)):
                    if expired():
                        return
                    p = Path(dirpath) / name
                    if after_path is not None:
                        relative = p.relative_to(base)
                        if relative.as_posix() <= after_path:
                            continue
                        if is_root_archive_path(relative):
                            _record_ignored_file(inventory_status, p)
                            continue
                    info = safe(p)
                    if info is None:
                        continue
                    if p.suffix.lower() in self.ignore_extensions:
                        _record_ignored_file(inventory_status, p)
                        continue
                    extensions = inventory_status.get("audit_extensions", self.extensions) if inventory_status is not None else self.extensions
                    if not _inventory_extension_allowed(p, extensions, self.special_filenames, inventory_status is not None and "audit_extensions" in inventory_status):
                        if inventory_status is not None:
                            _record_out_of_scope(inventory_status, p)
                        continue
                    if max_files is not None:
                        file_byte_limit = self.max_file_bytes if inventory_max_file_bytes is None else inventory_max_file_bytes
                        if info.st_size > file_byte_limit:
                            incomplete("oversized_file", p)
                            continue
                    if retained is not None:
                        retained.add(p.relative_to(base).as_posix())
                        continue
                    if len(candidates) >= limit:
                        incomplete("file_limit", p)
                        limit_reached = True
                        break
                    candidates.append(p)
                if limit_reached:
                    break
            if retained is not None:
                paths, complete = retained.finish()
                candidates = [base / path for path in paths]
                if not complete:
                    incomplete("file_limit")
        count = 0
        for path in candidates:
            if expired():
                return
            try:
                relative = path.relative_to(base)
            except ValueError:
                incomplete("unavailable_path", path)
                continue
            # `git ls-files -co --exclude-standard` can return ignored paths from
            # other worktrees; configured exclusions apply to every inventory path.
            extensions = inventory_status.get("audit_extensions", self.extensions) if inventory_status is not None else self.extensions
            ignored = (is_root_archive_path(relative) or any(part.lower() in self.ignore_dirs for part in relative.parts[:-1])
                       or relative.suffix.lower() in self.ignore_extensions
                       or not _inventory_extension_allowed(relative, extensions, self.special_filenames, inventory_status is not None and "audit_extensions" in inventory_status))
            if ignored:
                if inventory_status is not None:
                    if (is_root_archive_path(relative) or any(part.lower() in self.ignore_dirs for part in relative.parts[:-1])
                            or relative.suffix.lower() in self.ignore_extensions):
                        _record_ignored_file(inventory_status, relative)
                    else:
                        _record_out_of_scope(inventory_status, relative)
                continue
            info = safe(path)
            if info is None:
                continue
            file_byte_limit = self.max_file_bytes if inventory_max_file_bytes is None else inventory_max_file_bytes
            if info.st_size > file_byte_limit:
                incomplete("oversized_file", path)
                continue
            if count >= limit:
                # Cached full-root snapshots project all remaining Git paths.
                # Confirm one more eligible file before advertising a cursor;
                # ignored, unsafe, missing and oversized paths are not pages.
                incomplete("file_limit", path)
                break
            count += 1
            yield path, info

    def _read_snapshot(
        self,
        path: Path,
        *,
        stat: os.stat_result | None = None,
        force: bool = False,
        max_bytes: int | None = None,
    ) -> tuple[str, list[str]]:
        """Cache decoded file content/hash by stat identity across different repo queries."""
        if max_bytes is not None:
            # Re-stat and enforce the bound before cache lookup. Cache misses and
            # identities that need content verification still use a bounded read.
            stat = path.stat()
            if stat.st_size > max_bytes:
                raise FileTooLargeError(f"{path} exceeds {max_bytes} bytes")
        stat_was_supplied = stat is not None
        if stat is None:
            stat = path.stat()
        key = str(path)
        identity, verify_content = self._cache_identity(path, stat)
        allow_cached_lookup = True
        if stat_was_supplied and os.name != "nt":
            with self._snapshot_lock:
                allow_cached_lookup = key in self._snapshots
            if allow_cached_lookup:
                # POSIX identity uses the supplied stat, which can predate this read.
                stat = path.stat()
                identity, verify_content = self._cache_identity(path, stat)
        cached = None
        with self._snapshot_lock:
            item = self._snapshots.get(key) if allow_cached_lookup else None
            if item is not None and item[:4] == identity:
                self._snapshots.move_to_end(key)
                if not verify_content and not force:
                    self.snapshot_hits += 1
                    return item[4], item[5]
                cached = item
        if max_bytes is None:
            raw = path.read_bytes()
        else:
            with path.open("rb") as source:
                # The existing stat supplies an allocation hint, not a new
                # freshness proof. Steady small files need only size+1 bytes;
                # if the first read fills, consume the remaining bounded
                # stream from the same descriptor to handle concurrent growth.
                read_limit = operator.index(max_bytes + 1)
                first_read = min(read_limit, stat.st_size + 1)
                raw = source.read(first_read)
                if len(raw) == first_read and first_read < read_limit:
                    raw += source.read(read_limit - first_read)
            if len(raw) > max_bytes:
                raise FileTooLargeError(f"{path} exceeds {max_bytes} bytes")
        digest = hashlib.sha256(raw).hexdigest()
        if cached is not None and cached[4] == digest:
            with self._snapshot_lock:
                self.snapshot_verified_rehashes += 1
                current = self._snapshots.get(key)
                if current is not None and current[4] == digest:
                    self._snapshots.move_to_end(key)
                self._hash_only_cache[key] = (*identity, digest, False)
                self._hash_only_cache.move_to_end(key)
                while len(self._hash_only_cache) > self._hash_only_max_entries:
                    self._hash_only_cache.popitem(last=False)
            return cached[4], cached[5]
        lines = raw.decode("utf-8", errors="replace").splitlines()
        # The cache retains Python strings and their list, not the raw bytes.
        # Short lines can occupy much more memory than the source file.
        size = max(len(raw), sys.getsizeof(lines) + sum(map(sys.getsizeof, lines)))
        with self._snapshot_lock:
            if cached is not None:
                self.snapshot_verified_rehashes += 1
            old = self._snapshots.pop(key, None)
            if old:
                self._snapshot_bytes -= old[6]
            self._snapshots[key] = (*identity, digest, lines, size)
            self._snapshot_bytes += size
            self._hash_only_cache[key] = (*identity, digest, False)
            self._hash_only_cache.move_to_end(key)
            if len(self._hash_only_cache) > self._hash_only_max_entries:
                self._hash_only_cache.popitem(last=False)
            self.snapshot_misses += 1
            while self._snapshots and (len(self._snapshots) > self.snapshot_max_entries or self._snapshot_bytes > self.snapshot_max_bytes):
                _k, evicted = self._snapshots.popitem(last=False)
                self._snapshot_bytes -= evicted[6]
        return digest, lines

