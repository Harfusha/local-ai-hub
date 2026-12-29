from __future__ import annotations

import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .process_utils import hidden_run_kwargs, run_hidden
from .repo_tools_path_helpers import _matches_find_files_pattern


RepositoryTools = None


_ROOT_INVENTORY_RECOVERY = (
    "Changing only the pattern cannot repair an incomplete whole-root inventory. "
    "Use an authorized narrower directory root if the task permits, or an indexed/native file lookup. "
    "Do not immediately retry the same root or infer absence from incomplete inventory."
)


from .repo_tools_contract import RepoToolsContract


class RepoToolsFilesMixin(RepoToolsContract):
    def git_revert_file(self, root: str, path: str) -> dict[str, Any]:
        """Revert uncommitted changes to a specific file in the working tree."""
        try:
            repo = self._root(root)
        except (ValueError, TypeError) as exc:
            return {"success": False, "error": f"invalid repository root: {exc}"}

        if not path or not isinstance(path, str) or "\0" in path or len(path) > 4096:
            return {"success": False, "error": "invalid file path"}

        target_path = (repo / path).resolve()
        try:
            target_path.relative_to(repo.resolve())
        except ValueError:
            return {"success": False, "error": "path outside repository root"}

        try:
            proc = run_hidden(
                ["git", "-C", str(repo), "checkout", "HEAD", "--", path],
                capture_output=True, text=True, timeout=5, check=False,
                encoding="utf-8", errors="replace", max_output_bytes=32_000, **hidden_run_kwargs(),
            )
            if proc.returncode != 0:
                proc2 = run_hidden(
                    ["git", "-C", str(repo), "checkout", "--", path],
                    capture_output=True, text=True, timeout=5, check=False,
                    encoding="utf-8", errors="replace", max_output_bytes=32_000, **hidden_run_kwargs(),
                )
                if proc2.returncode != 0:
                    error = (proc.stderr or proc2.stderr or "git checkout failed").strip()[-1000:]
                    return {"success": False, "error": error}

            self.invalidate_snapshot(target_path)
            return {"success": True, "path": path.replace("\\", "/"), "reverted": True}
        except Exception as exc:
            return {"success": False, "error": f"git revert failed: {exc}"}

    def find_files(
        self,
        root: str,
        pattern: str = "*",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Find relative file paths matching a glob pattern without reading file contents."""
        base = self._root(root)
        try:
            norm_limit = max(1, min(int(limit), 1000))
        except (ValueError, TypeError):
            norm_limit = 100
        try:
            norm_offset = max(0, int(offset))
        except (ValueError, TypeError):
            norm_offset = 0

        clean_pattern = pattern.strip() if isinstance(pattern, str) and pattern.strip() else "*"
        # Match normalized relative paths on every host; keep the original
        # cleaned pattern in the response for the caller's receipt identity.
        pattern_lower = clean_pattern.replace("\\", "/").lower()
        matched: list[str] = []
        missing_cached_paths: set[str] = set()
        match_metadata_unavailable = False

        inventory_deadline = time.monotonic() + self.git_files_timeout
        git_inventory = self._git_files(
            base,
            deadline=inventory_deadline,
            refresh_changes=True, selected_pattern=pattern_lower,
        )
        scope_pattern = getattr(git_inventory, "scope_pattern", None)
        wrong_scope = scope_pattern not in (None, pattern_lower)
        if git_inventory is not None and (not git_inventory.complete or wrong_scope):
            if not wrong_scope and getattr(git_inventory, "limit_reason", None) == "retained_paths":
                return {
                    "success": False,
                    "error_code": "repository_inventory_retention_limit",
                    "status_code": 422,
                    "inventory_scope": "pattern" if scope_pattern is not None else "root",
                    "error": "The complete Git path scan exceeded the retained-path limit for this lookup. "
                             "Use a more selective pattern to reduce candidate paths, or an authorized narrower root "
                             "or indexed/native lookup. Do not retry the same lookup immediately or infer absence.",
                    "terminal": True,
                    "retryable": False,
                }
            return {
                "success": False,
                "error_code": "repository_inventory_incomplete",
                "status_code": 422,
                "error": "Git file inventory for this root is incomplete. " + _ROOT_INVENTORY_RECOVERY,
                "terminal": True,
                "retryable": False,
            }
        if git_inventory is not None:
            # Filter the complete root or exact-pattern inventory before filesystem access.
            # Glob misses need no symlink, reparse-point, or file-size checks.
            candidates: Iterable[Path] = git_inventory
            validate_candidate = True
        else:
            with self._git_files_lock:
                git_cooldown = self._git_files_slow_until.get(str(base), 0.0)
            if git_cooldown > time.monotonic():
                return {
                    "success": False,
                    "status_code": 503,
                    "error_code": "repository_inventory_unavailable",
                    "error": "Git file inventory for this root is in cooldown after a timeout or I/O error. "
                             + _ROOT_INVENTORY_RECOVERY,
                    "terminal": True,
                    "retryable": False,
                }
            inventory_status: dict[str, Any] = {
                "complete": True, "reasons": [], "examples": {},
                "examples_truncated": False, "excluded_link_paths": 0,
            }
            candidates = (
                path for path, _stat in self._iter_files_with_stat(
                    str(base), max_files=self.max_files, inventory_status=inventory_status,
                    inventory_deadline=inventory_deadline,
                )
            )
            validate_candidate = False

        for p in candidates:
            try:
                relative = p.relative_to(base)
                rel = str(relative).replace("\\", "/")
            except ValueError:
                continue
            name = p.name
            if not _matches_find_files_pattern(rel, name, pattern_lower):
                continue
            if validate_candidate:
                try:
                    path_stat = p.lstat()
                except (FileNotFoundError, NotADirectoryError):
                    missing_cached_paths.add(rel)
                    continue
                except OSError:
                    # A matching nonignored path may exist, but its metadata
                    # was not observable. Do not turn that into known absence.
                    if not self._is_ignored_relative_path(relative):
                        match_metadata_unavailable = True
                    continue
                if self._is_ignored_relative_path(relative) or not self._inventory_path_safe(base, p):
                    continue
                if path_stat.st_size > self.max_file_bytes:
                    continue
            matched.append(rel)

        if missing_cached_paths:
            cache_key = str(base)
            with self._git_files_lock:
                cached = self._git_files_cache.get(cache_key)
                if cached is not None:
                    retained_paths: list[str] = []
                    for cached_path in cached[1]:
                        if cached_path not in missing_cached_paths:
                            retained_paths.append(cached_path)
                            continue
                        try:
                            (base / cached_path).lstat()
                            retained_paths.append(cached_path)
                        except (FileNotFoundError, NotADirectoryError):
                            continue
                        except OSError:
                            retained_paths.append(cached_path)
                    if len(retained_paths) != len(cached[1]):
                        self._git_files_cache[cache_key] = (cached[0], tuple(retained_paths), cached[2])

        if match_metadata_unavailable:
            return {
                "success": False,
                "error_code": "repository_match_metadata_unavailable",
                "status_code": 503,
                "error": "Metadata for one or more matching repository paths is unavailable; results are incomplete. "
                         "Do not infer absence or retry the same lookup immediately. Resolve access to the matching paths "
                         "or use an authorized lookup that can verify them.",
                "terminal": True,
                "retryable": False,
            }
        if git_inventory is None and inventory_status["reasons"]:
            return {
                "success": False,
                "error_code": "repository_inventory_incomplete",
                "status_code": 422,
                "error": "File inventory for this root was incomplete: " + ", ".join(inventory_status["reasons"])
                         + ". " + _ROOT_INVENTORY_RECOVERY,
                "terminal": True,
                "retryable": False,
            }

        total = len(matched)
        sliced = matched[norm_offset : norm_offset + norm_limit]
        has_more = total > (norm_offset + norm_limit)

        return {
            "success": True,
            "root": str(base),
            "pattern": clean_pattern,
            "files": sliced,
            "count": len(sliced),
            "total_matches": total,
            "limit": norm_limit,
            "offset": norm_offset,
            "has_more": has_more,
        }

    def file_info(
        self,
        root: str,
        path: str,
    ) -> dict[str, Any]:
        """Inspect file metadata (existence, size, lines, type, modification time) without full reading."""
        base = self._root(root)
        if not path or not isinstance(path, str):
            return {"success": False, "error": "path is required", "terminal": True, "retryable": False}
        clean_path = path.strip().replace("\\", "/")
        target = (base / clean_path).resolve()
        try:
            target.relative_to(base.resolve())
        except ValueError:
            return {"success": False, "error": "path escapes repository root", "terminal": True, "retryable": False}

        if not target.exists():
            return {
                "success": True,
                "exists": False,
                "path": clean_path,
                "is_file": False,
                "is_dir": False,
                "size_bytes": 0,
                "line_count": 0,
            }

        is_file = target.is_file()
        is_dir = target.is_dir()
        size_bytes = target.stat().st_size if is_file else 0
        line_count = 0
        if is_file and size_bytes <= 10_000_000:
            try:
                with open(target, "rb") as f:
                    line_count = sum(1 for _ in f)
            except Exception:
                line_count = 0

        return {
            "success": True,
            "exists": True,
            "path": clean_path,
            "is_file": is_file,
            "is_dir": is_dir,
            "size_bytes": size_bytes,
            "line_count": line_count,
            "mtime": target.stat().st_mtime,
        }

