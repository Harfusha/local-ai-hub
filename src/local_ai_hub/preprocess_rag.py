from __future__ import annotations

from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
from typing import Any, Callable, Protocol, TypeGuard, TypedDict

from .preprocess_state import PreprocessState
from .rag_outcomes import unconfirmed_embedding_result


class _StructuralReceiptStore(Protocol):
    def structural_source_receipts(
        self, root: str, *, workspace: str, paths: list[str],
    ) -> dict[str, str]: ...


def _supports_structural_receipts(store: object) -> TypeGuard[_StructuralReceiptStore]:
    return callable(getattr(store, "structural_source_receipts", None))


class _IndexOptions(TypedDict, total=False):
    expected_source_sha256: dict[str, str]


def _valid_coverage_counts(
    values: tuple[object, object, object, object],
) -> TypeGuard[tuple[int, int, int, int]]:
    return all(type(value) is int and value >= 0 for value in values)


def redirect_pending_rag_hash(prep: PreprocessState, row: dict[str, Any]) -> bool | None:
    """Return None only if this snapshot may continue with semantic work."""
    from . import preprocess as services_module
    from .preprocess_phases import _SNAPSHOT_GUARD

    root = str(row["root"])
    identity = (root, row["registered_at"], row["workspace"], row["generation"],
                "rag", row["inventory_completed_generation"])
    # Watcher requests can advance while the completed inventory is publishing.
    # Repair its invalidated refs without consuming the newer request or
    # waiting for unrelated embedding batches to drain.
    guard = (_SNAPSHOT_GUARD + " AND paused=0 AND status IN ('queued','running') AND retry_after<=?")
    pending = "EXISTS (SELECT 1 FROM file_refs WHERE root=? AND needs_hash=1)"
    with prep._db_lock, closing(prep._connect()) as con:
        current = con.execute(
            "SELECT " + pending + " FROM projects WHERE " + guard,
            (root, *identity, services_module.time.time()),
        ).fetchone()
    if current is None:
        return False
    if not current[0]:
        return None

    def redirect(con: sqlite3.Connection) -> bool:
        now = services_module.time.time()
        return con.execute(
            "UPDATE projects SET phase='hash',status='queued',updated_at=? WHERE "
            + guard + " AND " + pending,
            (now, *identity, now, root),
        ).rowcount == 1

    if not prep._write_retry(redirect, actor_priority=0):
        return False
    with prep._db_lock:
        getattr(prep, "_rag_batch_successes", {}).pop(root, None)
    prep._invalidate_status_cache()
    prep._wake_all()
    return True


class PreprocessRAGMixin(PreprocessState):
    _rag_sync_audit_cursors: dict[str, str]
    _rag_audit_scopes: dict[str, tuple[str, float | None, str, str, int | None, int | None]]
    _rag_batch_limits: dict[str, int]
    _rag_batch_successes: dict[str, int]

    def request_structural_rag_stage(self, root: str, *, backend: str, device: str) -> dict[str, Any]:
        from .preprocess_rag_routes import request_structural_rag_stage
        return request_structural_rag_stage(self,root,backend=backend,device=device)

    def commit_structural_rag_activation(self, root: str, *, request_id: str) -> dict[str, Any]:
        from .preprocess_rag_routes import commit_structural_rag_activation
        return commit_structural_rag_activation(self,root,request_id=request_id)

    def rollback_structural_rag_activation(self, root: str, *, request_id: str) -> dict[str, Any]:
        from .preprocess_rag_routes import rollback_structural_rag_activation
        return rollback_structural_rag_activation(self,root,request_id=request_id)

    def _step_structural_rag_stage(self, root: str, workspace: str, *, limit: int) -> bool | None:
        from .preprocess_rag_routes import step_structural_rag_stage
        return step_structural_rag_stage(self,root,workspace,limit=limit)

    def _begin_rag_audit(
        self, row: dict[str, Any],
    ) -> tuple[Any, Callable[[sqlite3.Connection], bool]]:
        """Share audit pages across inventory and RAG only for the same completed snapshot."""
        root, workspace = str(row["root"]), str(row["workspace"])
        from .rag_workspace_router import RAGWorkspaceRouter
        active_rag = self.rag.store_for_workspace(workspace) if isinstance(self.rag, RAGWorkspaceRouter) else self.rag
        # Equal coverage counters in different workspaces or index files do
        # not make an audit page or a previous prune reusable.
        scope = (workspace, row.get("registered_at"), str(getattr(active_rag, "db_path", "")),
                 str(getattr(active_rag, "index_fingerprint", "")),
                 row.get("generation"), row.get("inventory_completed_generation"))
        with self._db_lock:
            if not hasattr(self, "_rag_audit_scopes"):
                self._rag_audit_scopes = {}
            if self._rag_audit_scopes.get(root) != scope:
                getattr(self, "_rag_sync_audit_cursors", {}).pop(root, None)
                getattr(self, "_rag_inventory_digests", {}).pop(root, None)
            # Identity of this tuple also fences late results after a reset,
            # even if a subsequent registration happens to use equal values.
            self._rag_audit_scopes[root] = scope

        def current_registration(con: sqlite3.Connection) -> bool:
            if self._rag_audit_scopes.get(root) is not scope:
                return False
            if row.get("registered_at") is None:
                return True
            from .preprocess_phases import _SNAPSHOT_GUARD, _snapshot_args
            return con.execute(
                "SELECT 1 FROM projects WHERE " + _SNAPSHOT_GUARD, _snapshot_args(row),
            ).fetchone() is not None
        return active_rag, current_registration

    def _audit_rag_sync_batch(
        self, root: str, workspace: str, limit: int = 128,
        current_registration: Callable[[sqlite3.Connection], bool] | None = None,
    ) -> bool:
        """Audit one page and report whether another page may remain."""
        from . import preprocess as services_module
        with self._db_lock:
            cursors = getattr(self, "_rag_sync_audit_cursors", None)
            if cursors is None:
                cursors = self._rag_sync_audit_cursors = {}
            scope = getattr(self, "_rag_audit_scopes", {}).get(root)
            cursor = str(cursors.get(root, ""))
            with services_module.closing(self._connect()) as con:
                rows = con.execute(
                    """SELECT path,content_hash FROM file_refs
                       WHERE root=? AND needs_hash=0 AND content_hash<>''
                         AND rag_hash=content_hash AND path>?
                       ORDER BY path LIMIT ?""",
                    (root, cursor, limit),
                ).fetchall()
            more = len(rows) == limit
        def finish_page() -> bool:
            # Failed reads or writes must retry this page, not skip it.
            with self._db_lock:
                if getattr(self, "_rag_audit_scopes", {}).get(root) is not scope:
                    return False
                if more and rows:
                    cursors[root] = str(rows[-1]["path"])
                else:
                    cursors.pop(root, None)
            return more
        if not rows:
            return finish_page()

        semantic_paths = [str(item["path"]) for item in rows]
        if self.deterministic is not None and bool(self.cfg.get("skip_rag_for_deterministic_declarative", True)):
            semantic_paths = [
                path for path in semantic_paths if self.deterministic.semantic_needed(root, path)
            ]
        if not semantic_paths:
            return finish_page()
        indexed_paths = self.rag.indexed_paths(workspace=workspace, paths=semantic_paths)
        if not isinstance(indexed_paths, set):
            raise RuntimeError("RAG indexed-path check returned an invalid result")
        lexical_paths: set[str] = getattr(self.rag, "indexed_lexical_paths", lambda **_kwargs: set())(
            workspace=workspace, paths=semantic_paths,
        )
        if not isinstance(lexical_paths, set):
            raise RuntimeError("RAG lexical indexed-path check returned an invalid result")
        chunk_reader = getattr(self.rag, "indexed_chunk_paths", None)
        missing_chunks: set[str] = set()
        published_paths = (indexed_paths | lexical_paths).intersection(semantic_paths)
        if callable(chunk_reader) and published_paths:
            chunk_paths = chunk_reader(workspace=workspace, paths=sorted(published_paths))
            if not isinstance(chunk_paths, set):
                raise RuntimeError("RAG indexed-chunk check returned an invalid result")
            missing_chunks = {
                path for path in published_paths - chunk_paths
                if self._completed_rag_path_has_content(root, path)
            }
        missing = [
            str(item["path"]) for item in rows
            if str(item["path"]) in semantic_paths
            and (str(item["path"]) in missing_chunks or (
                str(item["path"]) not in indexed_paths and str(item["path"]) not in lexical_paths
            ))
        ]
        if not missing:
            return finish_page()
        now = services_module.time.time()
        with self._db_lock, services_module.closing(self._connect()) as con:
            if getattr(self, "_rag_audit_scopes", {}).get(root) is not scope:
                return False
            if current_registration is not None:
                con.execute("BEGIN IMMEDIATE")
                if not current_registration(con):
                    return False
            con.executemany(
                """UPDATE file_refs SET rag_hash=NULL,updated_at=?
                   WHERE root=? AND path=? AND content_hash=? AND rag_hash=? AND needs_hash=0""",
                [(now, root, str(item["path"]), str(item["content_hash"]), str(item["content_hash"]))
                 for item in rows if str(item["path"]) in missing],
            )
            con.commit()
        return finish_page()

    def _uncertain_path_excluded_from_inventory(self, root: str, relative: str, absent: bool) -> bool:
        """Prove one path's exclusion; the capped inventory alone cannot prove absence."""
        from .process_utils import run_hidden

        try:
            # Independent read only: do not acquire the preprocessing lock while
            # holding the RAG workspace lock. A current or retained source row
            # defeats the exclusion even if the earlier inventory omitted it.
            with closing(self._connect()) as con:
                if any(con.execute(
                    f"SELECT 1 FROM {table} WHERE root=? AND path=? LIMIT 1", (root, relative)
                ).fetchone() is not None for table in ("file_refs", "source_index")):
                    return False
            if absent:
                return True
            base = Path(root)
            path = base.joinpath(*relative.split("/"))
            if not self.repo_tools.prefer_git or not (base / ".git").exists():
                return False
            _api, context = self._project_config_context(root)
            if context is None:
                return False
            settings = context.settings
            # Explicit includes and custom extension discovery can bypass Git.
            # Do not infer exclusion where that policy could add this file.
            if (settings.force_include_paths
                    or any(action == "include" for action in settings.path_overrides.values())
                    or path.suffix.casefold() not in self.repo_tools.extensions):
                return False
            checked = self.repo_tools._resolve_inventory_path_safe_with_stat(base, path)
            if checked is None:
                return False
            _resolved_base, resolved, before = checked
            if (str(resolved.resolve(strict=True)) != str(resolved)
                    or not stat.S_ISREG(before.st_mode)
                    or before.st_size > self.repo_tools.max_file_bytes
                    or not all(self._project_path_allowed(root, relative, settings, phase=phase,
                                                          size_bytes=before.st_size)
                               for phase in ("preprocess", "rag"))):
                return False
            # Git check-ignore deliberately does not report tracked files. This
            # exact path check is independent of capped full-list enumeration.
            ignored = run_hidden(
                ["git", "-C", root, "check-ignore", "-q", "--", relative],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=self.repo_tools.git_files_timeout, check=False,
            )
            if ignored.returncode != 0:
                return False
            # A denied open or a replaced file cannot certify exclusion. No
            # source content or hash is read here.
            with resolved.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                after = self.repo_tools._resolve_inventory_path_safe_with_stat(base, path)
                if after is None:
                    return False
                after_stat = after[2]
                # Windows lstat and fstat may expose different ctime meanings.
                # Compare change time within the same API and the opened file's
                # actual identity, size and mtime across both APIs.
                return (
                    os.path.samestat(before, opened) and os.path.samestat(after_stat, opened)
                    and (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    == (after_stat.st_size, after_stat.st_mtime_ns, after_stat.st_ctime_ns)
                    and (before.st_size, before.st_mtime_ns) == (opened.st_size, opened.st_mtime_ns)
                )
        except (OSError, RuntimeError, ValueError, sqlite3.Error, subprocess.TimeoutExpired):
            return False

    def _step_rag(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        if self._yield():
            with self._db_lock:
                getattr(self, "_rag_batch_successes", {}).pop(root, None)
            return False
        if row.get("registered_at") is not None and row.get("phase") == "rag":
            redirected = redirect_pending_rag_hash(self, row)
            if redirected is not None:
                return redirected
        workspace = str(row["workspace"])
        from .rag import RAGStore
        active_rag, current_registration = self._begin_rag_audit(row)

        def advance_phase(phase: str) -> bool:
            if row.get("registered_at") is None:
                self._set_project(root, phase=phase)
                return True
            # A separate registry connection may have replaced this project
            # without touching the worker's in-memory audit scope.
            with self._db_lock, closing(self._connect()) as con:
                con.execute("BEGIN IMMEDIATE")
                if not current_registration(con):
                    return False
                con.execute("UPDATE projects SET phase=?,updated_at=? WHERE root=?",
                            (phase, services_module.time.time(), root))
                con.commit()
            self._invalidate_status_cache()
            return True

        # Audit even when every reference is marked complete. The RAG store
        # may have lost rows independently of the preprocessing database.
        if row.get("registered_at") is None:
            audit_more = self._audit_rag_sync_batch(root, workspace)
        else:
            audit_more = self._audit_rag_sync_batch(root, workspace, current_registration=current_registration)
        configured_limit = max(1, int(self.cfg.get("rag_files_per_step", 128)))
        # A preempted RAG step publishes no partial vector batch. Shrink the
        # next step for this root so recurring foreground work cannot repeatedly
        # discard an entire large batch. Recover after sustained progress and
        # reset once the root is caught up.
        with self._db_lock:
            batch_limits = getattr(self, "_rag_batch_limits", None)
            if batch_limits is None:
                batch_limits = self._rag_batch_limits = {}
            batch_successes = getattr(self, "_rag_batch_successes", None)
            if batch_successes is None:
                batch_successes = self._rag_batch_successes = {}
            limit = min(configured_limit, batch_limits.get(root, configured_limit))
        priority_paths = self._learned_priority_paths(root) if limit > 1 else ()
        with self._db_lock, services_module.closing(self._connect()) as con:
            if not current_registration(con):
                return False
            selection = """SELECT path,content_hash FROM file_refs
                   WHERE root=? AND needs_hash=0 AND content_hash<>''
                     AND COALESCE(rag_hash,'')<>content_hash"""
            order = """ ORDER BY
                     (COALESCE(last_accessed_at, 0) > 0) DESC,
                     COALESCE(centrality_score, 0.0) DESC,
                     -- Entry-points and key architectural files
                     CASE
                       WHEN path LIKE '%/Controllers/%' THEN 0
                       WHEN path LIKE '%/Runtime/%'     THEN 0
                       WHEN path LIKE '%/Core/%'        THEN 0
                       WHEN path LIKE '%/Services/%'    THEN 0
                       WHEN path LIKE '%Main%'          THEN 0
                       WHEN path LIKE '%Bootstrap%'     THEN 0
                       WHEN path LIKE '%/Tests/%'       THEN 2
                       WHEN path LIKE '%/test/%'        THEN 2
                       WHEN path LIKE '%_test%'         THEN 2
                       WHEN path LIKE '%.test.%'        THEN 2
                       WHEN path LIKE '%/Generated/%'   THEN 3
                       ELSE 1
                     END ASC,
                     size ASC,
                     path ASC
                   LIMIT ?"""
            pending = con.execute(selection + order, (root, limit)).fetchall()
            if pending and priority_paths:
                placeholders = ",".join("?" for _ in priority_paths)
                quota = min(limit - 1, max(1, limit // 4))
                preferred = con.execute(
                    selection + f" AND path IN ({placeholders})" + order,
                    (root, *priority_paths, quota),
                ).fetchall()
                seen = {str(item["path"]) for item in preferred}
                pending = (list(preferred) + [item for item in pending if str(item["path"]) not in seen])[:limit]
        reindex_paths = self._rag_reindex_paths(root, workspace, limit=128)
        if reindex_paths:
            # Rechunking can expand a single source into many embedding
            # batches. Keep migration steps small and resumable.
            reindex_paths = reindex_paths[:min(limit, 8)]
            already_pending = {str(item["path"]) for item in pending}
            reindex_paths = [path for path in reindex_paths if path not in already_pending][:limit]
            if reindex_paths:
                placeholders = ",".join("?" for _ in reindex_paths)
                with self._db_lock, services_module.closing(self._connect()) as con:
                    rows = con.execute(
                        f"SELECT path,content_hash FROM file_refs WHERE root=? AND needs_hash=0 "
                        f"AND content_hash<>'' AND path IN ({placeholders})",
                        (root, *reindex_paths),
                    ).fetchall()
                rows_by_path = {str(item["path"]): item for item in rows}
                reindex_pending = [rows_by_path[path] for path in reindex_paths if path in rows_by_path]
                pending = (reindex_pending + list(pending))[:limit]
        if not pending:
            if audit_more:
                # Keep the RAG phase scheduled until the bounded audit has
                # visited every completed reference.
                return True
            with self._db_lock, services_module.closing(self._connect()) as con:
                pending_hash = con.execute(
                    "SELECT 1 FROM file_refs WHERE root=? AND needs_hash=1 LIMIT 1",
                    (root,),
                ).fetchone()
            if pending_hash is not None:
                if row.get("registered_at") is not None and row.get("phase") == "rag":
                    return bool(redirect_pending_rag_hash(self, row))
                with self._db_lock:
                    batch_limits.pop(root, None)
                    batch_successes.pop(root, None)
                self._set_project(root, phase="hash")
                return True
            force = bool(row.get("force_refresh"))
            rag_store = active_rag
            if (isinstance(rag_store, RAGStore)
                    and not isinstance(getattr(rag_store,"_managed_structural_identity",None),dict)
                    and self._project_phase_allowed(root, "rag")):
                try:
                    authorized_workspace = rag_store.workspace_id(root) == workspace
                    if authorized_workspace:
                        rag_store.require_workspace_root(workspace=workspace, root=root)
                except (OSError, ValueError):
                    authorized_workspace = False
                if authorized_workspace:
                    from .rag_document_migration import migrate_document_batch
                    if migrate_document_batch(
                        rag_store, workspace, should_yield=self._yield,
                    ):
                        return True
            with self._db_lock, services_module.closing(self._connect()) as con:
                rev_row = con.execute(
                    "SELECT revision FROM file_refs_revision WHERE root=?", (root,),
                ).fetchone()
                curr_rev = int(rev_row[0]) if rev_row is not None else 0
                count_row = con.execute("SELECT count(*) FROM file_refs WHERE root=?", (root,)).fetchone()
                curr_count = int(count_row[0]) if count_row is not None else 0
                rag_snapshot: tuple[int, int, int, int] | None = None
                stats_provider = getattr(active_rag, "workspace_stats", None)
                rag_coverage_unknown = False
                if callable(stats_provider):
                    rag_coverage_unknown = True
                    try:
                        workspace_counts = stats_provider([workspace])
                        counts = workspace_counts.get(workspace, {}) if isinstance(workspace_counts, dict) else None
                        if isinstance(counts, dict) and counts.get("coverage_observed") is True:
                            values = (
                                counts.get("files"), counts.get("chunks"),
                                counts.get("chunked_files"), counts.get("index_generation"),
                            )
                            if _valid_coverage_counts(values):
                                rag_snapshot = values
                                rag_coverage_unknown = False
                    except (OSError, ValueError, TypeError, services_module.sqlite3.Error):
                        rag_snapshot = None
                        rag_coverage_unknown = True
                if not current_registration(con):
                    return False
                inventory_digest = (curr_rev, curr_count, rag_snapshot)
                cadence = float(self.cfg.get("rag_idle_audit_cadence_seconds", 300.0))
                now = services_module.time.time()
                cached_digest, last_audit = getattr(self, "_rag_inventory_digests", {}).get(root, (None, 0.0))
                if (not force and not rag_coverage_unknown and cached_digest == inventory_digest
                        and (now - last_audit) < cadence):
                    all_paths = None
                else:
                    all_paths = [str(r[0]) for r in con.execute("SELECT path FROM file_refs WHERE root=? ORDER BY path", (root,)).fetchall()]
        if not pending:
            if all_paths is None:
                staged=self._step_structural_rag_stage(root,workspace,limit=limit)
                if staged is not None:
                    return staged
                with self._db_lock:
                    batch_limits.pop(root, None)
                    batch_successes.pop(root, None)
                return advance_phase("files")
            with self._db_lock, services_module.closing(self._connect()) as con:
                semantic_rows = con.execute(
                    """SELECT f.path,f.content_hash
                       FROM file_refs f
                       WHERE f.root=? AND f.needs_hash=0 AND f.content_hash<>''
                       ORDER BY f.path""",
                    (root,),
                ).fetchall()
            deterministic = self.deterministic
            if deterministic is not None and not self.cfg.get("skip_rag_for_deterministic_declarative", True):
                deterministic = None
            semantic_paths = [
                str(item["path"] if isinstance(item, services_module.sqlite3.Row) else item[0])
                for item in semantic_rows
                if deterministic is None or deterministic.semantic_needed(
                    root, str(item["path"] if isinstance(item, services_module.sqlite3.Row) else item[0])
                )
            ]
            if semantic_paths:
                indexed_paths = active_rag.indexed_paths(workspace=workspace, paths=semantic_paths)
                if not isinstance(indexed_paths, set):
                    raise RuntimeError("RAG indexed-path check returned an invalid result")
                lexical_paths: set[str] = getattr(active_rag, "indexed_lexical_paths", lambda **_kwargs: set())(
                    workspace=workspace, paths=semantic_paths,
                )
                if not isinstance(lexical_paths, set):
                    raise RuntimeError("RAG lexical indexed-path check returned an invalid result")
                missing_paths = [
                    path for path in semantic_paths
                    if path not in indexed_paths and path not in lexical_paths
                ]
                if missing_paths:
                    hashes = {
                        str(item["path"] if isinstance(item, services_module.sqlite3.Row) else item[0]): str(item["content_hash"] if isinstance(item, services_module.sqlite3.Row) else item[1])
                        for item in semantic_rows
                    }
                    now = services_module.time.time()
                    with self._db_lock, services_module.closing(self._connect()) as con:
                        con.execute("BEGIN IMMEDIATE")
                        if not current_registration(con):
                            return False
                        con.executemany(
                            """UPDATE file_refs SET rag_hash=NULL,updated_at=?
                               WHERE root=? AND path=? AND content_hash=? AND needs_hash=0""",
                            [(now, root, path, hashes[path]) for path in missing_paths],
                        )
                        con.commit()
                        getattr(self, "_rag_inventory_digests", {}).pop(root, None)
                    return True
            with self._db_lock, closing(self._connect()) as con:
                if not current_registration(con):
                    return False
                batch_limits.pop(root, None)
                batch_successes.pop(root, None)
            deleted = active_rag.prune_missing(
                root, workspace, all_paths,
                inventory_path_excluded=lambda rel, absent: self._uncertain_path_excluded_from_inventory(root, rel, absent),
            )
            if deleted:
                with self._stats_lock:
                    self._stats["rag_deleted_files"] = self._stats.get("rag_deleted_files", 0) + deleted
            with self._db_lock, closing(self._connect()) as con:
                if not current_registration(con):
                    return False
                if rag_coverage_unknown:
                    getattr(self, "_rag_inventory_digests", {}).pop(root, None)
                else:
                    if not hasattr(self, "_rag_inventory_digests"):
                        self._rag_inventory_digests = {}
                    self._rag_inventory_digests[root] = (inventory_digest, services_module.time.time())
            staged=self._step_structural_rag_stage(root,workspace,limit=limit)
            if staged is not None:
                return staged
            return advance_phase("files")
        pending_hashes = {str(item["path"]): str(item["content_hash"]) for item in pending}
        # Deterministically well-described declarative files do not need a
        # semantic vector index. Mark them synchronized and remove stale
        # RAG rows from older releases so they cannot pollute future retrieval.
        skipped: list[str] = []
        if self.deterministic is not None and bool(self.cfg.get("skip_rag_for_deterministic_declarative", True)):
            for item in pending:
                rel = str(item["path"])
                needed = bool(self.deterministic.semantic_needed(root, rel))
                if not needed:
                    skipped.append(rel)
        if skipped:
            now = services_module.time.time()
            with self._db_lock, services_module.closing(self._connect()) as con:
                con.execute("BEGIN IMMEDIATE")
                if not current_registration(con):
                    return False
                # Keep the registration snapshot locked through both RAG cleanup
                # and its acknowledgement. Otherwise a re-registration between
                # the guard and remove_paths() can delete rows for the new owner.
                if callable(getattr(active_rag, "remove_paths", None)):
                    active_rag.remove_paths(workspace=workspace, paths=skipped)
                con.executemany(
                    "UPDATE file_refs SET rag_hash=?,updated_at=? WHERE root=? AND path=? AND content_hash=? AND needs_hash=0",
                    [(pending_hashes[rel], now, root, rel, pending_hashes[rel]) for rel in skipped],
                )
                con.commit()
            with self._stats_lock:
                self._stats["rag_skipped_files"] = self._stats.get("rag_skipped_files", 0) + len(skipped)

        skipped_paths = set(skipped)
        needed_items = [p for p in pending if str(p["path"]) not in skipped_paths]
        if not needed_items:
            return True

        paths = [str(p["path"]) for p in needed_items]
        # Only the actual RAG store owns an exact live-byte expectation receipt.
        # Unqualified legacy hashes and injected adapters retain the existing
        # conservative pre-read rather than claiming a new backend guarantee.
        live_binding = isinstance(active_rag, RAGStore) and all(
            re.fullmatch(r"[0-9a-f]{64}", pending_hashes[p]) for p in paths
        )
        index_options: _IndexOptions = {}
        if live_binding:
            index_options["expected_source_sha256"] = {p: pending_hashes[p] for p in paths}

        stale_paths: list[str] = []
        if not live_binding:
            base = services_module.Path(root)
            for rel in paths:
                # Never inspect an outside symlink target during stale detection.
                if services_module.checked_relative_source(root, rel) != "inside_regular_file":
                    continue
                fpath = (base / rel).resolve(strict=False)
                try:
                    if not fpath.is_file():
                        continue
                    expected_h = pending_hashes.get(rel) or ""
                    reader = getattr(getattr(self, "repo_tools", None), "_read_snapshot", None)
                    if callable(reader):
                        disk_hash, _ = reader(fpath)
                    else:
                        disk_hash = hashlib.sha256(fpath.read_bytes()).hexdigest()
                    if disk_hash != expected_h:
                        stale_paths.append(rel)
                except Exception:
                    continue

        if stale_paths:
            if self._invalidate_stale_source_refs(root, stale_paths, pending_hashes, current_registration) is None:
                return False
            stale_set = set(stale_paths)
            paths = [p for p in paths if p not in stale_set]
            if not paths:
                return True
        content_overrides: dict[str, str] = {}
        placeholders = ",".join("?" for _ in paths)
        with self._db_lock, services_module.closing(self._connect()) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "source_index" in tables:
                # A compact lexical projection is intentionally not a
                # normalization of the original bytes. Passing it as a raw
                # override would make the RAG live-source check reject a
                # perfectly current declarative file and requeue lexical forever.
                rows = con.execute(
                    f"SELECT path,content_hash,text FROM source_index WHERE root=? AND path IN ({placeholders}) "
                    "AND text_origin IN ('source','unknown')",
                    (root, *paths),
                ).fetchall()
                content_overrides.update({str(item["path"]): str(item["text"]) for item in rows
                                          if str(item["path"]) not in content_overrides
                                          and str(item["content_hash"]) == pending_hashes.get(str(item["path"]))})
        # Only the surviving requested paths reach RAG, not earlier skipped
        # declarative files or refs already sent back to hashing.
        missing_hashes = list(dict.fromkeys(pending_hashes[p] for p in paths
                                            if p not in content_overrides and pending_hashes.get(p)))
        if missing_hashes and "source_index" in tables:
            cas_map: dict[str, str] = {}
            with self._db_lock, services_module.closing(self._connect()) as con:
                for batch in services_module.sqlite_batches(missing_hashes):
                    value_rows = ",".join("(?)" for _ in batch)
                    cas_map.update(con.execute(
                        f"""WITH requested(content_hash) AS (VALUES {value_rows})
                            SELECT requested.content_hash, source_index.text FROM requested
                            JOIN source_index ON source_index.rowid = (
                                SELECT cached.rowid FROM source_index AS cached
                                WHERE cached.content_hash = requested.content_hash AND cached.text_origin='source' LIMIT 1
                            )""",
                        batch,
                    ))
            for p in paths:
                h = pending_hashes.get(p)
                if p not in content_overrides and h is not None and h in cas_map:
                    content_overrides[p] = cas_map[h]
        if hasattr(self, "ingest_cache") and self.ingest_cache is not None:
            for p in paths:
                cached_hash = pending_hashes.get(p)
                if p not in content_overrides and cached_hash:
                    # A single exact lookup is authoritative; a preceding has()
                    # repeats root resolution and cannot fence cache changes.
                    item = self.ingest_cache.get(p, root=root, content_hash=cached_hash)
                    if item is not None and item.content_hash == cached_hash:
                        content_overrides[p] = item.text
        def reduce_batch() -> None:
            with self._db_lock:
                batch_limits[root] = min(batch_limits.get(root, configured_limit), max(1, limit // 2))
                batch_successes.pop(root, None)

        try:
            result = active_rag.index_paths_step(
                root, workspace=workspace, paths=paths,
                should_yield=self._yield,
                content_overrides=content_overrides or None,
                **index_options,
            )
        except TimeoutError:
            reduce_batch()
            raise
        with self._db_lock, services_module.closing(self._connect()) as con:
            if not current_registration(con):
                return False
        with self._stats_lock:
            self._stats["rag_steps"] += 1
        unconfirmed = unconfirmed_embedding_result(result)
        if result.get("preempted") and (unconfirmed is None or unconfirmed.get("error_code") == "document_embedding_incomplete"):
            reduce_batch()
            return False
        if unconfirmed is not None:
            # Do not publish processed hashes from incomplete or uncertain work.
            incomplete = unconfirmed.get("error_code") == "document_embedding_incomplete"
            raise services_module._NonRetryablePreprocessingError(
                "RAG embedding output was incomplete." if incomplete else
                "RAG embedding outcome is unconfirmed; inspect before resuming.",
                error_code="rag_embedding_incomplete" if incomplete else "rag_outcome_unknown",
            )
        if not result.get("success"):
            message = str(result.get("error", "RAG preprocessing failed"))
            error_code = result.get("error_code")
            error_code = error_code if isinstance(error_code, str) else ""
            gpu_reason = result.get("gpu_admission_reason")
            if (error_code == "gpu_reserved" and isinstance(gpu_reason, str)
                    and gpu_reason.isascii() and gpu_reason.replace("_", "").isalnum()
                    and len(gpu_reason) <= 80):
                message = f"{message} ({gpu_reason})"
            if result.get("retryable") is True:
                # processed_paths can be populated before the RAG publication
                # transaction commits. Keep all hashes pending on failure.
                if (result.get("timed_out") is True or "timeout" in error_code.lower()
                        or (error_code == "gpu_reserved" and result.get("operation_not_started") is True)):
                    reduce_batch()
                # A rejected GPU claim has not sent inference. Recheck short
                # contention sooner than an unavailable dependency.
                default_delay = (
                    10.0 if error_code == "gpu_reserved"
                    and result.get("operation_not_started") is True
                    and gpu_reason in {"gpu_reservation_busy", "gpu_capacity_lease_blocked", "gpu_gate_busy"} else 60.0
                )
                retry_after = result.get("retry_after_seconds", default_delay)
                try:
                    retry_after = float(retry_after)
                except (TypeError, ValueError):
                    retry_after = 60.0
                deferred = services_module._RetryablePreprocessingError(
                    message, retry_after, error_code=error_code,
                )
                if (error_code == "gpu_reserved" and result.get("success") is False
                        and result.get("operation_not_started") is True
                        and row.get("phase") == "rag" and row.get("registered_at") is not None):
                    # Only a confirmed pre-dispatch refusal can yield this
                    # publication checkpoint to a queued content recheck.
                    vars(deferred)["denied_rag_snapshot"] = dict(row)
                raise deferred
            if result.get("retryable") is False:
                failure_details = None
                if error_code in {"nomic_candidate_runtime_failed", "nomic_candidate_measurement_unconfirmed"}:
                    failure_details = {
                        key: result.get(key)
                        for key in ("failure_stage", "failure_type", "failure_code")
                        if result.get(key) is not None
                    }
                raise services_module._NonRetryablePreprocessingError(
                    message, error_code=error_code, failure_details=failure_details,
                )
            error = RuntimeError(message)
            vars(error)["error_code"] = error_code
            raise error
        if result.get("skipped") is True and result.get("reason") == "project phase disabled":
            return advance_phase("files")
        try:
            embedded_chunks = max(0, int(result.get("embedded_chunks", 0)))
            reused_chunks = max(0, int(result.get("reused_chunks", 0)))
        except (TypeError, ValueError):
            embedded_chunks = reused_chunks = 0
        with self._stats_lock:
            self._stats["rag_embedded_chunks"] = self._stats.get("rag_embedded_chunks", 0) + embedded_chunks
            self._stats["rag_reused_chunks"] = self._stats.get("rag_reused_chunks", 0) + reused_chunks
        requested_paths = set(paths)
        processed_paths = result.get("processed_paths", [])
        if (not isinstance(processed_paths, list)
                or any(type(path) is not str or path not in requested_paths for path in processed_paths)):
            raise services_module._NonRetryablePreprocessingError(
                "RAG returned invalid publication receipts; inspect before resuming.",
                error_code="rag_outcome_unknown",
            )
        processed = set(processed_paths)
        inventory_stale: set[str] = set()
        if live_binding:
            actual = result.get("processed_source_sha256")
            stale_receipt = result.get("inventory_stale_paths")
            if (len(processed) != len(processed_paths)
                    or not isinstance(actual, dict) or set(actual) != processed
                    or any(actual[path] != pending_hashes[path] for path in processed)
                    or not isinstance(stale_receipt, list)
                    or any(type(path) is not str or path not in requested_paths for path in stale_receipt)
                    or len(set(stale_receipt)) != len(stale_receipt)
                    or processed.intersection(stale_receipt)):
                raise services_module._NonRetryablePreprocessingError(
                    "RAG returned unverified inventory source receipts; inspect before resuming.",
                    error_code="rag_outcome_unknown",
                )
            inventory_stale = set(stale_receipt)
        if isinstance(getattr(active_rag,"_managed_structural_identity",None),dict) and processed:
            actual=result.get("processed_source_sha256")
            recorded={}
            ordered=sorted(processed)
            if isinstance(actual, dict) and set(actual) == processed:
                if not _supports_structural_receipts(active_rag):
                    raise AttributeError("Managed structural store requires structural_source_receipts")
                for offset in range(0, len(ordered), 512):
                    recorded.update(active_rag.structural_source_receipts(
                        root, workspace=workspace, paths=ordered[offset:offset+512],
                    ))
            if (not isinstance(actual,dict) or set(actual)!=processed
                    or any(actual[path]!=pending_hashes.get(path) for path in processed) or recorded!=actual):
                # Never acknowledge expected inventory hashes from a different
                # or incomplete structural source publication.
                self._set_project(root,phase="inventory",status="queued",force_refresh=1,next_check_at=0)
                return True
        read_uncertain_paths = result.get("read_uncertain_paths", [])
        if (
            not isinstance(read_uncertain_paths, list)
            or any(type(path) is not str or path not in pending_hashes for path in read_uncertain_paths)
        ):
            raise RuntimeError("RAG uncertain-path result returned an invalid result")
        if processed.intersection(read_uncertain_paths) or not inventory_stale.issubset(read_uncertain_paths):
            raise RuntimeError("RAG path cannot be both processed and read-uncertain, or stale without uncertainty")
        policy_deleted_paths = result.get("policy_deleted_paths", [])
        if (
            not isinstance(policy_deleted_paths, list)
            or any(type(path) is not str or path not in pending_hashes for path in policy_deleted_paths)
        ):
            raise RuntimeError("RAG policy-deleted path result returned an invalid result")
        processed.update(policy_deleted_paths)
        if processed.intersection(inventory_stale):
            raise RuntimeError("RAG stale inventory path cannot be policy-deleted")
        # A watcher event can leave a deleted file_ref behind after the file has
        # disappeared. RAG intentionally ignores missing paths, so without this
        # cleanup the same pending path is selected forever and the phase spins.
        missing = []
        uncertain = set(read_uncertain_paths)
        relexical = []
        lexical_requeue: list[str] = []
        for rel in paths:
            classification = services_module.checked_relative_source(root, rel)
            if classification in ("missing", "escaped", "directory"):
                missing.append(rel)
            elif classification == "inaccessible":
                uncertain.add(rel)
            elif rel in uncertain and rel not in inventory_stale:
                relexical.append(rel)
        remaining = result.get("remaining_changed_paths", [])
        if (not isinstance(remaining, list)
                or any(type(path) is not str or path not in requested_paths for path in remaining)
                or processed.intersection(remaining) or inventory_stale.intersection(remaining)
                or requested_paths - processed - uncertain - set(missing) - set(remaining)):
            # A successful envelope without a receipt for a requested path
            # cannot advance the phase or safely replay possibly published work.
            raise services_module._NonRetryablePreprocessingError(
                "RAG did not account for every requested path; inspect before resuming.",
                error_code="rag_outcome_unknown",
            )
        if inventory_stale:
            if self._invalidate_stale_source_refs(
                root, sorted(inventory_stale), pending_hashes, current_registration,
            ) is None:
                return False
        other_uncertain = uncertain - set(relexical) - inventory_stale
        if other_uncertain:
            with self._db_lock, services_module.closing(self._connect()) as con:
                con.execute("BEGIN IMMEDIATE")
                if not current_registration(con):
                    return False
                con.executemany(
                    "UPDATE file_refs SET needs_hash=1,rag_hash=NULL WHERE root=? AND path=? AND content_hash=?",
                    [(root, rel, pending_hashes[rel]) for rel in sorted(other_uncertain)],
                )
                con.commit()
        if relexical:
            base = services_module.Path(root)
            for rel in relexical:
                ingest_cache = getattr(self, "ingest_cache", None)
                if ingest_cache is not None:
                    ingest_cache.invalidate(rel, root=root)
                invalidate_snapshot = getattr(getattr(self, "repo_tools", None), "invalidate_snapshot", None)
                if callable(invalidate_snapshot):
                    invalidate_snapshot((base / rel).resolve(strict=False))
            with self._db_lock, services_module.closing(self._connect()) as con:
                with services_module.write_transaction(
                    con, max_duration_seconds=5.0, rollback_label="RAG uncertain lexical cache invalidation",
                ):
                    if not current_registration(con):
                        return False
                    current = {
                        str(item["path"]): (str(item["content_hash"]), int(item["needs_hash"]))
                        for item in con.execute(
                            f"SELECT path,content_hash,needs_hash FROM file_refs WHERE root=? AND path IN ({','.join('?' for _ in relexical)})",
                            (root, *relexical),
                        )
                    }
                    accepted = [rel for rel in relexical if current.get(rel) == (pending_hashes[rel], 0)]
                    if accepted:
                        lexical_requeue = accepted
                        placeholders = ",".join("?" for _ in accepted)
                        con.executemany(
                            "DELETE FROM source_index WHERE root=? AND path=? AND content_hash=?",
                            [(root, rel, pending_hashes[rel]) for rel in accepted],
                        )
                        self._delete_fts_rows(
                            con, f"root=? AND path IN ({placeholders}) AND NOT EXISTS ("
                            "SELECT 1 FROM source_index s WHERE s.root=published.root AND s.path=published.path)",
                            (root, *accepted),
                        )
                con.commit()
        if missing:
            existence = {rel: services_module.checked_relative_source(root, rel) for rel in missing}
            absent = [rel for rel in missing if existence[rel] == "missing"]
            invalidated = {rel: existence[rel] for rel in missing if existence[rel] in ("escaped", "directory")}
            if absent or invalidated:
                # Delete only through the transaction that rechecks both the
                # source classification and stored publication identity.
                with self._db_lock, services_module.closing(self._connect()) as con:
                    if not current_registration(con):
                        return False
                deletion = active_rag.index_paths_step(
                    root, workspace=workspace, paths=[], deleted_paths=absent,
                    _invalidated_sources=invalidated, should_yield=self._yield,
                )
                if deletion.get("success") is not True:
                    if deletion.get("error_code") == "deleted_path_changed_before_publish":
                        with self._db_lock, services_module.closing(self._connect()) as con:
                            con.execute("BEGIN IMMEDIATE")
                            if not current_registration(con):
                                return False
                            con.executemany(
                                "UPDATE file_refs SET needs_hash=1,rag_hash=NULL "
                                "WHERE root=? AND path=? AND content_hash=? AND needs_hash=0",
                                [(root, rel, pending_hashes[rel]) for rel in [*absent, *invalidated]],
                            )
                            con.commit()
                    if deletion.get("retryable") is True:
                        return False
                    raise services_module._NonRetryablePreprocessingError(
                        "RAG missing-path deletion could not be confirmed.",
                        error_code="rag_deletion_unconfirmed",
                    )
                if deletion.get("skipped") or deletion.get("preempted"):
                    return False
            existence = {rel: services_module.checked_relative_source(root, rel) for rel in missing}
            if not self._reconcile_missing_reference_rows(
                root=root, missing=missing, existence=existence, pending_hashes=pending_hashes,
                current_registration=current_registration,
            ):
                return False
        if processed:
            now = services_module.time.time()
            with self._db_lock, services_module.closing(self._connect()) as con:
                con.execute("BEGIN IMMEDIATE")
                if not current_registration(con):
                    return False
                accepted_count = con.executemany(
                    "UPDATE file_refs SET rag_hash=?,updated_at=? WHERE root=? AND path=? AND content_hash=? AND needs_hash=0",
                    [(pending_hashes[rel], now, root, rel, pending_hashes[rel]) for rel in processed if rel in pending_hashes],
                ).rowcount
                con.commit()
            # Inventory may have advanced while RAG published the previous version.
            # Only matching references count toward current preprocessing progress.
            if accepted_count > 0:
                self._record_progress(root, accepted_count)
            # Recover gradually after contention subsides, while keeping each
            # step preemptible and avoiding oscillation on a single success.
            with self._db_lock:
                if root in batch_limits and batch_limits[root] < configured_limit:
                    successes = batch_successes.get(root, 0) + 1
                    if successes >= 4:
                        batch_limits[root] = min(configured_limit, batch_limits[root] * 2)
                        batch_successes.pop(root, None)
                    else:
                        batch_successes[root] = successes
        if lexical_requeue:
            return advance_phase("lexical")
        return True

