from __future__ import annotations

import json
import sqlite3
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .preprocess_state import PreprocessState


def code_index_progress_stats(row: Mapping[str, Any] | sqlite3.Row) -> dict[str, Any]:
    try:
        value = json.loads(dict(row).get("stats_json") or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


_CODE_INDEX_SCAN_PAGE_SIZE = 256
_CODE_INDEX_ALLOWED_CACHE_ROOTS = 16


def _inventory_matches_files(root: str, rows: list[Any]) -> bool | None:
    """Check the bounded pending batch against its recorded inventory identity."""
    base = Path(root).resolve()
    inaccessible = False
    for row in rows:
        try:
            path = (base / str(row["path"])).resolve(strict=True)
            path.relative_to(base)
            current = path.stat()
            if not stat.S_ISREG(current.st_mode) or (current.st_size, current.st_mtime_ns) != (row["size"], row["mtime_ns"]):
                return False
        except (FileNotFoundError, NotADirectoryError, ValueError):
            return False
        except (OSError, RuntimeError):
            # A later row may prove drift even when this file cannot be read.
            inaccessible = True
    return None if inaccessible else True


class PreprocessCodeIndexMixin(PreprocessState):
    def _step_code_index(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        progress_stats = code_index_progress_stats(row)
        code_index = self.code_index
        if code_index is None:
            if progress_stats.get("code_index_retry"):
                retry_at = services_module.time.time() + 300.0
                self._set_project(root, phase="code_index", status="queued",
                                  last_error="code_index_unavailable", retry_after=retry_at, next_check_at=retry_at)
                return True
            self._set_project(root, phase="deterministic")
            return True
        # Parsing is sequential and an isolated parser can take up to 25s
        # per file. Yield the scheduler between small durable batches.
        limit = min(8, max(1, int(self.cfg.get("code_index_files_per_step", 8))))
        generation_key = (root, int(row.get("generation", 0) or 0))
        # A minor inventory can remove files without advancing the major
        # generation. Recheck missing references for each completed scan.
        missing_key = (*generation_key, int(row.get("inventory_completed_generation", 0) or 0))
        if missing_key not in self._missing_refs_checked_generations:
            self._prune_missing_file_refs(root)
            self._missing_refs_checked_generations.add(missing_key)
            self._missing_refs_checked_generations = self._bound_generation_set(self._missing_refs_checked_generations)
        settings = self._project_settings(root)
        path_policy = services_module.ProjectPathPolicy(root, settings)
        allowed: dict[str, str] | None = None
        # A unique token follows only the exact cached allowlist instance. A
        # scan cursor need not retain the potentially large dict after eviction.
        allowed_identity: object | None = None
        source_revision: int | None = None
        allowed_cache_lock = getattr(self, "_code_index_allowed_cache_lock", None)
        allowed_cache = getattr(self, "_code_index_allowed_cache", None)
        with self._db_lock, services_module.closing(self._connect()) as con:
            con.execute("BEGIN")
            try:
                revision_row = con.execute(
                    "SELECT revision FROM file_refs_revision WHERE root=?", (root,),
                ).fetchone()
                source_revision = int(revision_row[0]) if revision_row is not None else 0
            except services_module.sqlite3.Error:
                # Older or damaged derived state has no usable revision fence;
                # rebuild the allowlist and prune on each bounded pass.
                source_revision = None
            if allowed_cache_lock is not None and isinstance(allowed_cache, dict) and source_revision is not None:
                with allowed_cache_lock:
                    cached = allowed_cache.get(root)
                    if (
                        cached is not None
                        and cached[0] == generation_key[1]
                        and cached[1] == source_revision
                        and cached[2] == settings
                    ):
                        allowed = cached[3]
                        allowed_identity = cached[4]
                        allowed_cache.pop(root, None)
                        allowed_cache[root] = cached
            if allowed is None:
                allowed = {}
                cursor = con.execute(
                    "SELECT path,content_hash,size FROM file_refs WHERE root=? AND needs_hash=0 AND content_hash<>'' ORDER BY path",
                    (root,),
                )
                while True:
                    batch = cursor.fetchmany(256)
                    if not batch:
                        break
                    for row_ref in batch:
                        path = str(row_ref["path"])
                        if any(part.lower() in self.repo_tools.ignore_dirs for part in services_module.Path(path).parts[:-1]):
                            continue
                        if self._project_path_allowed(
                            root, path, settings, phase="call_graph",
                            size_bytes=int(row_ref["size"] or 0), path_policy=path_policy,
                        ):
                            allowed[path] = str(row_ref["content_hash"])
                if (
                    source_revision is not None
                    and allowed_cache_lock is not None
                    and isinstance(allowed_cache, dict)
                ):
                    if len(allowed) <= 50_000:
                        allowed_identity = object()
                        with allowed_cache_lock:
                            allowed_cache.pop(root, None)
                            allowed_cache[root] = (
                                generation_key[1], source_revision, settings, allowed, allowed_identity,
                            )
                            # Keep the allowlists for the concurrently scheduled
                            # roots. A smaller cache repeatedly resolves every
                            # path when the worker rotates between projects.
                            while len(allowed_cache) > _CODE_INDEX_ALLOWED_CACHE_ROOTS:
                                allowed_cache.pop(next(iter(allowed_cache)))
                    else:
                        with allowed_cache_lock:
                            allowed_cache.pop(root, None)
        pruned_generations: set[tuple[str, int, str, int | None]] = getattr(self, "_code_index_pruned_generations", set())
        prune_key = (root, generation_key[1], repr(settings), source_revision)
        if source_revision is None or prune_key not in pruned_generations:
            prune_result = code_index.prune(root, allowed.keys())
            if not isinstance(prune_result, dict) or prune_result.get("success") is not True:
                raise RuntimeError("code index prune failed")
            if source_revision is not None:
                pruned_generations.add(prune_key)
                self._code_index_pruned_generations = self._bound_generation_set(pruned_generations)
        # Evidence is a record of source material actually served to an agent.
        # The repository inventory alone is not a reason to grow the index.
        evidence_store = getattr(getattr(self, "services", None), "evidence_store", None)
        recent_paths = getattr(evidence_store, "recent_paths", None)
        demand = []
        if callable(recent_paths):
            try:
                result = recent_paths(root, limit=256)
                if not isinstance(result, list):
                    raise TypeError("recent_paths must return a list")
                demand = result
            except (services_module.sqlite3.Error, OSError, ValueError, TypeError) as exc:
                # Demand evidence is optional. Fall through to the bounded Git
                # seed path instead of parking otherwise indexable projects.
                services_module.logger.warning(
                    "Code-index demand unavailable; using bounded Git seeds (%s)",
                    type(exc).__name__,
                )
        seeds: list[str] = []
        neighbors: list[str] | None
        bundle_import = str(row.get("registration_source", "")) == "bundle-import"
        try:
            seeds = list(dict.fromkeys(str(item.get("path", "")).replace("\\", "/")
                                        for item in demand if isinstance(item, dict)))
            seeds = [path for path in seeds if path in allowed]
            if bundle_import:
                # Symbol rows are derived state and are not portable in a bundle.
                # Rebuild all imported refs in bounded batches even when the new
                # checkout has no recent evidence or Git history to seed demand.
                seeds = list(allowed)
            elif not seeds:
                seeds.extend(self._proactive_git_seeds(root, allowed))
            from .code_index_demand import one_hop_related_files, two_hop_related_files
            demand_hops = max(1, int(self.cfg.get("demand_hops", 1)))
            ic = getattr(self, "ingest_cache", None)
            if bundle_import:
                # Every allowed file is already a seed. Import expansion can
                # only return members of the same allowlist.
                neighbors = []
            else:
                cache_key = (root, generation_key[1], source_revision, repr(settings), demand_hops, tuple(seeds))
                cache = getattr(self, "_code_index_demand_cache", None)
                neighbors = None
                if source_revision is not None and isinstance(cache, dict) and allowed_cache_lock is not None:
                    with allowed_cache_lock:
                        neighbors = cache.get(cache_key)
                if neighbors is None:
                    expand = two_hop_related_files if demand_hops >= 2 else one_hop_related_files
                    neighbors = expand(services_module.Path(root), seeds, set(allowed), self.repo_tools, ingest_cache=ic)
                    if source_revision is not None and isinstance(cache, dict) and allowed_cache_lock is not None:
                        with allowed_cache_lock:
                            cache[cache_key] = neighbors
                            while len(cache) > 4:
                                cache.pop(next(iter(cache)))
            # A bundle's seeds already equal all allowed paths, in order.
            priority_paths = () if bundle_import else tuple(dict.fromkeys([*seeds, *neighbors]))
        except (services_module.sqlite3.Error, OSError, ValueError, TypeError) as exc:
            # Demand and dependency expansion set priority only. A failure there
            # must not suppress the complete allowlisted call-graph index.
            services_module.logger.warning(
                "Code-index demand selection unavailable; scanning allowed files (%s)",
                type(exc).__name__,
            )
            priority_paths = tuple(dict.fromkeys(seeds))
        record_usage = getattr(code_index, "record_usage", None)
        if callable(record_usage):
            try:
                record_usage(
                    root,
                    [item for item in demand if isinstance(item, dict)
                     and str(item.get("path", "")).replace("\\", "/") in seeds],
                )
            except (services_module.sqlite3.Error, OSError, ValueError, TypeError) as exc:
                services_module.logger.warning(
                    "Code-index usage evidence write unavailable (%s)", type(exc).__name__,
                )
        cursor_lock = getattr(self, "_code_index_allowed_cache_lock", None)
        cursors = getattr(self, "_code_index_scan_cursors", None)
        if not isinstance(cursors, dict):
            cursors = {}
            self._code_index_scan_cursors = cursors
        scan_key = (generation_key[1], source_revision, repr(settings), len(allowed))
        cursor_state = None
        if cursor_lock is None:
            cursor_state = cursors.get(root)
        else:
            with cursor_lock:
                cursor_state = cursors.get(root)
        if not (
            isinstance(cursor_state, tuple) and len(cursor_state) == 6
            and isinstance(cursor_state[0], tuple) and len(cursor_state[0]) == 4
            and cursor_state[0][0] == scan_key[0]
            and cursor_state[0][2] == scan_key[2]
            and isinstance(cursor_state[1], tuple)
            and isinstance(cursor_state[2], int)
            and 0 <= cursor_state[2] <= len(cursor_state[1])
            and isinstance(cursor_state[3], tuple)
        ):
            cursor_state = None
        if (cursor_state is not None and cursor_state[0] == scan_key
                and allowed_identity is not None and cursor_state[4] is allowed_identity):
            # Demand affects the initial order only. The cached allowlist is
            # immutable and revision-fenced, so the complete plan remains valid.
            ordered_refs = cursor_state[1]
            scan_offset = cursor_state[2]
            deferred_paths = set(cursor_state[3])
        elif cursor_state is not None:
            # Inventory may change while a scan is in progress. Keep only the
            # unchanged prefix as completed, then finish the unchanged suffix.
            # Changed and new paths go last so they are scanned with new hashes.
            previous_refs = cursor_state[1]
            previous_offset = cursor_state[2]
            stable = {path for path, digest in previous_refs if allowed.get(path) == digest}
            prefix = tuple((path, digest) for path, digest in previous_refs[:previous_offset]
                           if path in stable)
            suffix = tuple((path, digest) for path, digest in previous_refs[previous_offset:]
                           if path in stable)
            additions = tuple((path, allowed[path]) for path in dict.fromkeys([*priority_paths, *allowed])
                              if path not in stable)
            ordered_refs = prefix + suffix + additions
            scan_offset = len(prefix)
            deferred_paths = set(cursor_state[3]) & stable
        else:
            ordered_refs = tuple((path, allowed[path]) for path in dict.fromkeys([*priority_paths, *allowed]))
            scan_offset = 0
            deferred_paths = set()
        cursor_identity = (allowed_identity, priority_paths if allowed_identity is not None else ())
        # Refresh the cursor identity even when a rebuilt plan is exactly equal
        # and a partial batch will not advance the page this step.
        if (cursor_state is None or cursor_state[1] is not ordered_refs
                or cursor_state[4] is not allowed_identity or cursor_state[5] != cursor_identity[1]):
            state = (scan_key, ordered_refs, scan_offset, tuple(sorted(deferred_paths)), *cursor_identity)
            if cursor_lock is None:
                cursors[root] = state
            else:
                with cursor_lock:
                    cursors[root] = state
                    while len(cursors) > 16:
                        cursors.pop(next(iter(cursors)))
        previously_deferred = set(deferred_paths)
        refs = list(ordered_refs[scan_offset:scan_offset + _CODE_INDEX_SCAN_PAGE_SIZE])

        def advance_scan_page() -> bool:
            next_offset = scan_offset + len(refs)
            if next_offset >= len(ordered_refs):
                if deferred_paths:
                    state = (scan_key, ordered_refs, 0, (), *cursor_identity)
                    if cursor_lock is None:
                        cursors[root] = state
                    else:
                        with cursor_lock:
                            cursors[root] = state
                    if not progress_stats.get("code_index_retry"):
                        # The graph is optional derived state. Finish independent
                        # source and retrieval indexing before retrying it.
                        progress_stats["code_index_deferred"] = True
                        self._set_project(root, phase="deterministic", status="queued", last_error=None,
                                          retry_after=0, stats_json=json.dumps(progress_stats, separators=(",", ":")))
                        return True
                    retry_at = services_module.time.time() + 300.0
                    self._set_project(
                        root, phase="code_index", status="queued",
                        last_error="code_index_budget_limited",
                        retry_after=retry_at, next_check_at=retry_at,
                    )
                    return True
                if cursor_lock is None:
                    cursors.pop(root, None)
                else:
                    with cursor_lock:
                        cursors.pop(root, None)
                if progress_stats.get("code_index_retry"):
                    progress_stats.pop("code_index_retry", None)
                    progress_stats.pop("code_index_deferred", None)
                    completed_at = services_module.time.time()
                    interval = max(30, int(self.cfg.get("auto_recheck_seconds", 1800)))
                    self._set_project(root, phase="complete", status="complete", last_complete_at=completed_at,
                                      next_check_at=completed_at + interval, force_refresh=0, last_error=None,
                                      retry_after=0, stats_json=json.dumps(progress_stats, separators=(",", ":")))
                    return True
                if str(row.get("last_error") or "").startswith("code_index_"):
                    self._set_project(root, phase="deterministic", last_error=None, retry_after=0.0)
                else:
                    self._set_project(root, phase="deterministic")
                return True
            state = (scan_key, ordered_refs, next_offset, tuple(sorted(deferred_paths)), *cursor_identity)
            if cursor_lock is None:
                cursors[root] = state
            else:
                with cursor_lock:
                    cursors[root] = state
            return False

        select_pending = getattr(code_index, "files_needing_reindex", None)

        def find_pending(candidate_refs: list[tuple[str, str]]) -> list[tuple[str, str]]:
            if callable(select_pending):
                selected = select_pending(root, candidate_refs)
            else:
                with services_module.closing(code_index._connect()) as ci_con:
                    existing = dict(
                        ci_con.execute("SELECT path, content_hash FROM files WHERE root=?", (root,)).fetchall()
                    )
                selected = [
                    (path, digest) for path, digest in candidate_refs if existing.get(path) != digest
                ]
            return [(path, digest) for path, digest in selected if path not in deferred_paths]

        try:
            pending_page = find_pending(refs)
        except Exception:
            pending_page = [item for item in refs if item[0] not in deferred_paths]
        pending = pending_page[:limit]
        if not pending:
            advance_scan_page()
            return True

        reserve = getattr(code_index, "reserve_minimum_write_budget", None)
        if callable(reserve):
            budget = reserve(root)
            if isinstance(budget, dict) and budget.get("budget_limited") is True:
                # Every new file requires at least this write budget. Avoid
                # parsing an entire page when none of its writes can fit.
                deferred_paths.update(path for path, _digest in pending_page)
                advance_scan_page()
                return True

        update_batch = getattr(code_index, "update_files_batch", None)
        if callable(update_batch):
            files_processed = 0
            cached = 0
            budget_limited_paths: set[str] = set()
            timed_out_paths: list[str] = []
            try:
                batches = [pending]
                while batches:
                    batch = batches.pop()
                    try:
                        result = update_batch(root, batch)
                    except TimeoutError:
                        if len(batch) == 1:
                            item = batch[0]
                            path = item[0] if isinstance(item, (tuple, list)) else item
                            timed_out_path = str(path)[:240]
                            timed_out_paths.append(timed_out_path)
                            services_module.logger.warning(
                                "Code-index file timed out; deferring %s", timed_out_path,
                            )
                            continue
                        midpoint = len(batch) // 2
                        batches.extend((batch[midpoint:], batch[:midpoint]))
                    else:
                        files_processed += int(result.get("files_processed", 0))
                        cached += int(result.get("cached", 0))
                        if result.get("budget_limited") is True:
                            reported_paths = result.get("budget_limited_paths")
                            limited_in_batch = (
                                {str(path) for path in reported_paths if str(path) in allowed}
                                if isinstance(reported_paths, list) else set()
                            )
                            if limited_in_batch:
                                budget_limited_paths.update(limited_in_batch)
                                deferred_paths.update(limited_in_batch)
                                continue
                            if len(batch) > 1 and not int(result.get("files_processed", 0)):
                                midpoint = len(batch) // 2
                                batches.extend((batch[midpoint:], batch[:midpoint]))
                                continue
                            if len(batch) == 1:
                                deferred_paths.add(str(batch[0][0]))
                                budget_limited_paths.add(str(batch[0][0]))
                                continue
                            deferred_paths.update(str(path) for path, _digest in batch)
                            budget_limited_paths.update(str(path) for path, _digest in batch)
            except Exception as batch_exc:
                from .project_config import ProjectConfigError
                if isinstance(batch_exc, ProjectConfigError):
                    services_module.logger.warning("Code-index batch skipped due to project configuration error (%s)", batch_exc)
                    retry_at = services_module.time.time() + 60.0
                    self._set_project(
                        root, phase="code_index", status="queued",
                        last_error="code_index_project_configuration_error",
                        retry_after=retry_at, next_check_at=retry_at,
                    )
                    return True
                services_module.logger.warning("Code-index batch update failed (%s)", type(batch_exc).__name__)
                progressed = files_processed + cached
                if progressed:
                    with self._stats_lock:
                        self._stats["code_index_files"] += progressed
                    self._record_progress(root, progressed)
                retry_at = services_module.time.time() + 60.0
                self._set_project(
                    root, phase="code_index", status="queued",
                    last_error=f"code_index_batch_failed:{type(batch_exc).__name__}",
                    retry_after=retry_at, next_check_at=retry_at,
                )
                return True
            progressed = files_processed + cached
            if timed_out_paths:
                if progressed:
                    with self._stats_lock:
                        self._stats["code_index_files"] += progressed
                    self._record_progress(root, progressed)
                retry_at = services_module.time.time() + 60.0
                self._set_project(
                    root, phase="code_index", status="queued",
                    last_error="code_index_batch_failed:TimeoutError",
                    retry_after=retry_at, next_check_at=retry_at,
                )
                return True
        else:
            files_processed = 0
            progressed = 0
            failed_update = False
            from .project_config import ProjectConfigError
            for p, digest in pending:
                try:
                    updated = bool(code_index.update_file(root, p, digest).get("success"))
                    progressed += int(updated)
                    failed_update |= not updated
                    if updated:
                        files_processed += 1
                except ProjectConfigError as cfg_exc:
                    services_module.logger.warning("Code-index file update skipped due to project configuration error (%s)", cfg_exc)
                    failed_update = True
                    break
                except Exception as index_exc:
                    services_module.logger.warning("Code-index file update failed (%s)", type(index_exc).__name__)
                    failed_update = True
            if failed_update:
                if progressed:
                    with self._stats_lock:
                        self._stats["code_index_files"] += progressed
                self._record_progress(root, progressed)
                retry_at = services_module.time.time() + 60.0
                self._set_project(
                    root, phase="code_index", status="queued",
                    last_error="code_index_file_update_failed",
                    retry_after=retry_at, next_check_at=retry_at,
                )
                return True
        with self._stats_lock:
            self._stats["code_index_files"] += progressed
        self._record_progress(root, progressed)
        try:
            pending_after = find_pending(refs)
            page_incomplete = bool(pending_after)
            # A vanished file may yield neither a write nor a cache hit.
            # Check only attempted paths, excluding deferred and later work.
            attempted = {path for path, _ in pending}
            remaining = [item for item in pending_after if item[0] in attempted]
        except Exception as selection_exc:
            services_module.logger.warning(
                "Code-index page completion check failed (%s)", type(selection_exc).__name__,
            )
            retry_at = services_module.time.time() + 60.0
            self._set_project(
                root, phase="code_index", status="queued",
                last_error=f"code_index_completion_check_failed:{type(selection_exc).__name__}",
                retry_after=retry_at, next_check_at=retry_at,
            )
            return True
        # The real index drops vanished files from its next selection. A short
        # batch therefore needs a check even if the page now appears complete.
        attempted_refs = [item for item in pending if item[0] not in deferred_paths]
        verify_refs = attempted_refs if progressed < len(attempted_refs) else remaining
        if verify_refs:
            with self._db_lock, services_module.closing(self._connect()) as con:
                placeholders = ",".join("?" for _ in verify_refs)
                inventory_rows = con.execute(
                    f"SELECT path,size,mtime_ns FROM file_refs WHERE root=? AND path IN ({placeholders}) AND needs_hash=0",
                    (root, *(path for path, _ in verify_refs)),
                ).fetchall()
            matches = len(inventory_rows) == len(verify_refs) and _inventory_matches_files(root, inventory_rows)
            if matches is False:
                self._set_project(root, phase="inventory", status="queued", next_check_at=0, retry_after=0,
                                  last_error="code_index_inventory_stale")
                return True
            if matches is None:
                retry_at = services_module.time.time() + 60.0
                self._set_project(root, phase="code_index", status="queued",
                                  last_error="code_index_batch_made_no_progress",
                                  retry_after=retry_at, next_check_at=retry_at)
                return True
            if remaining and progressed:
                self._set_project(root, phase="code_index", status="queued",
                                  last_error="code_index_identity_mismatch",
                                  retry_after=services_module.time.time() + 60.0,
                                  next_check_at=services_module.time.time() + 60.0)
                return True
        newly_deferred = deferred_paths - previously_deferred
        if page_incomplete and newly_deferred:
            state = (scan_key, ordered_refs, scan_offset, tuple(sorted(deferred_paths)), *cursor_identity)
            if cursor_lock is None:
                cursors[root] = state
            else:
                with cursor_lock:
                    cursors[root] = state
            return True
        if not page_incomplete:
            advance_scan_page()
        elif progressed == 0:
            retry_at = services_module.time.time() + 60.0
            self._set_project(
                root, phase="code_index", status="queued",
                last_error="code_index_batch_made_no_progress",
                retry_after=retry_at, next_check_at=retry_at,
            )
        return True
