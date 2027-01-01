from __future__ import annotations

import sqlite3
import stat
import json
from pathlib import Path
from typing import Any, Literal

from .preprocess_storage import PreprocessStorageMixin
from .business_search_revision import delete_superseded_business_pages
from .preprocess_code_index import code_index_progress_stats


_CODE_INDEX_EVICTED_ERROR = "code_index_evicted"
_MAX_DIRTY_PATHS_PER_ROOT = 4096

def ignored_watch_event(owner: Any, root: str, paths: list[str], *, directory: bool) -> bool:
    """During admission holds only discard known ignored paths, without filesystem I/O."""
    ignored = getattr(getattr(owner, "repo_tools", None), "ignore_dirs", ())
    base = Path(root)
    seen = False
    for raw in paths:
        if not raw:
            continue
        try:
            parts = Path(raw).relative_to(base).parts
        except (TypeError, ValueError):
            return False
        parents = parts if directory else parts[:-1]
        if ".." in parts or not any(part.lower() in ignored for part in parents):
            return False
        seen = True
    return seen


class PreprocessRegistryMixin(PreprocessStorageMixin):
    _bound_workspace_focus: dict[str, tuple[float, float]]
    _bound_workspace_focus_cooldown: dict[str, float]

    @staticmethod
    def _checkpoint_stats_readable(raw: Any) -> bool:
        try:
            return isinstance(json.loads(raw or "{}"), dict)
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _project_control_error(con: sqlite3.Connection, root: str) -> dict[str, Any] | None:
        row = con.execute("SELECT last_error FROM projects WHERE root=?", (root,)).fetchone()
        code = ("project_not_registered" if row is None else
                "project_cleanup_pending" if row[0] == "project_cleanup_pending" else None)
        if code:
            return {"success": False, "error_code": code, "operation_not_started": True,
                    "terminal": True, "retryable": False,
                    **({"recovery_action": "inspect_cleanup_pending"} if code == "project_cleanup_pending" else {})}
        return None

    def _set_project(self, root: str, *, actor_priority: int | None = None, **values: Any) -> bool:
        if values.get("status") == "complete" and values.get("phase") == "complete":
            from . import preprocess as services_module
            current = self._project_row(root)
            stats = code_index_progress_stats(
                {"stats_json": values["stats_json"]} if "stats_json" in values else (current or {})
            )
            if current is not None and code_index_progress_stats(current).get("inventory_size_gap"):
                retry_at = services_module.time.time() + 300.0
                values.pop("last_complete_at", None)
                values.pop("stats_json", None)
                # Only park the snapshot we finished. A newer durable request
                # must remain runnable even if it races this checkpoint write.
                values.update(phase="inventory", status="waiting", last_error="inventory_incomplete:oversized_file",
                              retry_after=retry_at, next_check_at=retry_at,
                              _expected_inventory_generation=int(current["inventory_completed_generation"] or 0))
            elif stats.get("code_index_deferred"):
                # Independent phases finished, but the graph still needs a retry.
                stats["code_index_retry"] = True
                timeout = stats.get("code_index_timeout_deferred") is True
                retry_at = services_module.time.time() + (60.0 if timeout else 300.0)
                values.pop("last_complete_at", None)
                reason = "code_index_batch_failed:TimeoutError" if timeout else "code_index_budget_limited"
                values.update(phase="code_index", status="waiting", last_error=reason,
                              retry_after=retry_at, next_check_at=retry_at,
                              stats_json=json.dumps(stats, separators=(",", ":")))
        applied = super()._set_project(root, actor_priority=actor_priority, **values)
        if applied and values.get("status") == "complete" and values.get("phase") == "complete":
            self._wake_discovered_worktrees(root)
        return applied

    @staticmethod
    def _root(root: str) -> str:
        from . import preprocess as services_module
        return services_module.canonical_root(root)

    @staticmethod
    def _project_root_state(root: str) -> Literal[
        "directory", "not_directory", "missing", "volume_unavailable", "inaccessible"
    ]:
        path = Path(root)
        try:
            mode = path.stat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            missing = True
        except (OSError, ValueError):
            missing = False
        else:
            return "directory" if stat.S_ISDIR(mode) else "not_directory"

        if not path.anchor:
            return "volume_unavailable"
        try:
            Path(path.anchor).stat()
        except OSError:
            return "volume_unavailable"
        return "missing" if missing else "inaccessible"

    def _preprocessing_root_was_removed(self, root: str) -> bool:
        from . import preprocess as services_module

        state = self._project_root_state(root)
        if state == "volume_unavailable":
            raise services_module._RetryablePreprocessingError(
                "preprocessing root volume is unavailable", 300,
                error_code="preprocess_root_volume_unavailable",
            )
        if state == "inaccessible":
            raise services_module._RetryablePreprocessingError(
                "preprocessing project root is inaccessible", 300,
                error_code="preprocess_root_inaccessible",
            )
        return state in {"missing", "not_directory"}

    def _defer_missing_project_root(self, root: str) -> bool:
        """A missing checkout is not proof that its derived data should be deleted."""
        if not self._preprocessing_root_was_removed(root):
            return False
        from . import preprocess as services_module

        retry_at = services_module.time.time() + 300
        self._set_project(root, status="waiting", retry_after=retry_at, next_check_at=retry_at,
                          last_error="project_root_missing")
        return True

    def _mark_project_waiting_for_unavailable_root(
        self, root: str, now: float, *, reason: str = "project root volume unavailable"
    ) -> None:
        """Update the stored root key without resolving it on this host."""
        self._write_retry(
            lambda con: con.execute(
                "UPDATE projects SET status=?,last_error=?,"
                "retry_after=?,next_check_at=?,updated_at=? WHERE root=? AND paused=0",
                ("waiting", reason, now + 300, now + 300, now, root),
            ),
            actor_priority=0,
        )
        self._invalidate_status_cache()

    @staticmethod
    def _project_waits_for_root(row: Any) -> bool:
        return row["status"] == "waiting" and row["last_error"] in {
            "project_root_missing", "project root volume unavailable", "project root is not a directory",
            "project root inaccessible",
        }

    def _is_internal_root(self, resolved: str) -> bool:
        from . import preprocess as services_module
        if not bool(self.cfg.get("ignore_internal_install", True)):
            return False
        path = services_module.Path(resolved).resolve()
        # State directory contains runtime databases and cache - always internal
        try:
            state_p = self.state_dir.resolve()
            if path == state_p or path.is_relative_to(state_p):
                return True
        except (ValueError, AttributeError):
            try:
                path.relative_to(self.state_dir); return True
            except ValueError:
                pass
        try:
            install_p = self.install_root.resolve()
            # Build and verification fixtures are not source projects.
            build_p = install_p / "artifacts" / "build"
            if path == build_p or path.is_relative_to(build_p):
                return True
            # If the user is actively working on the local-ai-hub repo itself (it has .git or pyproject.toml)
            if (path == install_p or path.is_relative_to(install_p)) and ((install_p / ".git").exists() or (install_p / "pyproject.toml").exists()):
                return False
            if path == install_p or path.is_relative_to(install_p):
                return True
        except (ValueError, AttributeError):
            pass
        return False

    def _is_generated_install_subroot(self, resolved: str) -> bool:
        """Do not auto-register this installation's generated output as a project."""
        try:
            relative = Path(resolved).resolve().relative_to(self.install_root.resolve())
        except (OSError, RuntimeError, ValueError):
            return False
        parts = tuple(part.casefold() for part in relative.parts)
        outputs = (("artifacts", "build"), ("desktop", "target"), ("bin", "desktop"),
                   (".venv",), ("state",))
        return any(parts[:len(prefix)] == prefix for prefix in outputs)

    def _is_ephemeral_root(self, resolved: str) -> bool:
        """Reject obvious OS/temp/runtime directories from project registration."""
        from . import preprocess as services_module
        path = services_module.Path(resolved)
        low = str(path).replace("\\", "/").lower().rstrip("/")
        bad_suffixes = ("/windows/system32", "/windows/syswow64", "/windows", "/program files", "/program files (x86)")
        if any(low.endswith(x) for x in bad_suffixes):
            return True
        if self.reject_temp_projects:
            try:
                temp = services_module.Path(services_module.tempfile.gettempdir()).resolve()
            except (OSError, RuntimeError) as exc:
                services_module.logger.warning("temporary project boundary unavailable (%s)", type(exc).__name__)
                return True
            if path == temp or path.is_relative_to(temp):
                return True
        return False

    @staticmethod
    def _has_project_marker(path: Path) -> bool:
        markers = (
            ".git", "pyproject.toml", "package.json", "composer.json", "Cargo.toml", "go.mod",
            "pom.xml", "build.gradle", "build.gradle.kts", "CMakeLists.txt", "Makefile",
            "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
        )
        if any((path / name).exists() for name in markers):
            return True
        try:
            if any(path.glob("*.sln")) or any(path.glob("*.csproj")):
                return True
        except OSError:
            pass
        # Generic source repositories without a manifest are accepted when they
        # contain a small but real source tree; random cwd folders are not.
        source_exts = {".py", ".php", ".js", ".ts", ".tsx", ".jsx", ".cs", ".java", ".go", ".rs", ".cpp", ".c", ".h"}
        seen = 0
        try:
            for child in path.iterdir():
                if child.is_file() and child.suffix.lower() in source_exts:
                    seen += 1
                elif child.is_dir() and not child.name.startswith(".") and child.name.lower() not in {"node_modules", "vendor", "venv", ".venv", "build", "dist"}:
                    try:
                        for f in child.iterdir():
                            if f.is_file() and f.suffix.lower() in source_exts:
                                seen += 1
                                if seen >= 3:
                                    return True
                    except OSError:
                        pass
                if seen >= 3:
                    return True
        except OSError:
            return False
        return False

    def note_bound_workspace_focus(self, root: str, bound_at: float) -> bool:
        """Only for a successful already-bound foreground request. No IO, blocking, or wake."""
        from . import preprocess as services_module
        if not self.enabled or self._paused.is_set() or self._stop.is_set():
            return False
        if (type(root) is not str or len(root) > 4096 or "\0" in root
                or not services_module.os.path.isabs(root) or len(root.encode("utf-8")) > 4096
                or type(bound_at) not in (int, float)):
            return False
        now = services_module.time.time()
        if not 0 < bound_at <= now or now - bound_at > 300:
            return False
        mono = services_module.time.monotonic()
        if not self._touch_lock.acquire(blocking=False):
            return False
        try:
            last = self._last_touch.get(root)
            if last is not None and (last < 0 or now - last < self._touch_debounce_seconds):
                return False
            pending = getattr(self, "_bound_workspace_focus", None)
            if pending is None:
                pending = self._bound_workspace_focus = {}
            delivered = getattr(self, "_bound_workspace_focus_cooldown", None)
            if delivered is None:
                delivered = self._bound_workspace_focus_cooldown = {}
            if mono - delivered.get(root, float("-inf")) < 15:
                return False
            pending.pop(root, None)
            pending[root] = (bound_at, mono)
            delivered.pop(root, None)
            delivered[root] = mono
            while len(pending) > 16:
                pending.pop(next(iter(pending)))
            while len(delivered) > 128:
                delivered.pop(next(iter(delivered)))
            return True
        finally:
            self._touch_lock.release()

    def _take_bound_workspace_focus(self) -> tuple[str, float] | None:
        """Use only on an admitted ordinary CPU scheduler pulse; drop stale/busy hints."""
        from . import preprocess as services_module
        if not getattr(self, "_bound_workspace_focus", None) or not self._touch_lock.acquire(blocking=False):
            return None
        try:
            pending = self._bound_workspace_focus
            mono = services_module.time.monotonic()
            while pending:
                root = next(iter(pending))
                bound_at, queued = pending.pop(root)
                last = self._last_touch.get(root)
                if last is not None and (last < 0 or services_module.time.time() - last < self._touch_debounce_seconds):
                    continue
                if 0 <= mono - queued < 15:
                    return root, bound_at
            return None
        finally:
            self._touch_lock.release()

    def touch_if_registered(self, root: str) -> bool:
        """Refresh project LRU priority without turning reads into SQLite write storms.

        Foreground agents often issue bursts of repository operations. Persisting an
        LRU timestamp for every operation contends with preprocessing WAL writes and
        changes ``updated_at`` even though project content did not change. Touches are
        therefore debounced in memory and only ``last_requested_at`` is persisted.
        """
        from . import preprocess as services_module
        resolved = self._root(root)
        now = services_module.time.time()
        with self._touch_lock:
            last = self._last_touch.get(resolved, 0.0)
            if last < 0:
                return False  # Another touch has not yet been confirmed.
            if now - last < self._touch_debounce_seconds:
                return True
            self._last_touch[resolved] = -now
            if len(self._last_touch) > 1024:
                self._last_touch.pop(next(iter(self._last_touch)), None)
        confirmed = False
        try:
            cur = self._write_retry(
                lambda con: con.execute(
                    "UPDATE projects SET last_requested_at=? WHERE root=?",
                    (now, resolved),
                ),
                actor_timeout=services_module._PROJECT_TOUCH_WRITE_TIMEOUT_SECONDS,
                best_effort=True,
            )
            confirmed = bool(getattr(cur, "rowcount", 0))
            return confirmed
        except (services_module.sqlite3.Error, TimeoutError) as exc:
            services_module.logger.debug("preprocessor project touch failed error_type=%s", type(exc).__name__)
            return False
        finally:
            with self._touch_lock:
                if self._last_touch.get(resolved) == -now:
                    if confirmed:
                        self._last_touch[resolved] = now
                    else:
                        self._last_touch.pop(resolved, None)

    def note_code_index_evictions(self, paths: list[tuple[str, str]]) -> int:
        """Mark completed roots whose derived symbols were removed by the shared LRU."""
        from . import preprocess as services_module
        roots: set[str] = set()
        for item in paths[:512]:
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                continue
            try:
                root = self._root(str(item[0]))
            except (OSError, RuntimeError, ValueError):
                continue
            if services_module.Path(root).is_absolute():
                roots.add(root)
        if not roots:
            return 0
        now = services_module.time.time()

        def mark(con: sqlite3.Connection) -> int:
            changed = 0
            for root in sorted(roots):
                cursor = con.execute(
                    "UPDATE projects SET last_error=?,updated_at=? "
                    "WHERE root=? AND status='complete' AND phase='complete' AND paused=0",
                    (_CODE_INDEX_EVICTED_ERROR, now, root),
                )
                changed += max(0, int(cursor.rowcount or 0))
            return changed

        try:
            changed = int(self._write_retry(mark, actor_priority=1) or 0)
        except (services_module.sqlite3.Error, TimeoutError) as exc:
            services_module.logger.debug(
                "code-index eviction coverage update skipped error_type=%s", type(exc).__name__,
            )
            return 0
        if changed:
            self._invalidate_status_cache()
        return changed

    def request_code_index_rebuild(self, root: str) -> dict[str, bool]:
        """Lazily requeue only a registered root whose rows were actually LRU-evicted."""
        from . import preprocess as services_module
        try:
            resolved = self._root(root)
            with self._db_lock, services_module.closing(self._connect()) as con:
                row = con.execute(
                    "SELECT status,phase,last_error,paused,stats_json FROM projects WHERE root=?", (resolved,),
                ).fetchone()
        except (services_module.sqlite3.Error, OSError, RuntimeError, ValueError):
            return {"evicted": False, "queued": False, "available": False}
        if row is not None and str(row[2] or "") != _CODE_INDEX_EVICTED_ERROR:
            stats = code_index_progress_stats({"stats_json": row[4]})
            if stats.get("code_index_deferred"):
                return {"evicted": False, "queued": False, "available": True, "deferred": True,
                        "timed_out": stats.get("code_index_timeout_deferred") is True}
            if str(row[1]) == "code_index":
                return {"evicted": False, "queued": row[0] in {"queued", "running"},
                        "available": True, "indexing": True}
        if row is None or str(row[2] or "") != _CODE_INDEX_EVICTED_ERROR:
            return {"evicted": False, "queued": False, "available": True}
        if bool(row[3]):
            # Pausing prevents automatic work, but does not restore index coverage.
            return {"evicted": True, "queued": False, "available": True}
        status, phase = str(row[0]), str(row[1])
        if status in {"queued", "running"} and phase == "code_index":
            return {"evicted": True, "queued": True, "available": True}
        if status != "complete" or phase != "complete":
            return {"evicted": True, "queued": False, "available": True}
        now = services_module.time.time()

        def queue(con: sqlite3.Connection) -> tuple[bool, bool]:
            cursor = con.execute(
                "UPDATE projects SET status='queued',phase='code_index',next_check_at=0,"
                "retry_after=0,updated_at=? WHERE root=? AND status='complete' AND phase='complete' "
                "AND last_error=? AND paused=0",
                (now, resolved, _CODE_INDEX_EVICTED_ERROR),
            )
            if cursor.rowcount:
                self._rebalance_processing_slots(con, preferred_root=resolved)
                return True, True
            # Another demand may have queued the same root after our first read.
            current = con.execute(
                "SELECT status,phase,last_error,paused FROM projects WHERE root=?", (resolved,),
            ).fetchone()
            already_queued = bool(
                current and not current[3] and current[0] in {"queued", "running"}
                and current[1] == "code_index" and current[2] == _CODE_INDEX_EVICTED_ERROR
            )
            return False, already_queued

        try:
            changed, queued = self._write_retry(queue, actor_priority=0)
        except (services_module.sqlite3.Error, TimeoutError) as exc:
            services_module.logger.debug(
                "code-index eviction rebuild request skipped error_type=%s", type(exc).__name__,
            )
            changed, queued = False, False
        if changed:
            wake = getattr(self, "_cpu_wakeup", None)
            if wake is not None:
                wake.set()
            self._invalidate_status_cache()
        return {"evicted": True, "queued": queued, "available": True}

    def _get_cached_project_extensions(self, root: Path) -> set[str]:
        # Watcher roots are canonicalized at registration/event dispatch; avoid
        # another filesystem-resolving realpath call for every file event.
        from . import preprocess as services_module
        root_key = str(root)
        with getattr(self, "_watch_cache_lock", services_module.threading.Lock()):
            if not hasattr(self, "_watch_extensions_cache"):
                self._watch_extensions_cache = {}
            cached = self._watch_extensions_cache.get(root_key)
        if cached is not None and cached[0].config_is_current():
            return cached[1]

        project_extensions: set[str] = set()
        _api, project_context = self._project_config_context(root_key)
        if project_context is not None:
            settings = project_context.settings
            project_extensions.update(
                str(value).lower() for value in getattr(settings, "text_extensions", ())
            )
            for override in getattr(settings, "language_overrides", {}).values():
                project_extensions.update(
                    str(value).lower() for value in override.get("text_extensions", ())
                )
            project_extensions.difference_update(
                str(value).lower() for value in getattr(settings, "binary_extensions", ())
            )

            with getattr(self, "_watch_cache_lock", services_module.threading.Lock()):
                self._watch_extensions_cache[root_key] = (project_context, project_extensions)
        return project_extensions

    def _is_managed_state_path(self, path: Path) -> bool:
        """Exclude Hub-owned runtime state even when it lives inside a watched root."""
        state_dir = getattr(self, "state_dir", None)
        if state_dir is None:
            return False
        return path.resolve(strict=False).is_relative_to(Path(state_dir).resolve(strict=False))

    def _watch_relevant(self, root: Path, changed: Path) -> str | None:
        from . import preprocess as services_module
        if self._is_managed_state_path(changed) or not root.is_dir():
            return None
        try:
            rel_path = changed.relative_to(root)
        except ValueError:
            return None
        if any(part.lower() in self.repo_tools.ignore_dirs for part in rel_path.parts[:-1]):
            return None
        name = rel_path.name.lower()
        if name in {".local-ai.toml", ".local-ai.worktree.toml"}:
            root_key = str(root.resolve(strict=False))
            with getattr(self, "_watch_cache_lock", services_module.threading.Lock()):
                if hasattr(self, "_watch_extensions_cache"):
                    self._watch_extensions_cache.pop(root_key, None)
            return str(rel_path).replace("\\", "/")
        suffix = rel_path.suffix.lower()
        if name in self.repo_tools.special_filenames or (
            self.repo_tools.extensions and suffix in self.repo_tools.extensions
        ):
            return str(rel_path).replace("\\", "/")
        project_extensions = self._get_cached_project_extensions(root)
        if (
            self.repo_tools.extensions
            and suffix not in self.repo_tools.extensions
            and suffix not in project_extensions
            and name not in self.repo_tools.special_filenames
        ):
            return None
        return str(rel_path).replace("\\", "/")

    def _dirty_paths_pending(self, root: str) -> bool:
        from . import preprocess as services_module
        lock = getattr(self, "_dirty_lock", None)
        with lock if lock is not None else services_module.nullcontext():
            return bool(getattr(self, "_dirty_paths", {}).get(root))

    def _consume_dirty_paths(self, root: str, limit: int = 1024) -> set[str]:
        limit = max(1, int(limit))
        with self._dirty_lock:
            pending = self._dirty_paths.get(root)
            if not pending:
                return set()
            if len(pending) <= limit:
                return self._dirty_paths.pop(root, set())
            batch = set(sorted(pending)[:limit])
            pending.difference_update(batch)
            return batch

    def _project_config_context(self, root: str) -> tuple[Any | None, Any | None]:
        """Resolve optional project policy lazily for the owning repository."""
        try:
            from importlib import import_module

            api = import_module("local_ai_hub.project_config")
        except ModuleNotFoundError as exc:
            if exc.name == "local_ai_hub.project_config":
                return None, None
            raise
        state_dir = self.config.get("server", {}).get("state_dir", "state")
        return api, api.resolve_project_context(root, state_dir)

    def _project_profile(self, root: str, profile: Any) -> Any:
        _api, context = self._project_config_context(root)
        if context is None or not isinstance(profile, dict):
            return profile
        profile = dict(profile)
        settings = context.settings
        for name in ("project_type", "solution_path"):
            value = getattr(settings, name, None)
            if value:
                profile[name] = value
        return profile

    def _add_project_text_extensions(self, root: str, files: dict[str, dict[str, Any]], api: Any | None, context: Any | None) -> None:
        from . import preprocess as services_module
        if api is None or context is None:
            return
        settings = context.settings
        extensions = {str(value).lower() for value in getattr(settings, "text_extensions", ())}
        for override in getattr(settings, "language_overrides", {}).values():
            extensions.update(str(value).lower() for value in override.get("text_extensions", ()))
        extensions.difference_update(str(value).lower() for value in getattr(settings, "binary_extensions", ()))
        extensions.difference_update(str(value).lower() for value in getattr(self.repo_tools, "extensions", ()))
        if not extensions:
            return
        base = services_module.Path(root)
        path_policy = services_module._resolve_preprocess_path_policy(api, root, settings)
        ignored = {str(value).lower() for value in getattr(self.repo_tools, "ignore_dirs", ())}
        may_descend = getattr(api, "may_descend", None)
        for current, directories, filenames in services_module.os.walk(base, followlinks=False):
            current_path = services_module.Path(current)
            retained = []
            for name in directories:
                child = current_path / name
                if name.lower() in ignored or (callable(may_descend) and not may_descend(
                    base, child, settings, phase="preprocess", hard_denied=False,
                )):
                    continue
                retained.append(name)
            directories[:] = retained
            for name in filenames:
                candidate = current_path / name
                if candidate.suffix.lower() not in extensions:
                    continue
                try:
                    stat = candidate.stat()
                    relative = candidate.relative_to(base).as_posix()
                except (OSError, ValueError):
                    continue
                if int(stat.st_size) > int(getattr(self.repo_tools, "max_file_bytes", stat.st_size)) or not self._project_path_allowed(
                    root, relative, settings, phase="preprocess", size_bytes=int(stat.st_size),
                    path_policy=path_policy,
                ):
                    continue
                files.setdefault(relative, {
                    "path": relative, "size": int(stat.st_size),
                    "mtime_ns": int(stat.st_mtime_ns), "extension": candidate.suffix.lower(),
                })

    def fast_update_file(
        self,
        root: str,
        rel_path: str,
        content: str | None = None,
        *,
        defer_derived: bool = False,
    ) -> dict[str, Any]:
        """Sub-50ms instant fast-path for editor save events.

        Updates RAM ingest cache, file_refs hash/mtime, and deterministic AST facts
        immediately for a single file without resetting project phase to inventory
        nor running the full 13-phase cycle.
        """
        from . import preprocess as services_module
        import hashlib
        t0 = services_module.time.monotonic()
        resolved = self._root(root)
        if not isinstance(rel_path, str) or not rel_path or "\x00" in rel_path:
            return {"success": False, "error": "path must be a relative file inside root"}
        normalized_rel = rel_path.replace("\\", "/")
        raw_parts = normalized_rel.split("/")
        if (
            normalized_rel.startswith("/")
            or services_module.PureWindowsPath(normalized_rel).drive
            or any(part == ".." for part in raw_parts)
        ):
            return {"success": False, "error": "path must be a relative file inside root"}
        clean_rel = "/".join(part for part in raw_parts if part not in ("", "."))
        if not clean_rel:
            return {"success": False, "error": "path must identify a file inside root"}

        root_path = services_module.Path(resolved)
        full_path = root_path.joinpath(*clean_rel.split("/"))
        cursor = root_path
        for part in clean_rel.split("/"):
            cursor = cursor / part
            is_junction = getattr(services_module.os.path, "isjunction", lambda _path: False)(cursor)
            if cursor.is_symlink() or is_junction:
                return {"success": False, "error": "symlink or junction traversal is not allowed"}
        try:
            if not full_path.resolve(strict=False).is_relative_to(root_path):
                return {"success": False, "error": "path must stay inside root"}
        except (OSError, RuntimeError, ValueError):
            return {"success": False, "error": "path must stay inside root"}

        if content is not None:
            text = content
            raw_content = text.encode("utf-8", errors="replace")
            stat_size = len(raw_content)
            stat_mtime = int(services_module.time.time() * 1e9)
        else:
            try:
                st = full_path.stat()
                stat_size = int(st.st_size)
                stat_mtime = int(st.st_mtime_ns)
                raw_content = full_path.read_bytes()
                text = raw_content.decode("utf-8", errors="replace")
            except Exception as read_exc:
                return {"success": False, "error": str(read_exc)}

        # Match the raw-byte digest used by the full inventory and code index.
        # Path.read_text() normalizes CRLF, which made a fast update claim a
        # different content identity from the same file after a full scan.
        new_hash = hashlib.sha256(raw_content).hexdigest()

        if hasattr(self, "ingest_cache") and self.ingest_cache is not None:
            # Fast-path downstream indexing owns its own source analysis.
            # The ingest AST is only needed if code-index demand later asks
            # for it; text-only consumers need no additional parse.
            self.ingest_cache.put(clean_rel, text, new_hash, root=resolved, parse_ast=False)

        now = services_module.time.time()
        def _update_db(con: sqlite3.Connection) -> None:
            identity = con.execute(
                """SELECT (SELECT generation FROM projects WHERE root=?),
                          (SELECT content_hash FROM file_refs WHERE root=? AND path=?)""",
                (resolved, resolved, clean_rel),
            ).fetchone()
            gen = int(identity[0]) if identity[0] is not None else 1
            previous_hash = identity[1]
            con.execute(
                """INSERT INTO file_refs (root, path, size, mtime_ns, content_hash, needs_hash, generation, updated_at)
                   VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                   ON CONFLICT(root, path) DO UPDATE SET
                     size=excluded.size,
                     mtime_ns=excluded.mtime_ns,
                     rag_hash=CASE WHEN ? AND file_refs.content_hash<>excluded.content_hash THEN NULL ELSE file_refs.rag_hash END,
                     card_key=CASE WHEN ? AND file_refs.content_hash<>excluded.content_hash THEN NULL ELSE file_refs.card_key END,
                     needs_hash=CASE WHEN ? AND (file_refs.needs_hash=1 OR file_refs.content_hash<>excluded.content_hash)
                                     THEN 1 ELSE 0 END,
                     content_hash=excluded.content_hash,
                     generation=excluded.generation,
                     updated_at=excluded.updated_at""",
                (resolved, clean_rel, stat_size, stat_mtime, new_hash, gen, now,
                 defer_derived, defer_derived, defer_derived),
            )
            if content is None and previous_hash and previous_hash != new_hash:
                delete_superseded_business_pages(con, resolved, {clean_rel: new_hash})
            if defer_derived:
                # New rows also need the downstream phases.
                con.execute("UPDATE file_refs SET needs_hash=1 WHERE root=? AND path=? AND rag_hash IS NULL",
                            (resolved, clean_rel))
            con.execute(
                """INSERT OR REPLACE INTO source_index(root, path, content_hash, text, updated_at, text_origin)
                   VALUES(?, ?, ?, ?, ?, 'source')""",
                (resolved, clean_rel, new_hash, text, now),
            )
            self._delete_fts_rows(con, "root=? AND path=?", (resolved, clean_rel))
            self._insert_fts_rows(con, [(resolved, clean_rel, clean_rel + "\n" + text)])

        self._write_retry(_update_db)

        det_updated = False
        if self.deterministic is not None and hasattr(self.deterministic, "update_file"):
            try:
                det_res = self.deterministic.update_file(resolved, clean_rel, new_hash)
                det_updated = bool(det_res.get("success", False))
            except Exception as det_exc:
                services_module.logger.debug("Fast-path deterministic update failed: %s", det_exc)

        code_idx_updated = False
        if self.code_index is not None and hasattr(self.code_index, "update_file"):
            try:
                ci_res = self.code_index.update_file(resolved, clean_rel)
                code_idx_updated = bool(ci_res.get("success", False))
            except Exception:
                pass

        elapsed_ms = round((services_module.time.monotonic() - t0) * 1000, 2)
        return {
            "success": True,
            "root": resolved,
            "path": clean_rel,
            "content_hash": new_hash,
            "deterministic_updated": det_updated,
            "code_index_updated": code_idx_updated,
            "elapsed_ms": elapsed_ms,
        }

    def _defer_watch_reconciliation(self, root: str, *, content_recheck: bool = True) -> None:
        """Invalidate coverage when a watch event or reconciliation is missed."""
        with self._dirty_lock:
            missed = self._missed_watch_events
            missed[root] = missed.get(root, 0) + 1
            if content_recheck:
                self._missed_watch_content.add(root)

    def notify_directory_changed(self, root: str, paths: list[str], *, content_recheck: bool = True) -> bool:
        """Invalidate the whole inventory for relevant directory moves or removals."""
        from . import preprocess as services_module
        if not self._background_work_allowed():
            if not ignored_watch_event(self, root, paths, directory=True):
                self._defer_watch_reconciliation(root)
            return False
        base = services_module.Path(root).resolve(strict=False)
        relevant = False
        for raw in paths:
            if not raw:
                continue
            try:
                changed = services_module.Path(raw).resolve(strict=False)
                if self._is_managed_state_path(changed):
                    continue
                relative = changed.relative_to(base)
            except (OSError, RuntimeError, ValueError):
                continue
            if relative.parts and not any(part.lower() in self.repo_tools.ignore_dirs for part in relative.parts):
                relevant = True
                break
        if not relevant:
            return False
        requested = self.request_project_inventory(str(base), content_recheck=content_recheck)
        if not requested:
            # The directory may have changed without individual file events.
            # Withdraw watcher coverage until the inventory request is durable.
            self._defer_watch_reconciliation(str(base))
        return requested

    def notify_path_changed(
        self, changed_path: str, *, fast_path: bool = False, root_hint: str | None = None,
        watcher_event: str = "",
    ) -> bool:
        """Coalesce watcher events and queue only the owning registered project."""
        from . import preprocess as services_module
        if not self._background_work_allowed():
            if root_hint is not None and not ignored_watch_event(
                self, root_hint, [changed_path], directory=False,
            ):
                self._defer_watch_reconciliation(root_hint)
            return False
        try:
            changed = services_module.Path(changed_path).resolve(strict=False)
        except Exception:
            return False
        try:
            with self._db_lock, services_module.closing(self._connect()) as con:
                if root_hint is None:
                    rows = con.execute("SELECT root FROM projects WHERE paused=0").fetchall()
                else:
                    rows = con.execute(
                        "SELECT root FROM projects WHERE root=? AND paused=0", (root_hint,)
                    ).fetchall()
        except Exception:
            if root_hint is not None:
                self._defer_watch_reconciliation(root_hint)
            return False

        matched_roots: list[str] = []
        matched_pairs: list[tuple[str, str]] = []
        matched_any = False
        for row in rows:
            try:
                root_path = services_module.Path(str(row[0])).resolve(strict=False)
            except (OSError, RuntimeError, ValueError):
                # One unavailable registered root must not terminate the watchdog
                # dispatch thread or prevent events from reaching other projects.
                continue
            try:
                rel = self._watch_relevant(root_path, changed)
            except (OSError, RuntimeError, ValueError):
                # ProjectConfigError (ValueError) can signal that policy changed
                # during resolution. Never infer eligibility from stale defaults.
                # Defer this registered root and keep the shared observer alive.
                self._defer_watch_reconciliation(str(row[0]), content_recheck=True)
                continue
            if rel is None:
                continue
            root = str(root_path)
            matched_any = True
            matched_pairs.append((root, rel))
            needs_recheck = False
            with self._dirty_lock:
                paths = self._dirty_paths.setdefault(root, set())
                first = not paths
                if rel in paths or len(paths) < _MAX_DIRTY_PATHS_PER_ROOT:
                    paths.add(rel)
                else:
                    # A large change burst can exceed the incremental backlog.
                    # Retain queued paths and require a full content recheck for
                    # omitted events. The watcher loop persists the request and
                    # clears this marker only if no newer events arrived.
                    needs_recheck = not self._missed_watch_events.get(root, 0)
                    self._missed_watch_events[root] = self._missed_watch_events.get(root, 0) + 1
                    self._missed_watch_content.add(root)
                self._watch_revisions[root] = self._watch_revisions.get(root, 0) + 1
                if watcher_event in {"created", "modified", "deleted", "moved"}:
                    events = getattr(self, "_recent_watch_events", None)
                    if events is not None:
                        key = (root, rel)
                        events.pop(key, None)
                        events[key] = (services_module.time.time(), watcher_event)
                        while len(events) > 2048:
                            events.pop(next(iter(events)))
            if needs_recheck:
                # Persist the first overflow immediately. Keep the missed marker
                # until the watcher loop reconciles any newer overflow events.
                self.request_project_inventory(root, content_recheck=True)
            if hasattr(self, "ingest_cache") and self.ingest_cache is not None:
                try:
                    self.ingest_cache.invalidate(rel, root=root)
                except Exception:
                    self._defer_watch_reconciliation(root)
            with self._hash_git_maps_lock:
                # A watcher event changes one file's Git blob identity. Keep the
                # rest of this generation's map warm; the next hash pass will
                # refresh only the changed path from the working tree.
                for generation_key, git_hashes in self._hash_git_maps.items():
                    if generation_key[0] == root:
                        git_hashes.pop(rel, None)
            if first:
                matched_roots.append(root)

        if fast_path:
            for r, rel in matched_pairs:
                try:
                    self.fast_update_file(r, rel, defer_derived=True)
                except Exception as fast_exc:
                    services_module.logger.debug("Fast path update error for %s: %s", rel, fast_exc)

        for root in matched_roots:
            try:
                def _queue_changed(con: sqlite3.Connection, r: str = root) -> None:
                    con.execute(
                        """UPDATE projects SET status='queued',
                               phase=CASE WHEN phase='complete' THEN 'inventory' ELSE phase END,
                               retry_after=CASE WHEN phase='inventory' AND status='waiting'
                                   AND last_error='inventory_incomplete:oversized_file'
                                   AND retry_after BETWEEN 0 AND 1.7976931348623157e308
                                   THEN 0 ELSE retry_after END,
                               next_check_at=0 WHERE root=? AND paused=0""", (r,)
                    )
                    self._rebalance_processing_slots(con, preferred_root=r)
                self._write_retry(_queue_changed)
            except Exception:
                # The CPU selector reconciles retained paths on its next writer turn.
                pass
        if matched_any:
            self._cpu_wakeup.set()
        return matched_any

    def request_project_inventory(self, root: str, *, content_recheck: bool = False) -> bool:
        """Persist inventory intent; a lost watch additionally requires content hashes."""
        from . import preprocess as services_module
        try:
            resolved = self._root(root)
        except (OSError, RuntimeError, ValueError):
            return False
        now = services_module.time.time()

        def request(con: sqlite3.Connection) -> bool:
            project = con.execute("SELECT paused FROM projects WHERE root=?", (resolved,)).fetchone()
            if project is None:
                return False
            if bool(project["paused"]):
                return True
            cursor = con.execute(
                """UPDATE projects SET
                       inventory_request_generation=inventory_request_generation+1,
                       inventory_content_recheck_generation=CASE WHEN ? THEN inventory_request_generation+1 ELSE inventory_content_recheck_generation END,
                       status=CASE WHEN status IN ('complete','paused','waiting') THEN 'queued' ELSE status END,
                       phase=CASE WHEN status='waiting' AND inventory_completed_generation>0
                                      AND phase IN ('hash','code_index','deterministic','lexical','rag') THEN phase
                                  WHEN status IN ('complete','paused','waiting') THEN 'inventory' ELSE phase END,
                       next_check_at=CASE WHEN status IN ('complete','paused','waiting') THEN 0 ELSE next_check_at END,
                       retry_after=0,
                       updated_at=?
                   WHERE root=? AND paused=0""",
                (int(require_recheck), now, resolved),
            )
            if cursor.rowcount:
                con.execute("DELETE FROM external_index_state WHERE root=?", (resolved,))
            return cursor.rowcount == 1

        with self._dirty_lock:
            pending_before = int(self._pending_inventory_requests.get(resolved, 0))
            recheck_before = int(self._pending_inventory_rechecks.get(resolved, 0))
            require_recheck = bool(content_recheck or recheck_before)
        try:
            requested = bool(self._write_retry(request, actor_priority=0))
        except Exception:
            with self._dirty_lock:
                self._pending_inventory_requests[resolved] = (
                    int(self._pending_inventory_requests.get(resolved, 0)) + 1
                )
                if content_recheck:
                    self._pending_inventory_rechecks[resolved] = (
                        int(self._pending_inventory_rechecks.get(resolved, 0)) + 1
                    )
            self._wake_all()
            return False
        with self._dirty_lock:
            pending_now = int(self._pending_inventory_requests.get(resolved, 0))
            remaining = max(0, pending_now - pending_before) if requested else 0
            if remaining:
                self._pending_inventory_requests[resolved] = remaining
            else:
                self._pending_inventory_requests.pop(resolved, None)
            recheck_now = int(self._pending_inventory_rechecks.get(resolved, 0))
            remaining_rechecks = max(0, recheck_now - recheck_before) if requested else 0
            if remaining_rechecks:
                self._pending_inventory_rechecks[resolved] = remaining_rechecks
            else:
                self._pending_inventory_rechecks.pop(resolved, None)
        if requested:
            # Lost events and full scans invalidate foreground fingerprints even
            # when no individual changed path is known.
            with self._dirty_lock:
                self._watch_revisions[resolved] = self._watch_revisions.get(resolved, 0) + 1
            self._invalidate_status_cache()
            self._wake_all()
        return requested

    def recent_change_events(self, root: str, paths: list[str]) -> dict[str, dict[str, Any]]:
        """Return bounded, ephemeral watcher observations; never infer authorship."""
        from . import preprocess as services_module
        resolved = self._root(root)
        cutoff = services_module.time.time() - 3600
        with self._dirty_lock:
            events = getattr(self, "_recent_watch_events", {})
            return {path: {"observed_at": entry[0], "event": entry[1]}
                    for path in paths[:256] if (entry := events.get((resolved, path))) is not None
                    and entry[0] >= cutoff}

    def cache_fingerprint(self, root: str) -> dict[str, Any] | None:
        """Return a zero-process watcher revision for any initialized project.

        The watcher revision changes immediately on relevant filesystem events, so
        foreground caches invalidate without waiting for preprocessing to finish and
        without spawning Git while a project is being incrementally refreshed.
        """
        from . import preprocess as services_module
        resolved = self._root(root)
        if not self._watcher_covers(resolved):
            return None
        try:
            with services_module.closing(self._read_connection()) as con:
                row = con.execute("SELECT status,phase,generation,inventory_hash,structural_hash,"
                                  "inventory_request_generation,inventory_completed_generation "
                                  "FROM projects WHERE root=? AND paused=0", (resolved,)).fetchone()
            if not row or not row["inventory_hash"]:
                return None
            if (int(row["inventory_request_generation"] or 0) > int(row["inventory_completed_generation"] or 0)
                    or (row["inventory_request_generation"] and row["status"] != "complete")):
                # An overflow or directory event may hide arbitrary changes.
                # Do not advertise a cache fingerprint until reconciliation ends.
                return None
            with self._dirty_lock:
                if self._pending_inventory_requests.get(resolved, 0):
                    return None
                watch_revision = int(self._watch_revisions.get(resolved, 0))
                dirty_paths = sorted(self._dirty_paths.get(resolved, set()))[:256]
                dirty_count = len(self._dirty_paths.get(resolved, set()))
            _api, project_context = self._project_config_context(resolved)
            config_digest = str(getattr(project_context, "config_digest", ""))
            fp = services_module.stable_hash({
                "root": resolved, "generation": int(row["generation"] or 0),
                "inventory": row["inventory_hash"], "structure": row["structural_hash"],
                "watch_revision": watch_revision, "project_config": config_digest,
            })
            return {
                "success": True, "root": resolved, "kind": "preprocessed-watcher",
                "fingerprint": fp, "dirty": dirty_count > 0, "changed_files": dirty_count,
                "changed_paths": dirty_paths, "status": str(row["status"]),
                "phase": str(row["phase"]), "project_config_digest": config_digest,
                "created_at": services_module.time.time(),
            }
        except (ImportError, OSError, OverflowError, services_module.sqlite3.Error, TypeError, ValueError) as exc:
            services_module.logger.debug("watcher cache fingerprint unavailable error_type=%s", type(exc).__name__)
            return None

    def indexed_paths(self, root: str) -> list[str]:
        """Return watcher-owned file paths without walking the working tree."""
        from . import preprocess as services_module
        resolved = self._root(root)
        with services_module.closing(self._read_connection()) as con:
            rows = con.execute(
                "SELECT path FROM file_refs WHERE root=? ORDER BY path",
                (resolved,),
            ).fetchall()
        return [str(row[0]) for row in rows]

    def context_revision(self, root: str, *, deadline: float | None = None) -> str:
        """Cheap revision for local-model answer caching and preprocessed context."""
        from . import preprocess as services_module
        resolved = self._root(root)
        try:
            with services_module.closing(self._read_connection(deadline=deadline)) as con:
                p = con.execute("SELECT generation,inventory_hash,structural_hash,status FROM projects WHERE root=?", (resolved,)).fetchone()
                project = con.execute("SELECT revision_hash,updated_at FROM project_cards WHERE root=?", (resolved,)).fetchone()
                modules = [tuple(row) for row in con.execute(
                    "SELECT module,revision_hash,updated_at FROM module_cards WHERE root=? ORDER BY module",
                    (resolved,),
                )]
                cap = con.execute("SELECT MAX(updated_at) FROM task_capsules WHERE root=?", (resolved,)).fetchone()
            return services_module.stable_hash({
                "project": tuple(p) if p else None,
                "project_card": tuple(project) if project else None,
                "modules": modules,
                "capsules": cap[0] if cap else None,
            })
        except Exception:
            return "cold"

    def _related_worktrees(self, root: str) -> list[str]:
        from . import preprocess as services_module
        if not self.discover_worktrees:
            return []
        now = services_module.time.monotonic()
        with self._worktree_lock:
            cached = self._worktree_cache.get(root)
            if cached and now - cached[0] < self.worktree_discovery_ttl:
                return list(cached[1])
        try:
            roots = services_module.discover_worktree_roots(root)
        except Exception:
            return []
        if roots is None:
            # Unknown inventory must not become a fresh cached empty sibling set.
            return []
        related = [item for item in roots if item != root][:self.max_discovered_worktrees]
        with self._worktree_lock:
            if len(self._worktree_cache) > 256:
                oldest_roots = sorted(self._worktree_cache.keys(), key=lambda k: self._worktree_cache[k][0])[:128]
                for k in oldest_roots:
                    self._worktree_cache.pop(k, None)
            self._worktree_cache[root] = (now, related)
        return related

    def _register_discovered_worktrees(self, root: str) -> None:
        # A linked Git worktree can discover the same sibling set as its parent.
        # Never recurse from it; otherwise one explicit registration fans out into
        # every worktree and bloats all derived indexes.
        from . import preprocess as services_module
        git_marker = services_module.Path(root) / ".git"
        if git_marker.is_file():
            return
        siblings = self._related_worktrees(root)
        if not siblings:
            return
        now = services_module.time.time()
        owned: list[tuple[str, Any]] = []
        for sibling in sorted(set(siblings)):
            if sibling == root:
                continue
            lock = self._project_registration_lock(sibling)
            if lock.acquire(blocking=False):
                owned.append((sibling, lock))
        if not owned:
            return

        def register_siblings(con: sqlite3.Connection) -> None:
            for sibling, _lock in owned:
                if self._is_internal_root(sibling) or self._is_ephemeral_root(sibling):
                    continue
                workspace = self.rag.workspace_id(sibling)
                row = con.execute("SELECT root FROM projects WHERE root=?", (sibling,)).fetchone()
                if row is None:
                    con.execute(
                        """INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (sibling, workspace, "waiting", "inventory", 0, 0, now, now, 0, 0, 0, "worktree-discovery"),
                    )
                else:
                    con.execute(
                        "UPDATE projects SET workspace=? WHERE root=?",
                        (workspace, sibling),
                    )

        try:
            self._write_retry(register_siblings)
        except Exception:
            # Discovery is an acceleration feature. A Git/SQLite failure must not
            # turn foreground project registration into a failure.
            pass
        finally:
            for _sibling, lock in reversed(owned):
                lock.release()

    def _seed_from_parent(self, root: str, parent_root: str) -> dict[str, int]:
        """Inherit precomputed caches from parent repository into a worktree."""
        from . import preprocess as services_module
        stats = {"file_refs": 0, "code_index": 0, "deterministic": 0}
        resolved = self._root(root)
        parent_resolved = self._root(parent_root)
        if not services_module.Path(resolved).is_dir() or not services_module.Path(parent_resolved).is_dir():
            return stats
        if resolved == parent_resolved:
            return stats
        if not self._parent_snapshot_is_current(parent_resolved):
            return stats

        now = services_module.time.time()
        base = services_module.Path(resolved)

        # 1. Seed file_refs & source_index from preprocess.sqlite3
        try:
            with services_module.closing(self._connect()) as con:
                p_rows = con.execute(
                    "SELECT path, size, content_hash FROM file_refs WHERE root=? AND needs_hash=0 AND content_hash<>''",
                    (parent_resolved,),
                ).fetchall()
            try:
                clean_git_hashes = self.repo_tools.git_blob_map(resolved)
            except Exception:
                clean_git_hashes = {}

            candidates: list[tuple[str, str, int, int, tuple[int, ...]]] = []
            stale_candidates: list[tuple[str, str]] = []
            for row in p_rows:
                rel = str(row["path"]).replace("\\", "/")
                parent_hash = str(row["content_hash"] or "")
                child_file = (base / rel).resolve(strict=False)
                if not child_file.is_file():
                    continue
                try:
                    before = child_file.stat()
                    child_size = int(before.st_size)
                    if child_size != int(row["size"]):
                        stale_candidates.append((rel, parent_hash))
                        continue
                    if parent_hash.startswith("git:"):
                        child_hash = str(clean_git_hashes.get(rel) or "")
                    else:
                        child_hash = str(self.repo_tools._hash_file_only(child_file) or "")
                    after = child_file.stat()
                    identity_before = (
                        int(before.st_size), int(before.st_mtime_ns),
                        int(getattr(before, "st_ctime_ns", 0)), int(getattr(before, "st_ino", 0)),
                        int(getattr(before, "st_dev", 0)),
                    )
                    identity_after = (
                        int(after.st_size), int(after.st_mtime_ns),
                        int(getattr(after, "st_ctime_ns", 0)), int(getattr(after, "st_ino", 0)),
                        int(getattr(after, "st_dev", 0)),
                    )
                    if not child_hash or child_hash != parent_hash or identity_before != identity_after:
                        stale_candidates.append((rel, parent_hash))
                        continue
                    candidates.append((rel, parent_hash, child_size, int(after.st_mtime_ns), identity_after))
                except OSError:
                    stale_candidates.append((rel, parent_hash))

            verified_candidates = []
            for rel, parent_hash, size, mtime_ns, identity in candidates:
                child_file = (base / rel).resolve(strict=False)
                try:
                    st = child_file.stat()
                except OSError:
                    continue
                current_identity = (
                    int(st.st_size), int(st.st_mtime_ns),
                    int(getattr(st, "st_ctime_ns", 0)), int(getattr(st, "st_ino", 0)),
                    int(getattr(st, "st_dev", 0)),
                )
                if current_identity == identity:
                    verified_candidates.append((rel, parent_hash, size, mtime_ns))

            if verified_candidates or stale_candidates:
                with self._db_lock, services_module.closing(self._connect()) as con:
                    with services_module.write_transaction(con, max_duration_seconds=5.0, rollback_label="preprocessor derived refs"):
                        for rel, parent_hash in stale_candidates:
                            con.execute(
                                """UPDATE file_refs
                                   SET content_hash='',needs_hash=1,rag_hash=NULL,card_key=NULL,updated_at=?
                                   WHERE root=? AND path=? AND content_hash=? AND needs_hash=0
                                     AND EXISTS (
                                         SELECT 1 FROM file_refs p
                                         WHERE p.root=? AND p.path=? AND p.content_hash=? AND p.needs_hash=0
                                     )""",
                                (now, resolved, rel, parent_hash, parent_resolved, rel, parent_hash),
                            )
                            con.execute(
                                """DELETE FROM source_index
                                   WHERE root=? AND path=? AND content_hash=?
                                     AND EXISTS (
                                         SELECT 1 FROM file_refs p
                                         WHERE p.root=? AND p.path=? AND p.content_hash=? AND p.needs_hash=0
                                     )""",
                                (resolved, rel, parent_hash, parent_resolved, rel, parent_hash),
                            )
                        for rel, parent_hash, size, mtime_ns in verified_candidates:
                            parent = con.execute(
                                """SELECT card_key FROM file_refs
                                   WHERE root=? AND path=? AND content_hash=? AND size=? AND needs_hash=0""",
                                (parent_resolved, rel, parent_hash, size),
                            ).fetchone()
                            if parent is None:
                                continue
                            inserted = con.execute(
                                """INSERT OR IGNORE INTO file_refs(
                                    root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,
                                    last_accessed_at,generation,card_key,updated_at
                                ) VALUES(?,?,?,?,?,0,NULL,?,1,?,?)""",
                                (resolved, rel, parent_hash, size, mtime_ns, now, parent["card_key"], now),
                            )
                            if inserted.rowcount > 0:
                                stats["file_refs"] += 1
                            child = con.execute(
                                "SELECT content_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                                (resolved, rel),
                            ).fetchone()
                            if child is not None and str(child["content_hash"] or "") == parent_hash and int(child["needs_hash"] or 0) == 0:
                                con.execute(
                                    """INSERT OR IGNORE INTO source_index(root,path,content_hash,text,updated_at,text_origin)
                                       SELECT ?,path,content_hash,text,?,text_origin FROM source_index
                                       WHERE root=? AND path=? AND content_hash=? AND text_origin='source'""",
                                    (resolved, now, parent_resolved, rel, parent_hash),
                                )
        except (OSError, services_module.sqlite3.Error) as exc:
            services_module.logger.warning("worktree file cache seed skipped (%s)", type(exc).__name__)

        # 2. Seed deterministic.sqlite3 (test_source_links)
        if self.deterministic is not None:
            try:
                with services_module.closing(self.deterministic._connect()) as det_con:
                    det_con.execute(
                        """INSERT OR IGNORE INTO test_source_links(root, source_path, test_path, confidence, updated_at)
                           SELECT ?, source_path, test_path, confidence, ? FROM test_source_links WHERE root=?""",
                        (resolved, now, parent_resolved),
                    )
                    det_con.commit()
                    stats["deterministic"] = 1
            except (OSError, services_module.sqlite3.Error) as exc:
                services_module.logger.warning("worktree deterministic cache seed skipped (%s)", type(exc).__name__)

        # Code-index admission is demand-driven by actual source evidence in
        # _step_code_index. Cloning the parent's full per-root index here makes
        # every worktree multiply unrelated rows and overstates its coverage.
        # Shared content-addressed parse blobs remain available to later indexing.

        return stats

    def _parent_snapshot_is_current(self, parent_root: str) -> bool:
        """Only share cache from a completed parent with no known pending edits."""
        from . import preprocess as services_module
        try:
            with services_module.closing(self._read_connection()) as con:
                row = con.execute(
                    "SELECT status,phase,paused,force_refresh,last_complete_at,inventory_hash,structural_hash "
                    "FROM projects WHERE root=?",
                    (parent_root,),
                ).fetchone()
            return bool(
                row
                and row["status"] == "complete"
                and row["phase"] == "complete"
                and not row["paused"]
                and not row["force_refresh"]
                and float(row["last_complete_at"] or 0) > 0
                and row["inventory_hash"]
                and row["structural_hash"]
                and not self._dirty_paths_pending(parent_root)
            )
        except Exception:
            return False

    def _wake_discovered_worktrees(self, parent_root: str) -> None:
        from . import preprocess as services_module
        parent = self._root(parent_root)
        # A linked worktree must not release its siblings; only the main checkout owns them.
        if (services_module.Path(parent) / ".git").is_file() or not self._parent_snapshot_is_current(parent):
            return
        siblings = self._related_worktrees(parent)
        if not siblings:
            return
        now = services_module.time.time()
        placeholders = ",".join("?" for _ in siblings)
        try:
            cur = self._write_retry(lambda con: con.execute(
                f"UPDATE projects SET status='queued',next_check_at=0,updated_at=? "
                f"WHERE root IN ({placeholders}) AND status='waiting' AND paused=0 "
                "AND registration_source='worktree-discovery' "
                "AND EXISTS (SELECT 1 FROM projects AS parent WHERE parent.root=? "
                "AND parent.paused=0 AND parent.status='complete')",
                (now, *siblings, parent),
            ))
        except Exception:
            return
        if getattr(cur, "rowcount", 0):
            self._wake_all()

    def register(self, root: str, *, force: bool = False, source: str = "agent", is_worktree: bool = False, parent_root: str | None = None) -> dict[str, Any]:
        if not self.enabled:
            return {"success": False, "enabled": False, "error": "preprocessing disabled", "terminal": True, "retryable": False}
        resolved = self._root(root)
        lock = self._project_registration_lock(resolved)
        if not lock.acquire(blocking=False):
            return {"success": False, "error_code": "project_registration_active", "error": "project registration is changing",
                    "operation_not_started": True, "retryable": True}
        try:
            return self._register_owned(resolved, force=force, source=source, is_worktree=is_worktree, parent_root=parent_root)
        finally:
            lock.release()

    def _register_owned(self, root: str, *, force: bool, source: str, is_worktree: bool, parent_root: str | None) -> dict[str, Any]:
        from . import preprocess as services_module
        if not self.enabled:
            return {"success": False, "enabled": False, "error": "preprocessing disabled", "terminal": True, "retryable": False}
        resolved = self._root(root)
        if not services_module.Path(resolved).is_dir():
            return {"success": False, "error": f"root directory does not exist: {resolved}", "terminal": True, "retryable": False}
        existing = self._project_row(resolved)
        if existing is not None and existing["last_error"] == "project_cleanup_pending":
            return {"success": False, "error_code": "project_cleanup_pending", "operation_not_started": True,
                    "terminal": True, "retryable": False, "recovery_action": "inspect_cleanup_pending"}
        if source == "tool-agent" and self._is_generated_install_subroot(resolved):
            return {"success": True, "ignored": True, "reason": "generated Hub output is not an automatic project",
                    "project": services_module.Path(resolved).name}
        if self._is_internal_root(resolved):
            return {"success": True, "ignored": True, "reason": "internal Local AI install/state directory", "project": services_module.Path(resolved).name}
        if self._is_ephemeral_root(resolved):
            return {"success": True, "ignored": True, "reason": "ephemeral/system directory is not a stable project", "project": services_module.Path(resolved).name}
        if self.require_project_markers and not self._has_project_marker(services_module.Path(resolved)):
            return {"success": True, "ignored": True, "reason": "directory has no stable project marker/source tree", "project": services_module.Path(resolved).name}
        workspace = self.rag.workspace_id(resolved)
        now = services_module.time.time()
        if force:
            self._code_index_pruned_generations = {
                key for key in getattr(self, "_code_index_pruned_generations", set()) if key[0] != resolved
            }
            self._deterministic_pruned_generations = {
                key for key in getattr(self, "_deterministic_pruned_generations", set()) if key[0] != resolved
            }
        def _register_tx(con: sqlite3.Connection) -> dict[str, Any] | None:
            row = con.execute("SELECT root,generation,paused,status,last_error FROM projects WHERE root=?", (resolved,)).fetchone()
            # Cleanup may have started after the initial read, including in
            # another process. Never enqueue work across that durable barrier.
            if row is not None and row["last_error"] == "project_cleanup_pending":
                return {"success": False, "error_code": "project_cleanup_pending",
                        "operation_not_started": True, "terminal": True, "retryable": False,
                        "recovery_action": "inspect_cleanup_pending"}
            recovered = row is not None and not row["paused"] and self._project_waits_for_root(row)
            if row is None:
                con.execute(
                    "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (resolved, workspace, "queued", "inventory", 0, int(force), now, now, now, 0, now, str(source or "agent")[:32]),
                )
            elif force:
                # Refresh requests new work without overriding an operator pause.
                # Explicit resume is the only operation that reopens admission.
                con.execute(
                    "UPDATE projects SET status=CASE WHEN paused=1 THEN status ELSE 'queued' END, phase='inventory', force_refresh=1, inventory_request_generation=inventory_request_generation+1, updated_at=?, last_requested_at=?, next_check_at=?, registration_source=?, last_error=CASE WHEN ? THEN NULL ELSE last_error END, retry_after=CASE WHEN ? THEN 0 ELSE retry_after END WHERE root=?",
                    (now, now, now, str(source or "agent")[:32], recovered, recovered, resolved),
                )
                # A forced rebuild must not expose old backend failures while the
                # refreshed Serena runs are still queued.
                con.execute("DELETE FROM external_index_state WHERE root=?", (resolved,))
            elif recovered:
                # The explicit registration confirms the checkout is back.
                # Recheck its inventory without waiting for the retry timer.
                con.execute(
                    "UPDATE projects SET status='queued',phase='inventory',force_refresh=1,last_error=NULL,"
                    "inventory_request_generation=inventory_request_generation+1,retry_after=0,"
                    "next_check_at=?,updated_at=?,last_requested_at=? WHERE root=? AND paused=0",
                    (now, now, now, resolved),
                )
            else:
                con.execute(
                    "UPDATE projects SET last_requested_at=? WHERE root=?",
                    (now, resolved),
                )
            # Repeated agent registration is common. Avoid scanning every
            # registered root when this request made no scheduling transition.
            if row is None or recovered or (force and not row["paused"]):
                self._rebalance_processing_slots(con, preferred_root=resolved)
            return None

        registration_error: dict[str, Any] | None = self._write_retry(_register_tx, actor_priority=0)
        if registration_error is not None:
            self._invalidate_status_cache()
            return registration_error
        try:
            if is_worktree or parent_root:
                p_root = parent_root or (self._related_worktrees(resolved)[0] if self._related_worktrees(resolved) else None)
                if p_root and p_root != resolved:
                    self._seed_from_parent(resolved, p_root)
            self._register_discovered_worktrees(resolved)
        finally:
            self._invalidate_status_cache()
        self._wake_all()
        return self.status(resolved)

    def refresh(self, root: str) -> dict[str, Any]:
        return self.register(root, force=True, source="agent")

    def refresh_business_logic(self, root: str) -> dict[str, Any]:
        """Queue project synthesis using existing cards without rebuilding the index."""
        from . import preprocess as services_module

        if not self.enabled:
            return {"success": False, "error": "preprocessing disabled", "terminal": True, "retryable": False}
        resolved = self._root(root)
        lock = self._project_step_lock(resolved)
        if not lock.acquire(blocking=False):
            return {"success": False, "error": "project step active", "retryable": True}
        try:
            def queue(con: sqlite3.Connection) -> dict[str, Any]:
                row = con.execute("SELECT status,phase,paused FROM projects WHERE root=?", (resolved,)).fetchone()
                if row is None:
                    return {"success": False, "error": "project is not registered", "terminal": True, "retryable": False}
                if row["paused"] or self._paused.is_set() or not self._background_work_allowed():
                    return {"success": False, "error": "preprocessing paused", "retryable": True}
                if row["phase"] != "complete" or row["status"] != "complete":
                    return {"success": False, "error": "project preprocessing active", "retryable": True}
                card = con.execute("SELECT card_json FROM project_cards WHERE root=?", (resolved,)).fetchone()
                if card is None:
                    return {"success": False, "error": "project card unavailable", "terminal": True, "retryable": False}
                try:
                    data = services_module.json.loads(card["card_json"])
                except (TypeError, ValueError):
                    return {"success": False, "error": "invalid project card", "terminal": True, "retryable": False}
                if not isinstance(data, dict):
                    return {"success": False, "error": "invalid project card", "terminal": True, "retryable": False}
                data["synthesis_pending"] = True
                source_scan = data.get("business_source_scan")
                if isinstance(source_scan, dict) and source_scan.get("status") == "publication_unavailable":
                    source_scan["status"] = "pending"
                    if isinstance(data.get("business_logic"), dict):
                        from .preprocess_cards import _public_business_source_scan

                        data["business_logic"]["source_scan"] = _public_business_source_scan(source_scan)
                now = services_module.time.time()
                con.execute("UPDATE project_cards SET card_json=? WHERE root=?",
                            (services_module.json_dumps(data, ensure_ascii=False), resolved))
                con.execute("""UPDATE projects SET phase='project',status='queued',retry_after=0,
                               next_check_at=0,updated_at=? WHERE root=?""", (now, resolved))
                return {"success": True, "queued": True, "root": resolved}

            result: dict[str, Any] = self._write_retry(queue, actor_priority=0)
        finally:
            lock.release()
        if result.get("queued"):
            self._invalidate_status_cache()
            self._wake_all()
        return result

    def apply_battery_power_policy(self, power_status: dict[str, Any]) -> None:
        from .gpu_monitor import is_battery_saver_active

        if not isinstance(power_status, dict):
            return
        if is_battery_saver_active(power_status):
            if not self.is_paused():
                self.pause(source="battery")
            return
        recovered = (
            power_status.get("on_battery") is False
            or power_status.get("on_battery") is True
            and type(power_status.get("battery_percent")) is int
            and power_status["battery_percent"] >= 80
        )
        if recovered and self.battery_pause_marker.exists():
            self.resume(source="battery")

    def pause(self, root: str | None = None, *, source: str = "manual") -> dict[str, Any]:
        # Serialize marker, database and admission changes with resume.
        with self._control_lock:
            return self._pause_owned(root, source=source)

    def _pause_owned(self, root: str | None = None, *, source: str = "manual") -> dict[str, Any]:
        from . import preprocess as services_module
        if source not in {"manual", "battery"}:
            raise ValueError("unsupported preprocessing pause source")
        if root is None:
            self._paused.set()
            try:
                marker = self.battery_pause_marker if source == "battery" else self.pause_marker
                # Battery admission is global. Keep individual project pauses
                # intact so power recovery cannot resume an operator-paused root.
                marker.write_text(f"{'battery-v2' if source == 'battery' else 'paused'} {services_module.time.time()}\n", encoding="utf-8")
                if source == "manual": self.battery_pause_marker.unlink(missing_ok=True)
            except OSError:
                # The in-memory gate stays closed, but persistence was not confirmed.
                self._wake_all()
                return {"success": False, "error": "preprocessing pause marker could not be saved"}
            if source == "battery":
                self._wake_all()
                return self.status()
            def _pause_all(con: sqlite3.Connection) -> None:
                con.execute("UPDATE projects SET paused=1, status=CASE WHEN status='running' THEN 'paused' ELSE status END, updated_at=?", (services_module.time.time(),))
            # Serialize the durable pause with automatic missing-root cleanup.
            with self._db_maintenance_lock:
                self._write_retry(_pause_all, actor_priority=0)
            self._wake_all()
            return self.status()
        resolved = self._root(root)
        with self._db_maintenance_lock:
            def pause_project(con: sqlite3.Connection) -> dict[str, Any] | None:
                error = self._project_control_error(con, resolved)
                if error:
                    return error
                con.execute("UPDATE projects SET paused=1,status=CASE WHEN status='complete' AND phase='complete' "
                            "THEN status ELSE 'paused' END,updated_at=? WHERE root=?",
                            (services_module.time.time(), resolved))
                return None

            error: dict[str, Any] | None = self._write_retry(pause_project, actor_priority=0)
            if error:
                return error
        self._invalidate_status_cache()
        self._wake_all(); return self.status(resolved)

    @staticmethod
    def _retry_exhausted_card_failures(
        con: sqlite3.Connection, now: float, root: str | None = None, *, roots: tuple[str, ...] | None = None,
    ) -> None:
        # An explicit resume starts a new attempt window for confirmed failures.
        # Unknown outcomes and active claims must never be replayed here.
        if roots is not None:
            if not roots:
                return
            placeholders = ",".join("?" for _ in roots)
            scope = f" AND content_hash IN (SELECT content_hash FROM file_refs WHERE root IN ({placeholders}))"
            params = roots
        else:
            scope = " AND content_hash IN (SELECT content_hash FROM file_refs WHERE root=?)" if root is not None else ""
            params = (root,) if root is not None else ()
        con.execute(
            "UPDATE file_card_enrichment SET status='failed',attempts=0,retry_after=0,updated_at=? "
            "WHERE (status='terminal_failure' OR (status='failed' AND attempts>=3)) AND lease_until<=?" + scope,
            (now, now, *params),
        )

    def _resume_all_projects(self, source: str, *, recheck_completed: bool = False) -> dict[str, Any]:
        from . import preprocess as services_module
        if source == "battery":
            if getattr(self, "_startup_repair_unconfirmed", False):
                self._paused.set()
                return self.status()
            try:
                marker = self.battery_pause_marker.read_text(encoding="utf-8")
            except FileNotFoundError:
                return self.status()
            except OSError:
                return {"success": False, "error": "battery pause marker could not be read"}
            try:
                self.battery_pause_marker.unlink(missing_ok=True)
            except OSError:
                return {"success": False, "error": "battery pause marker could not be removed"}
            if self.pause_marker.exists():
                self._paused.set()
                return self.status()
            if marker.startswith("battery-v2 "):
                # This marker never changed per-project pause flags.
                self._paused.clear()
                self._wake_all()
                return self.status()
        # Watcher events for paused projects are ignored even when the watcher
        # remains active. Recheck completed projects on an explicit global resume.
        reconcile_paused = recheck_completed or source == "manual"

        def resume_all(con: sqlite3.Connection) -> tuple[str, ...]:
            now = services_module.time.time()
            fenced = tuple(getattr(self, "_unconfirmed_writes", ()))
            from .preprocess_status import _retry_timestamp

            checkpoints = list(con.execute("SELECT root,stats_json,last_error,retry_after FROM projects"))
            eligible = [row for row in checkpoints if row[2] != "project_cleanup_pending"]
            invalid_retry = [(row[0],) for row in eligible if _retry_timestamp(row[3]) is None]
            # Automatic power recovery must never erase a damaged retry fence.
            # An explicit manual resume rechecks inventory before proceeding.
            con.executemany("UPDATE projects SET paused=1,status='error' WHERE root=?", invalid_retry)
            readable = [(row[0],) for row in eligible if self._checkpoint_stats_readable(row[1])
                        and (source == "manual" or _retry_timestamp(row[3]) is not None)]
            unreadable = [(row[0],) for row in eligible if not self._checkpoint_stats_readable(row[1])
                          and _retry_timestamp(row[3]) is not None]
            if source == "manual":
                if getattr(self, "_startup_repair_unconfirmed", False):
                    con.execute("UPDATE projects SET paused=1,status='paused' WHERE status='running'")
                con.executemany("UPDATE projects SET paused=1,status='paused' WHERE root=? "
                                "AND COALESCE(last_error,'')<>'project_cleanup_pending'", ((root,) for root in fenced))
            # A live watcher reconciles detached watches when it reattaches.
            # Otherwise paused completed projects also need an inventory check.
            resume_pending = "paused=1" if reconcile_paused else "(paused=1 AND NOT (status='complete' AND phase='complete'))"
            reset_schedule = "1" if recheck_completed else f"({resume_pending} OR NOT (status='complete' AND phase='complete'))"
            con.executemany(
                f"UPDATE projects SET inventory_request_generation=inventory_request_generation+CASE WHEN {resume_pending} THEN 1 ELSE 0 END, "
                f"phase=CASE WHEN {resume_pending} THEN 'inventory' ELSE phase END, "
                f"force_refresh=CASE WHEN ? AND {resume_pending} THEN 1 ELSE force_refresh END, "
                f"paused=0, status=CASE WHEN {resume_pending} OR status='paused' THEN 'queued' ELSE status END, "
                f"retry_after=CASE WHEN {reset_schedule} THEN 0 ELSE retry_after END, "
                f"next_check_at=CASE WHEN {reset_schedule} THEN ? ELSE next_check_at END, updated_at=? "
                "WHERE COALESCE(last_error,'')<>'project_cleanup_pending' AND root=?", ((source == "manual" and reconcile_paused, now, now, root) for (root,) in readable),
            )
            if source == "battery":
                con.executemany("UPDATE projects SET paused=1,status='error' WHERE root=? "
                                "AND COALESCE(last_error,'')<>'project_cleanup_pending'", ((root,) for root in fenced))
            if source == "manual":
                roots = tuple(root for (root,) in readable)
                for offset in range(0, len(roots), 500):
                    self._retry_exhausted_card_failures(con, now, roots=roots[offset:offset + 500])
            if recheck_completed:
                con.executemany(
                    "UPDATE projects SET status='waiting',phase='inventory',next_check_at=0,updated_at=? "
                    "WHERE status='complete' AND phase='complete' AND root=?", ((now, root) for (root,) in readable),
                )
            con.executemany("UPDATE projects SET paused=1,status='error',retry_after=0 WHERE root=?", unreadable)
            self._rebalance_processing_slots(con)
            return tuple(root for (root,) in readable)

        resumed_roots = self._write_retry(resume_all, actor_priority=0)
        # Preserve the durable pause until the database update succeeds.
        try:
            self.pause_marker.unlink(missing_ok=True)
            self.battery_pause_marker.unlink(missing_ok=True)
        except OSError:
            self._paused.set()
            return {"success": False, "error": "preprocessing pause marker could not be removed"}
        if source == "manual" and getattr(self, "_unconfirmed_writes", None):
            with self._step_locks_guard:
                self._unconfirmed_writes.difference_update(resumed_roots or ())
        if source == "manual":
            self._startup_repair_unconfirmed = False
        self._paused.clear()
        self._wake_all()
        return self.status()

    def resume(self, root: str | None = None, *, source: str = "manual") -> dict[str, Any]:
        with self._control_lock:
            return self._resume_owned(root, source=source)

    def _resume_owned(self, root: str | None = None, *, source: str = "manual") -> dict[str, Any]:
        from . import preprocess as services_module
        if source not in {"manual", "battery"}:
            raise ValueError("unsupported preprocessing resume source")
        if root is None:
            return self._resume_all_projects(source)
        resolved = self._root(root)
        if source == "battery" and resolved in getattr(self, "_unconfirmed_writes", ()):
            return self.status(resolved)
        def _resume_tx(con: sqlite3.Connection) -> dict[str, Any] | None:
            now = services_module.time.time()
            error = self._project_control_error(con, resolved)
            if error:
                return error
            from .preprocess_status import _retry_timestamp

            raw_stats, retry_at = con.execute(
                "SELECT stats_json,retry_after FROM projects WHERE root=?", (resolved,)
            ).fetchone()
            if _retry_timestamp(retry_at) is None:
                if source == "battery":
                    return {"success": False, "error_code": "project_retry_state_unreadable",
                            "operation_not_started": True, "terminal": True, "retryable": False,
                            "recovery_action": "inspect_unknown_outcome"}
                # Manual resume must restart at inventory rather than trust the
                # damaged checkpoint's phase or retry schedule.
                con.execute("UPDATE projects SET paused=1,status='error' WHERE root=?", (resolved,))
            if not self._checkpoint_stats_readable(raw_stats):
                return {"success": False, "error_code": "project_stats_unreadable", "operation_not_started": True,
                        "terminal": True, "retryable": False, "recovery_action": "inspect_unknown_outcome"}
            if resolved in getattr(self, "_unconfirmed_writes", ()):
                con.execute("UPDATE projects SET paused=1,status='paused' WHERE root=?", (resolved,))
            # A scoped resume rechecks a paused inventory: watcher events may
            # have been ignored while the project was paused or detached.
            # An already-running step must not be relabeled as queued.
            changed = con.execute("""UPDATE projects SET
                inventory_request_generation=inventory_request_generation+paused,
                paused=0,
                status=CASE WHEN status='running' AND paused=0 THEN status ELSE 'queued' END,
                phase=CASE WHEN paused=1 OR phase='complete' THEN 'inventory' ELSE phase END,
                force_refresh=CASE WHEN paused=1 AND ? THEN 1 ELSE force_refresh END,
                retry_after=CASE WHEN status='running' AND paused=0 THEN retry_after ELSE 0 END,
                next_check_at=CASE WHEN status='running' AND paused=0 THEN next_check_at ELSE ? END,
                last_requested_at=CASE WHEN status='running' AND paused=0 THEN last_requested_at ELSE ? END
                WHERE root=? AND COALESCE(last_error,'')<>'project_cleanup_pending'
                AND NOT (paused=0 AND status='complete' AND phase='complete')""", (source == "manual", now, now, resolved)).rowcount
            if source == "manual":
                self._retry_exhausted_card_failures(con, now, resolved)
            if changed:
                self._rebalance_processing_slots(con, preferred_root=resolved)
            return None
        error: dict[str, Any] | None = self._write_retry(_resume_tx, actor_priority=0)
        if error:
            return error
        self._invalidate_status_cache()
        if resolved in getattr(self, "_unconfirmed_writes", ()):
            with self._step_locks_guard:
                self._unconfirmed_writes.discard(resolved)
        self._wake_all(); return self.status(resolved)

    def start_exclusive(self) -> dict[str, Any]:
        """Resume all registered projects and recheck completed inventories.

        This keeps content-addressed caches and leaves in-flight phases untouched.
        """
        if not self.enabled:
            return {"success": False, "error": "preprocessing is disabled"}
        with self._control_lock:
            return self._resume_all_projects("manual", recheck_completed=True)

    def cancel(self, root: str) -> dict[str, Any]:
        # Cancel means stop scheduling this project but keep all reusable derived cache.
        return self.pause(root)

    def _live_workspace_paths(self, workspace: str, excluding_root: str) -> set[str]:
        from . import preprocess as services_module
        with self._db_lock, services_module.closing(self._connect()) as con:
            aliases = con.execute(
                "SELECT projects.root,file_refs.path FROM file_refs "
                "JOIN projects ON projects.root=file_refs.root "
                "WHERE projects.workspace=? AND projects.root<>?",
                (workspace, excluding_root),
            ).fetchall()
        return {
            str(alias["path"]).replace("\\", "/")
            for alias in aliases
            if services_module.Path(str(alias["root"])).is_dir()
        }

    def _purge_project_secondary_indexes(self, root: str, workspace: str | None) -> bool:
        """Purge only project-owned rows; callers retain registry ownership on failure."""
        from . import preprocess as services_module
        cascade_ok = True
        if self.code_index is not None:
            try:
                result = self.code_index.prune(root, [])
                if not isinstance(result, dict) or not result.get("success"):
                    cascade_ok = False
                    services_module.logger.warning(
                        "deleted-project code-index purge incomplete (%s)",
                        result.get("error", "unknown") if isinstance(result, dict) else "invalid result",
                    )
            except Exception as exc:
                cascade_ok = False
                services_module.logger.warning("deleted-project code-index purge incomplete (%s)", type(exc).__name__)
        if self.deterministic is not None:
            try:
                with services_module.closing(self.deterministic._connect()) as det_con:
                    det_con.execute("DELETE FROM files WHERE root=?", (root,))
                    det_con.execute("DELETE FROM facts WHERE root=?", (root,))
                    det_con.commit()
            except Exception as exc:
                cascade_ok = False
                services_module.logger.warning(
                    "deleted-project deterministic purge incomplete (%s: %s)",
                    type(exc).__name__, exc,
                )
        if self.rag is not None:
            try:
                rag_workspace = workspace
                if rag_workspace is None:
                    rag_workspace = str(self.rag.workspace_id(root))
                live_paths = self._live_workspace_paths(rag_workspace, root)
                self.rag.remove_project(
                    root, workspace=rag_workspace, preserve_paths=live_paths
                )
            except Exception as exc:
                cascade_ok = False
                services_module.logger.warning("deleted-project RAG purge incomplete (%s)", type(exc).__name__)
        return cascade_ok

    def _mark_project_cleanup_pending(self, root: str) -> None:
        from . import preprocess as services_module
        with self._db_lock, services_module.closing(self._connect()) as con:
            con.execute(
                "UPDATE projects SET status='error',paused=1,retry_after=0,last_error='project_cleanup_pending',"
                "next_check_at=0,updated_at=? WHERE root=?",
                (services_module.time.time(), root),
            )
            con.commit()
        self._invalidate_status_cache()

    def unregister(self, root: str, purge_data: bool = False) -> dict[str, Any]:
        """Remove scheduler registration; optionally purge workspace derived data."""
        if type(purge_data) is not bool:
            return {"success": False, "error_code": "invalid_request", "error": "purge_data must be a boolean",
                    "operation_not_started": True, "terminal": True, "retryable": False}
        resolved = self._root(root)
        lock = self._project_step_lock(resolved)
        if not lock.acquire(blocking=False):
            return {"success": False, "error_code": "project_step_active", "error": "project step active",
                    "operation_not_started": True, "retryable": True}
        try:
            return self._unregister_locked(resolved, purge_data)
        finally:
            lock.release()

    def _unregister_locked(self, resolved: str, purge_data: bool, *, require_missing: bool = False) -> dict[str, Any]:
        """Remove a project only while no step can publish its derived data."""
        lock = self._project_registration_lock(resolved)
        if not lock.acquire(blocking=False):
            return {"success": False, "error_code": "project_registration_active", "error": "project registration is changing",
                    "operation_not_started": True, "retryable": True}
        try:
            if require_missing and self._project_root_state(resolved) != "missing":
                return {"success": True, "removed": 0, "skipped": True}
            return self._unregister_owned(resolved, purge_data, require_missing=require_missing)
        finally:
            lock.release()

    def _unregister_owned(self, resolved: str, purge_data: bool, *, require_missing: bool = False) -> dict[str, Any]:
        from . import preprocess as services_module
        if purge_data:
            with self._db_lock, services_module.closing(self._connect()) as con:
                row = con.execute(
                    "SELECT workspace FROM projects WHERE root=?", (resolved,)
                ).fetchone()
            workspace = str(row["workspace"]) if row is not None else None
            # Persist the intent before touching any secondary store. A process
            # interruption must leave a paused, explicitly recoverable record.
            if row is not None:
                self._mark_project_cleanup_pending(resolved)
            if not self._purge_project_secondary_indexes(resolved, workspace):
                self._mark_project_cleanup_pending(resolved)
                self._wake_all()
                return {
                    "success": False,
                    "removed": 0,
                    "project": services_module.Path(resolved).name,
                    "purged": False,
                }
            # A detached checkout can return while secondary stores are being
            # purged. Keep its registration and rebuild the now-incomplete index.
            root_state = self._project_root_state(resolved) if require_missing else "missing"
            if root_state not in {"missing", "directory"}:
                self._mark_project_cleanup_pending(resolved)
                self._wake_all()
                return {"success": False, "removed": 0, "purged": False,
                        "error_code": "project_cleanup_pending"}
            try:
                with self._db_lock, services_module.closing(self._connect()) as con:
                    if root_state == "directory":
                        cur = con.execute(
                            "UPDATE projects SET status='queued',phase='inventory',paused=0,force_refresh=1,"
                            "inventory_request_generation=inventory_request_generation+1,last_error=NULL,"
                            "retry_after=0,next_check_at=0,updated_at=? WHERE root=?",
                            (services_module.time.time(), resolved),
                        )
                    else:
                        cur = con.execute("DELETE FROM projects WHERE root=?", (resolved,))
                    con.execute("DELETE FROM file_refs WHERE root=?", (resolved,))
                    con.execute("DELETE FROM source_index WHERE root=?", (resolved,))
                    self._delete_fts_rows(con, "root=?", (resolved,))
                    con.execute("DELETE FROM module_cards WHERE root=?", (resolved,))
                    con.execute("DELETE FROM project_cards WHERE root=?", (resolved,))
                    con.execute("DELETE FROM project_business_logic_pages WHERE root=?", (resolved,))
                    con.execute("DELETE FROM project_business_logic_terms WHERE root=?", (resolved,))
                    con.execute("DELETE FROM hot_query_state WHERE root=?", (resolved,))
                    con.execute("DELETE FROM task_capsules WHERE root=?", (resolved,))
                    con.execute("DELETE FROM external_index_state WHERE root=?", (resolved,))
                    con.commit()
            except Exception as exc:
                self._mark_project_cleanup_pending(resolved)
                services_module.logger.warning("worktree registry purge incomplete (%s)", type(exc).__name__)
                self._wake_all()
                return {
                    "success": False,
                    "removed": 0,
                    "project": services_module.Path(resolved).name,
                    "purged": False,
                }
            self._forget_project_runtime(resolved)
            self._wake_all()
            if root_state == "directory":
                self._invalidate_status_cache()
                return {"success": True, "removed": 0, "purged": False, "skipped": True,
                        "reindex_required": True}
            return {
                "success": True,
                "removed": int(cur.rowcount or 0),
                "project": services_module.Path(resolved).name,
                "purged": True,
            }

        with self._db_lock, services_module.closing(self._connect()) as con:
            row = con.execute("SELECT last_error FROM projects WHERE root=?", (resolved,)).fetchone()
            if row is not None and row["last_error"] == "project_cleanup_pending":
                return {"success": False, "error_code": "project_cleanup_pending", "operation_not_started": True,
                        "terminal": True, "retryable": False, "recovery_action": "inspect_cleanup_pending"}
            cur = con.execute("DELETE FROM projects WHERE root=?", (resolved,))
            con.commit()
        self._forget_project_runtime(resolved)
        self._wake_all()
        return {"success": True, "removed": int(cur.rowcount or 0), "project": services_module.Path(resolved).name, "purged": False}

    def cleanup_deleted_projects(self) -> dict[str, Any]:
        """Scan all registered projects and remove projects whose root directory no longer exists on disk."""
        with self._db_maintenance_lock:
            return self._cleanup_deleted_projects_locked()

    def _cleanup_deleted_projects_locked(self, *, prune_missing: bool = True) -> dict[str, Any]:
        """Run deleted-project cleanup while the database maintenance lock is held."""
        from . import preprocess as services_module
        pruned: list[str] = []
        with self._db_lock, services_module.closing(self._connect()) as con:
            rows = con.execute("SELECT root,workspace,paused,status,last_error,next_check_at,retry_after FROM projects").fetchall()
        failed: list[str] = []
        deferred: list[str] = []
        for row in rows:
            root = str(row["root"])
            if not prune_missing and row["last_error"] == "project_cleanup_pending":
                # Only an explicit purge retry may finish an interrupted removal.
                continue
            if (not prune_missing and self._project_waits_for_root(row)
                    and max(row["next_check_at"] or 0, row["retry_after"] or 0) > services_module.time.time()):
                # Another project's maintenance must not postpone this retry.
                continue
            # A paused project may be temporarily offline by operator intent.
            if row["paused"] and not (row["status"] == "error" and row["last_error"] == "project_cleanup_pending"):
                continue
            state = self._project_root_state(root)
            if state == "directory":
                now = services_module.time.time()
                if (not prune_missing and self._project_waits_for_root(row)
                        and max(row["next_check_at"] or 0, row["retry_after"] or 0) <= now):
                    # The checkout may have changed while detached. Request a
                    # full inventory, without overriding an operator pause.
                    self._write_retry(lambda con: con.execute(
                        "UPDATE projects SET status='queued',phase='inventory',force_refresh=1,"
                        "inventory_request_generation=inventory_request_generation+1,"
                        "retry_after=0,next_check_at=0,last_error=NULL,updated_at=? "
                        "WHERE root=? AND paused=0 AND status='waiting' AND last_error=?",
                        (now, root, row["last_error"]),
                    ), actor_priority=0)
                    self._invalidate_status_cache()
                continue
            if state == "not_directory":
                self._mark_project_waiting_for_unavailable_root(
                    root, services_module.time.time(), reason="project root is not a directory"
                )
                continue
            if state == "volume_unavailable":
                now = services_module.time.time()
                self._mark_project_waiting_for_unavailable_root(root, now)
                continue
            if state == "inaccessible":
                self._mark_project_waiting_for_unavailable_root(
                    root, services_module.time.time(), reason="project root inaccessible"
                )
                continue
            if not prune_missing:
                # A missing checkout may be on a detached or remounted volume.
                # Preserve registration and derived data during idle maintenance.
                self._mark_project_waiting_for_unavailable_root(
                    root, services_module.time.time(), reason="project_root_missing"
                )
                continue

            lock = self._project_step_lock(root)
            if not lock.acquire(blocking=False):
                deferred.append(root)
                continue
            try:
                # The checkout may have returned while the step was finishing.
                if self._project_root_state(root) != "missing":
                    continue
                result = self._unregister_locked(root, True, require_missing=True)
                if result.get("skipped"):
                    continue
                if result["success"]:
                    pruned.append(root)
                elif result.get("error_code") == "project_registration_active":
                    deferred.append(root)
                else:
                    failed.append(root)
            finally:
                lock.release()

        # Clean up any orphaned secondary rows whose project is no longer in the registry
        try:
            with self._db_lock, services_module.closing(self._connect()) as con:
                con.execute("DELETE FROM file_refs WHERE root NOT IN (SELECT root FROM projects)")
                con.execute("DELETE FROM source_index WHERE root NOT IN (SELECT root FROM projects)")
                self._delete_fts_rows(con, "root NOT IN (SELECT root FROM projects)", ())
                con.execute("DELETE FROM module_cards WHERE root NOT IN (SELECT root FROM projects)")
                con.execute("DELETE FROM project_cards WHERE root NOT IN (SELECT root FROM projects)")
                con.execute("DELETE FROM project_business_logic_pages WHERE root NOT IN (SELECT root FROM projects)")
                con.execute("DELETE FROM project_business_logic_terms WHERE root NOT IN (SELECT root FROM projects)")
                con.execute("DELETE FROM hot_query_state WHERE root NOT IN (SELECT root FROM projects)")
                con.execute("DELETE FROM task_capsules WHERE root NOT IN (SELECT root FROM projects)")
                con.commit()
        except Exception as exc:
            services_module.logger.warning("orphaned secondary index purge incomplete (%s)", type(exc).__name__)

        self._vacuum_derived_databases()


        self._wake_all()
        return {
            "success": not failed and not deferred,
            "pruned_count": len(pruned),
            "pruned_projects": pruned,
            "failed_count": len(failed),
            "failed_projects": failed,
            "deferred_count": len(deferred),
            "deferred_projects": deferred,
            "message": (
                f"Successfully cleaned up {len(pruned)} missing worktree(s)/project(s)"
                if pruned
                else f"Cleanup incomplete for {len(failed)} missing project(s)"
                if failed
                else "No missing projects found (all active directories exist on disk)"
            ),
        }

    def _vacuum_derived_databases(self) -> None:
        """Reclaim a bounded batch of free pages from owned derived indexes."""
        from . import preprocess as services_module
        vacuum_paths = [self.db_path]
        for owner in (self.code_index, self.deterministic, self.rag):
            path = getattr(owner, "db_path", None) if owner is not None else None
            if path is not None:
                vacuum_paths.append(services_module.Path(path))
        for path in dict.fromkeys(vacuum_paths):
            result = services_module.incremental_vacuum(path)
            if not result.get("success"):
                services_module.logger.warning(
                    "deleted-project database vacuum incomplete path=%s error_type=%s error=%s",
                    path,
                    result.get("error", "unknown"),
                    result.get("error_message", result.get("error", "unknown")),
                )

    def cleanup_orphaned_indexes(self, max_roots: int | None = None) -> dict[str, Any]:
        """Bounded idle cleanup for derived index roots no longer registered."""
        from . import preprocess as services_module
        with self._db_lock, services_module.closing(self._connect()) as con:
            active = {str(row[0]) for row in con.execute("SELECT root FROM projects").fetchall()}
        limit = max(1, int(max_roots or self.cfg.get("orphan_cleanup_roots_per_run", 4)))
        removed: dict[str, int] = {}
        stores = (
            (self.code_index, frozenset({"files", "symbols", "refs", "edges"})),
            (self.deterministic, frozenset({"files", "facts", "fact_fts", "dependencies", "scripts", "project_state", "query_cache"})),
        )
        for component, allowed_tables in stores:
            if component is None or not hasattr(component, "_connect"):
                continue
            try:
                lock = getattr(component, "_lock", services_module.nullcontext())
                with lock, services_module.closing(component._connect()) as con:
                    roots = [str(row[0]) for row in con.execute("SELECT DISTINCT root FROM files").fetchall()]
                    orphans = [root for root in roots if root not in active and not services_module.Path(root).exists()][:limit]
                    existing = {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    for root in orphans:
                        for table in allowed_tables:
                            if table in existing:
                                # table is validated against frozenset — safe for f-string interpolation
                                con.execute(f"DELETE FROM {table} WHERE root=?", (root,))  # noqa: S608
                        removed[root] = removed.get(root, 0) + 1
                    if orphans:
                        con.commit()
            except (services_module.sqlite3.DatabaseError, OSError):
                continue
        return {"success": True, "removed_roots": sorted(removed), "removed_count": len(removed)}
