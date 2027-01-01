from __future__ import annotations

import hashlib
import sqlite3
import stat
from typing import Any, Callable

from .preprocess_indexes import _external_index_enabled
from .preprocess_state import PreprocessState
from .business_search_revision import delete_superseded_business_pages


_LexicalRead = tuple[str, str, str | None, str, str, tuple[int, ...] | None]

_SNAPSHOT_GUARD = (
    "root=? AND registered_at=? AND workspace=? AND generation=? AND phase=? "
    "AND inventory_completed_generation=?"
)


def _snapshot_args(row: dict[str, Any], *, phase: str | None = None) -> tuple[object, ...]:
    """Bind the project and completed inventory, independently of queued requests."""
    return (row["root"], row["registered_at"], row["workspace"], row["generation"],
            row["phase"] if phase is None else phase, row["inventory_completed_generation"])


class PreprocessPhaseMixin(PreprocessState):
    def _invalidate_stale_source_refs(
        self, root: str, stale_paths: list[str], pending_hashes: dict[str, str],
        current_registration: Callable[[sqlite3.Connection], bool] | None = None,
    ) -> list[str] | None:
        """Rehash matching refs, returning None if the registration was replaced."""
        from . import preprocess as services_module
        accepted: list[str] = []
        write_batch_size = services_module._MISSING_REF_WRITE_BATCH_SIZE
        for offset in range(0, len(stale_paths), write_batch_size):
            stale_batch = stale_paths[offset:offset + write_batch_size]
            with self._db_lock, services_module.closing(self._connect()) as con:
                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                has_fts = "source_fts" in tables
                has_index = "source_index" in tables
                with services_module.write_transaction(con, max_duration_seconds=5.0, rollback_label="preprocessor stale unwatched refs"):
                    if current_registration is not None and not current_registration(con):
                        return None
                    stale_fts_paths: list[str] = []
                    for rel in stale_batch:
                        expected_hash = pending_hashes[rel]
                        changed = con.execute(
                            "UPDATE file_refs SET needs_hash=1, rag_hash=NULL "
                            "WHERE root=? AND path=? AND content_hash=? AND needs_hash=0",
                            (root, rel, expected_hash),
                        ).rowcount
                        # A newer source generation is never invalidated by an
                        # older index batch, including the FTS view of that path.
                        if changed:
                            accepted.append(rel)
                            if has_index:
                                con.execute(
                                    "DELETE FROM source_index WHERE root=? AND path=? AND content_hash=?",
                                    (root, rel, expected_hash),
                                )
                            if has_fts:
                                stale_fts_paths.append(rel)
                    if stale_fts_paths:
                        placeholders = ",".join("?" for _ in stale_fts_paths)
                        delete_filter = f"root=? AND path IN ({placeholders})"
                        if has_index:
                            delete_filter += (
                                " AND NOT EXISTS (SELECT 1 FROM source_index s "
                                "WHERE s.root=published.root AND s.path=published.path)"
                            )
                        self._delete_fts_rows(con, delete_filter, (root, *stale_fts_paths))

        return accepted

    def _requeue_missing_source(self, project_identity: tuple[Any, ...]) -> bool:
        """Abort an unpublishable snapshot only for the same registration and phase."""
        from . import preprocess as services_module
        root = str(project_identity[0])

        def reconcile_missing(con: sqlite3.Connection) -> bool:
            changed = con.execute(
                # A pending watcher request already covers the missing path.
                # On a first scan the scheduler owns that redirect. A completed
                # snapshot normally keeps publishing, so abort it here.
                "UPDATE projects SET inventory_request_generation="
                "MAX(inventory_request_generation,inventory_completed_generation+1),"
                "phase='inventory',status='queued',retry_after=0,next_check_at=0,"
                "last_error='source_path_missing',updated_at=? WHERE "
                + _SNAPSHOT_GUARD + " AND paused=0 "
                "AND (inventory_completed_generation>0 OR inventory_request_generation<=inventory_completed_generation)",
                (services_module.time.time(), *project_identity),
            ).rowcount == 1
            if changed:
                con.execute("DELETE FROM external_index_state WHERE root=?", (root,))
            return changed

        if self._write_retry(reconcile_missing, actor_priority=0):
            with self._dirty_lock:
                self._watch_revisions[root] = self._watch_revisions.get(root, 0) + 1
            self._invalidate_status_cache()
            self._wake_all()
            return True
        return False

    def _step_hash(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        limit = max(1, int(self.cfg.get("hash_files_per_step", 256)))
        with self._hash_git_maps_lock:
            if not hasattr(self, "_hash_scan_cursors"):
                self._hash_scan_cursors: dict[str, str] = {}
            cursor = self._hash_scan_cursors.get(root)
        with self._db_lock, services_module.closing(self._connect()) as con:
            selected = con.execute(
                f"""SELECT f.path,f.content_hash,f.size,f.mtime_ns,f.rag_hash,f.card_key,
                          f.generation,f.updated_at,p.registered_at,p.workspace,
                          p.generation AS project_generation,p.phase AS project_phase,
                          p.inventory_request_generation,p.inventory_completed_generation
                   FROM projects p LEFT JOIN file_refs f ON f.root=p.root AND f.needs_hash=1
                     {"AND f.path>?" if cursor is not None else ""}
                   WHERE p.root=? ORDER BY f.path LIMIT ?""",
                ((cursor, root, limit) if cursor is not None else (root, limit)),
            ).fetchall()
        if not selected:
            return False
        project = selected[0]
        if (row.get("registered_at") is not None and row["registered_at"] != project["registered_at"]
                or row.get("phase") == "hash" and project["project_phase"] != "hash"
                or project["inventory_completed_generation"] <= 0
                and project["inventory_request_generation"] > project["inventory_completed_generation"]):
            return False
        # A first inventory request can arrive while the pool is hashing.
        # Apply the same rule as selection when publishing or advancing phase.
        project_guard = _SNAPSHOT_GUARD + (
            " AND (inventory_completed_generation>0 OR inventory_request_generation<=inventory_completed_generation)"
        )
        project_identity = (root, project["registered_at"], project["workspace"],
                            project["project_generation"], project["project_phase"],
                            project["inventory_completed_generation"])
        hash_key = (root, int(project["project_generation"]))
        pending = selected if project["path"] is not None else []
        if not pending:
            if cursor is not None:
                # Wrap once before deciding whether the hash phase is complete.
                with self._hash_git_maps_lock:
                    self._hash_scan_cursors.pop(root, None)
                return True
            # The last hash checkpoint cannot advance a newer registration or
            # skip work queued by an editor between selection and publication.
            advanced = self._write_retry(lambda con: con.execute(
                "UPDATE projects SET phase='code_index',updated_at=? WHERE " + project_guard
                + " AND NOT EXISTS (SELECT 1 FROM file_refs WHERE root=? AND needs_hash=1)",
                (services_module.time.time(), *project_identity, root),
            ).rowcount)
            if advanced:
                with self._hash_git_maps_lock:
                    self._hash_git_maps.pop(hash_key, None)
                self._invalidate_status_cache()
            return bool(advanced)
        base = services_module.Path(root)
        def _hash_one(item: sqlite3.Row) -> tuple[str, str, bool]:
            rel = str(item["path"])
            path = (base / rel).resolve(strict=False)
            unstable = False
            try:
                path.relative_to(base)
                for attempt in range(2):
                    before = path.stat()
                    if not stat.S_ISREG(before.st_mode):
                        raise FileNotFoundError("inventory entry no longer names a regular file")
                    invalidate = getattr(self.repo_tools, "invalidate_snapshot", None)
                    if callable(invalidate):
                        invalidate(path)
                    digest = self.repo_tools._hash_file_only(path)
                    after = path.stat()
                    if (services_module.os.path.samestat(before, after)
                            and (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                            == (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
                        break
                    if attempt == 1:
                        unstable = True
            except OSError as exc:
                raise services_module._RetryablePreprocessingError(
                    f"Source hash unavailable for {rel}: {type(exc).__name__}",
                    retry_after_seconds=30, error_code="source_hash_unavailable",
                ) from exc
            if not digest:
                raise services_module._RetryablePreprocessingError(
                    f"Source hash unavailable for {rel}", retry_after_seconds=30,
                    error_code="source_hash_unavailable",
                )
            if unstable:
                raise services_module._RetryablePreprocessingError(
                    f"Source kept changing during preprocessing hash: {rel}",
                    retry_after_seconds=30, error_code="source_hash_unstable",
                )
            old_hash = str(item["content_hash"] or "")
            same = bool(digest and digest == old_hash)
            return rel, digest, same

        def _hash_safely(item: sqlite3.Row) -> tuple[str, str, bool] | Exception:
            try:
                return _hash_one(item)
            except services_module._RetryablePreprocessingError as exc:
                return exc

        # A CPU-only index admission reserves one worker for this micro-step.
        index_step = getattr(self, "_cpu_index_step", None)
        try:
            if getattr(index_step, "owner", None):
                results = list(map(_hash_safely, pending))
            else:
                results = list(self._hash_pool().map(_hash_safely, pending))
            # Publish readable files even when another file in the batch fails.
            # Once no readable files remain, use the existing retry/reinventory path.
            pairs = [(item, result) for item, result in zip(pending, results, strict=True)
                     if not isinstance(result, Exception)]
            # A missing snapshot member takes precedence over unrelated read
            # errors. Publish any usable hashes before requesting a fresh scan.
            missing_source = next((
                result for result in results if isinstance(result, Exception)
                and isinstance(result.__cause__, (FileNotFoundError, NotADirectoryError, IsADirectoryError))
            ), None)
            last_path = str(pending[-1]["path"])
            if not pairs and missing_source is not None:
                raise missing_source
            if not pairs:
                # Skip a wholly unreadable batch only when later pending paths
                # exist. At the end, surface the error and use normal backoff.
                with self._db_lock, services_module.closing(self._connect()) as con:
                    later = con.execute(
                        "SELECT 1 FROM file_refs WHERE root=? AND needs_hash=1 AND path>? LIMIT 1",
                        (root, last_path),
                    ).fetchone()
                with self._hash_git_maps_lock:
                    if later is not None:
                        self._hash_scan_cursors[root] = last_path
                    else:
                        self._hash_scan_cursors.pop(root, None)
                if later is not None:
                    return True
                raise next(result for result in results if isinstance(result, Exception))
            pending, hashed_results = map(list, zip(*pairs, strict=True))
        except services_module._RetryablePreprocessingError as exc:
            if isinstance(exc.__cause__, (FileNotFoundError, NotADirectoryError, IsADirectoryError)):
                with self._hash_git_maps_lock:
                    self._hash_scan_cursors.pop(root, None)
                self._requeue_missing_source(project_identity)
                return False
            raise
        now = services_module.time.time()
        accepted = []
        changed_hashes: dict[str, str] = {}
        with self._db_lock, services_module.closing(self._connect()) as con:
            for item, result in zip(pending, hashed_results, strict=True):
                rel, digest, same = result
                # The editor fast path can publish a newer ref and lexical row
                # while this worker is hashing. Match the exact observed ref
                # and root registration/generation in the same writer turn.
                updated = con.execute(
                    """UPDATE file_refs SET content_hash=?,needs_hash=0,
                           card_key=CASE WHEN ? THEN card_key ELSE NULL END,updated_at=?
                       WHERE root=? AND path=? AND needs_hash=1 AND content_hash=?
                         AND size=? AND mtime_ns=? AND generation=? AND updated_at=?
                         AND rag_hash IS ? AND card_key IS ?
                         AND EXISTS (SELECT 1 FROM projects WHERE """ + project_guard + ")",
                    (digest, int(same), now, root, rel, item["content_hash"],
                     item["size"], item["mtime_ns"], item["generation"], item["updated_at"],
                     item["rag_hash"], item["card_key"], *project_identity),
                ).rowcount
                if updated:
                    accepted.append(result)
                    if digest and not same and item["content_hash"]:
                        changed_hashes[rel] = digest
            delete_superseded_business_pages(con, root, changed_hashes)
            batch_paths = [rel for rel, digest, _ in accepted if digest]
            if batch_paths:
                for batch in services_module.sqlite_batches(batch_paths):
                    placeholders = ",".join("?" for _ in batch)
                    # Check the indexed paths before scanning the FTS table.
                    stale = con.execute(
                        f"""SELECT s.path FROM source_index s JOIN file_refs f
                              ON f.root=s.root AND f.path=s.path
                            WHERE s.root=? AND s.path IN ({placeholders})
                              AND s.content_hash<>f.content_hash""",
                        (root, *batch),
                    ).fetchall()
                    if stale:
                        stale_placeholders = ",".join("?" for _ in stale)
                        stale_params = (root, *(row["path"] for row in stale))
                        self._delete_fts_rows(
                            con, f"root=? AND path IN ({stale_placeholders})",
                            stale_params,
                        )
                        con.execute(
                            f"DELETE FROM source_index WHERE root=? AND path IN ({stale_placeholders})",
                            stale_params,
                        )
                    self._link_cached_file_cards(con, root, batch)
                    self._link_cached_source_text(con, root, now, batch)
                    self._link_missing_fts_rows(con, root, batch)
            # Do not mark RAG complete from another worktree. Each worktree has a
            # separate path namespace, so it still needs its own chunk rows. The
            # RAG step reuses global content-hash embeddings without re-embedding.
            con.commit()
        if missing_source is None and (cursor is not None or len(pairs) != len(results)):
            with self._hash_git_maps_lock:
                self._hash_scan_cursors[root] = last_path
        if hasattr(self, "ingest_cache") and self.ingest_cache is not None:
            for rel, digest, same in accepted:
                if not same:
                    self.ingest_cache.invalidate(rel, root=root)
                    inv = getattr(self.repo_tools, "invalidate_snapshot", None)
                    if callable(inv):
                        inv((base / rel).resolve(strict=False))
        if accepted:
            with self._stats_lock:
                self._stats["hashed_files"] = self._stats.get("hashed_files", 0) + len(accepted)
            self._record_progress(root, len(accepted))
        if missing_source is not None:
            with self._hash_git_maps_lock:
                self._hash_scan_cursors.pop(root, None)
            self._requeue_missing_source(project_identity)
        # Report committed file progress even if the next phase is inventory.
        return bool(accepted)

    def _step_lexical(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        limit = max(1, int(self.cfg.get("lexical_files_per_step", 128)))
        pending = self._find_lexical_pending(root, limit)
        if not pending:
            # Defensive recovery for interrupted state: lexical indexing
            # must never spin on files whose content hash has not been reconciled.
            # Return to the checkpointed hash phase instead of indexing uncertain
            # bytes or advancing to semantic cards with an empty/stale hash.
            with self._db_lock, services_module.closing(self._connect()) as con:
                unhashed = int(con.execute(
                    "SELECT COUNT(*) FROM file_refs WHERE root=? AND (needs_hash=1 OR content_hash='')",
                    (root,),
                ).fetchone()[0])
            if unhashed:
                self._set_project(root, phase="hash")
                return True
            self._set_project(root, phase="rag")
            return True
        base = services_module.Path(root)
        from .preprocess_ingest import SinglePassIngestCache

        def _lex_one(item: services_module.sqlite3.Row) -> _LexicalRead | None:
            rel = str(item["path"])
            path = (base / rel).resolve(strict=False)
            path.relative_to(base)
            try:
                if hasattr(self, "ingest_cache") and self.ingest_cache is not None:
                    ingested = self.ingest_cache.get_or_ingest(
                        base, rel, self.repo_tools, parse_ast=False, expected_hash=str(item["content_hash"])
                    )
                    file_hash, text = ingested.content_hash, ingested.text
                    signature = getattr(ingested, "source_signature", None)
                else:
                    signature = SinglePassIngestCache._source_signature(base, rel, self.repo_tools)
                    reader = getattr(getattr(self, "repo_tools", None), "_read_snapshot", None)
                    if callable(reader):
                        file_hash, lines = reader(path)
                        text = "\n".join(lines)
                    else:
                        raw = path.read_bytes()
                        file_hash = hashlib.sha256(raw).hexdigest()
                        text = raw.decode("utf-8", errors="replace")
            except (FileNotFoundError, NotADirectoryError):
                # The file may disappear after inventory or the earlier stale-ref
                # cleanup. Drop that ref and let the rest of this batch proceed.
                return None
            except (PermissionError, IsADirectoryError):
                # Windows may report a directory as access denied. Preserve
                # genuine read failures, but rehash changed membership.
                if stat.S_ISREG(path.stat().st_mode):
                    raise
                return rel, str(item["content_hash"]), None, "", "source", None
            text_origin = "source"
            if (file_hash == str(item["content_hash"]) and self.deterministic is not None
                    and bool(self.cfg.get("compact_lexical_for_deterministic_declarative", True))):
                try:
                    from .deterministic import DeterministicEngine
                    max_chars = int(self.cfg.get("deterministic_lexical_max_chars", 12000))
                    if type(self.deterministic) is DeterministicEngine:
                        compact = self.deterministic.lexical_projection(root, rel, max_chars, expected_hash=file_hash)
                    else:
                        compact = self.deterministic.lexical_projection(root, rel, max_chars)
                    if compact is not None:
                        text = compact
                        text_origin = "projection"
                except FileNotFoundError:
                    return None
                except services_module.sqlite3.Error as exc:
                    services_module.logger.warning("Deterministic lexical projection unavailable (%s)", type(exc).__name__)
            return rel, str(item["content_hash"]), str(file_hash), text, text_origin, signature

        # A CPU-index lease admits one thread. Do not fan out this batch to
        # the shared worker pool while that lease is held.
        if getattr(getattr(self, "_cpu_index_step", None), "owner", None):
            batch_results = list(map(_lex_one, pending))
        else:
            batch_results = list(self._cpu_pool.map(_lex_one, pending))
        if any(result is None for result in batch_results):
            self._prune_missing_file_refs(root)
        lex_results = [result for result in batch_results if result is not None]
        if not lex_results:
            return True

        now = services_module.time.time()
        indexed_count = 0

        def _write_lexical_batch(batch: list[_LexicalRead]) -> int:
            # Pool completion and projections may lag the read. Validate outside
            # the writer lock, also on split retries and expected-hash cache hits.
            stale = set()
            missing = False
            for rel, expected, digest, _, _, signature in batch:
                if digest != expected:
                    continue
                current_signature = SinglePassIngestCache._source_signature(base, rel, self.repo_tools)
                if signature is not None and signature == current_signature:
                    continue
                try:
                    path = (base / rel).resolve(strict=True)
                    path.relative_to(base)
                    if signature is not None or not stat.S_ISREG(path.stat().st_mode):
                        stale.add(rel)
                    else:
                        # Some filesystems lack a reliable change timestamp.
                        reader = getattr(self.repo_tools, "_read_snapshot", None)
                        actual = reader(path, force=True)[0] if callable(reader) else hashlib.sha256(path.read_bytes()).hexdigest()
                        if actual != expected:
                            stale.add(rel)
                except (FileNotFoundError, NotADirectoryError):
                    missing = True
                    stale.add(rel)
            if missing:
                self._prune_missing_file_refs(root)
            try:
                with self._db_lock, services_module.closing(self._connect()) as con:
                    with services_module.write_transaction(con, max_duration_seconds=5.0, rollback_label="preprocessor lexical index"):
                        placeholders = ",".join("?" for _ in batch)
                        current = {str(item["path"]): (str(item["content_hash"]), int(item["needs_hash"]))
                                   for item in con.execute(
                                       f"SELECT path,content_hash,needs_hash FROM file_refs WHERE root=? AND path IN ({placeholders})",
                                       (root, *(item[0] for item in batch)),
                                   )}
                        # Recheck each bounded batch because the watcher may have
                        # changed file identity while the CPU pool read its bytes.
                        accepted = []
                        for rel, expected_hash, file_hash, text, text_origin, _ in batch:
                            if current.get(rel) != (expected_hash, 0):
                                continue
                            if rel in stale or file_hash != expected_hash:
                                if hasattr(self, "ingest_cache") and self.ingest_cache is not None:
                                    self.ingest_cache.invalidate(rel, root=root)
                                inv = getattr(self.repo_tools, "invalidate_snapshot", None)
                                if callable(inv):
                                    inv((base / rel).resolve(strict=False))
                                con.execute("UPDATE file_refs SET needs_hash=1 WHERE root=? AND path=? AND content_hash=? AND needs_hash=0",
                                            (root, rel, expected_hash))
                                continue
                            accepted.append((rel, expected_hash, text, text_origin))
                        if accepted:
                            accepted_paths = [rel for rel, _, _, _ in accepted]
                            accepted_placeholders = ",".join("?" for _ in accepted_paths)
                            # Project-specific projections cannot seed content shared by other roots.
                            con.executemany(
                                "INSERT OR IGNORE INTO content_lexical(content_hash,text,updated_at) VALUES(?,?,?)",
                                [(chash, text, now) for _, chash, text, origin in accepted if origin == "source"],
                            )
                            con.executemany(
                                """INSERT OR REPLACE INTO source_index(root,path,content_hash,text,updated_at,text_origin)
                                   VALUES(?,?,?,?,?,?)""",
                                [(root, rel, chash, text, now, origin) for rel, chash, text, origin in accepted],
                            )
                            self._delete_fts_rows(
                                con, f"root=? AND path IN ({accepted_placeholders})",
                                (root, *accepted_paths),
                            )
                            # Include paths so filename and module searches narrow candidates.
                            self._insert_fts_rows(
                                con,
                                [(root, rel, rel + "\n" + text) for rel, _, text, _ in accepted],
                            )
                return len(accepted)
            except TimeoutError as exc:
                if not str(exc).startswith("SQLite write transaction exceeded its duration budget ") or len(batch) < 2:
                    raise
                midpoint = len(batch) // 2
                return _write_lexical_batch(batch[:midpoint]) + _write_lexical_batch(batch[midpoint:])

        for offset in range(0, len(lex_results), services_module._LEXICAL_WRITE_BATCH_SIZE):
            batch = lex_results[offset:offset + services_module._LEXICAL_WRITE_BATCH_SIZE]
            indexed_count += _write_lexical_batch(batch)
        with self._stats_lock:
            self._stats["lexical_files"] = self._stats.get("lexical_files", 0) + indexed_count
        self._record_progress(root, indexed_count)
        return True

    def _deterministic_pending_readonly(self, root: str, limit: int) -> list[tuple[str, str]] | None:
        """Select only the pending page from the exact two owned databases.

        Custom stores and uncertain file identities retain the normal separate
        reads. No cross-database writes or retained snapshot are permitted.
        """
        from . import preprocess as services_module
        from .deterministic import DeterministicEngine

        if type(self.deterministic) is not DeterministicEngine:
            return None
        try:
            state = self.state_dir.resolve(strict=True)

            def owned_identity(path: Any, name: str) -> tuple[Any, tuple[int, int]]:
                canonical = path.resolve(strict=True)
                observed = path.stat(follow_symlinks=False)
                if (canonical != state / name or not stat.S_ISREG(observed.st_mode)
                        or getattr(observed, "st_file_attributes", 0) & 0x400
                        or not observed.st_ino or observed.st_nlink != 1):
                    raise ValueError("unverified deterministic selection database")
                return canonical, (int(observed.st_dev), int(observed.st_ino))

            source_path, source_identity = owned_identity(self.db_path, "preprocess.sqlite3")
            target_path, target_identity = owned_identity(self.deterministic.db_path, "deterministic.sqlite3")
            if source_identity == target_identity:
                return None
            with services_module.closing(services_module.connect_sqlite(
                source_path, read_only=True, wal=False,
                timeout_seconds=min(5.0, self._sqlite_busy_seconds),
            )) as con:
                if con.execute("PRAGMA query_only").fetchone()[0] != 1:
                    return None
                con.execute("ATTACH DATABASE ? AS det", (target_path.as_uri() + "?mode=ro",))
                pending = con.execute(
                    """SELECT f.path,f.content_hash FROM main.file_refs f
                       LEFT JOIN det.files d ON d.root=f.root AND d.path=f.path
                       WHERE f.root=? AND f.needs_hash=0 AND f.content_hash<>''
                         AND d.content_hash IS NOT f.content_hash
                       ORDER BY f.path LIMIT ?""",
                    (root, limit),
                ).fetchall()
            if (owned_identity(self.db_path, "preprocess.sqlite3") != (source_path, source_identity)
                    or owned_identity(self.deterministic.db_path, "deterministic.sqlite3") != (target_path, target_identity)):
                return None
            return [(str(path), str(content_hash)) for path, content_hash in pending]
        except (OSError, RuntimeError, TypeError, ValueError, AttributeError, sqlite3.Error):
            return None

    def _step_deterministic(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        if self.deterministic is None:
            self._set_project(root, phase="lexical")
            return True
        limit = max(1, int(self.cfg.get("deterministic_files_per_step", 256)))
        generation_key = (root, int(row.get("generation", 0) or 0))
        inventory_key = (*generation_key, int(row.get("inventory_completed_generation", 0) or 0))
        if inventory_key not in self._missing_refs_checked_generations:
            self._prune_missing_file_refs(root)
            self._missing_refs_checked_generations.add(inventory_key)
            self._missing_refs_checked_generations = self._bound_generation_set(self._missing_refs_checked_generations)
        def eligible_refs() -> list[tuple[str, str]]:
            with self._db_lock, services_module.closing(self._connect()) as con:
                return [(str(r["path"]), str(r["content_hash"])) for r in con.execute(
                    "SELECT path,content_hash FROM file_refs WHERE root=? AND needs_hash=0 AND content_hash<>'' ORDER BY path", (root,)
                ).fetchall()]

        refs = None
        pruned_generations: set[tuple[str, int, int]] = getattr(
            self, "_deterministic_pruned_generations", set(),
        )
        if inventory_key not in pruned_generations:
            refs = eligible_refs()
            self.deterministic.prune(root, [p for p, _ in refs])
            pruned_generations.add(inventory_key)
            self._deterministic_pruned_generations = self._bound_generation_set(pruned_generations)
        pending = self._deterministic_pending_readonly(root, limit)
        if pending is None:
            # Keep the existing behavior for injected/unsupported stores or
            # an unavailable exact readonly view, including its retry semantics.
            if refs is None:
                refs = eligible_refs()
            try:
                with services_module.closing(self.deterministic._connect()) as det_con:
                    existing = dict(det_con.execute("SELECT path, content_hash FROM files WHERE root=?", (root,)).fetchall())
            except Exception:
                existing = {}
            pending = [(p, h) for p, h in refs if existing.get(p) != h][:limit]
        if not pending:
            try:
                manifest_result = self.deterministic.refresh_manifests(root)
                if isinstance(manifest_result, dict) and manifest_result.get("success") is False:
                    reason = manifest_result.get("reason")
                    if reason not in ("manifest_source_unverified", "manifest_state_changed"):
                        reason = "manifest_refresh_incomplete"
                    services_module.logger.warning("Deterministic manifest refresh incomplete (%s)", reason)
            except Exception as index_exc:
                services_module.logger.warning("Deterministic manifest refresh failed (%s)", type(index_exc).__name__)
            try:
                self.deterministic.precompute_test_mappings(root)
            except Exception as index_exc:
                services_module.logger.warning("Deterministic test-map refresh failed (%s)", type(index_exc).__name__)
            try:
                self.deterministic.find_hotspots(root, days=30, limit=20)
            except Exception as index_exc:
                services_module.logger.warning("Deterministic hotspot refresh failed (%s)", type(index_exc).__name__)
            if hasattr(self.deterministic, "get_centrality_ranks"):
                try:
                    ranks = self.deterministic.get_centrality_ranks(root)
                    if ranks:
                        with self._db_lock, services_module.closing(self._connect()) as con:
                            con.executemany(
                                "UPDATE file_refs SET centrality_score=? WHERE root=? AND path=?",
                                [(score, root, p) for p, score in ranks.items()],
                            )
                            con.commit()
                except Exception as exc:
                    services_module.logger.debug("Centrality calculation failed: %s", exc)
            if hasattr(self.deterministic, "precompute_dead_code"):
                try:
                    self.deterministic.precompute_dead_code(root)
                except Exception as exc:
                    services_module.logger.debug("Dead code precompute failed: %s", exc)
            self._set_project(root, phase="lexical")
            return True

        update_batch = getattr(self.deterministic, "update_files_batch", None)
        pending_hashes = dict(pending)
        stale_paths: set[str] = set()

        def requeue_stale() -> bool:
            if not stale_paths:
                return False
            accepted = self._invalidate_stale_source_refs(root, sorted(stale_paths), pending_hashes)
            if not accepted:
                return False
            self._set_project(root, phase="hash", status="queued", next_check_at=0,
                              last_error=None, retry_after=0)
            return True

        def membership_changed() -> bool:
            for path, _ in pending:
                try:
                    if not stat.S_ISREG((services_module.Path(root) / path).stat().st_mode):
                        return True
                except (FileNotFoundError, NotADirectoryError):
                    return True
                except OSError:
                    # Inaccessible files still require ordinary retry backoff.
                    continue
            return False

        def restart_inventory() -> bool:
            # Publication cannot finish with a missing snapshot member.
            return self._requeue_missing_source((
                root, row["registered_at"], row["workspace"], row["generation"],
                "deterministic", row["inventory_completed_generation"],
            ))

        if callable(update_batch):
            progressed = 0
            failed_count = 0
            try:
                batches = [pending]
                while batches:
                    batch = batches.pop()
                    try:
                        result = update_batch(root, batch)
                    except TimeoutError:
                        if len(batch) == 1:
                            raise
                        midpoint = len(batch) // 2
                        batches.extend((batch[midpoint:], batch[:midpoint]))
                    else:
                        progressed += int(result.get("updated", 0)) + int(result.get("cached", 0))
                        failed = int(result.get("failed", 0))
                        mismatches = result.get("source_digest_mismatch_paths", [])
                        batch_paths = {path for path, _ in batch}
                        if (not isinstance(mismatches, list)
                                or any(type(path) is not str or path not in batch_paths for path in mismatches)
                                or len(set(mismatches)) != len(mismatches) or len(mismatches) > failed):
                            raise RuntimeError("deterministic batch returned invalid source mismatch receipt")
                        stale_paths.update(mismatches)
                        failed_count += failed - len(mismatches)
            except Exception as batch_exc:
                services_module.logger.warning(
                    "Deterministic batch update failed root=%s pending=%d progressed=%d (%s)",
                    root, len(pending), progressed, type(batch_exc).__name__,
                )
                if progressed:
                    with self._stats_lock:
                        self._stats["deterministic_files"] += progressed
                    self._record_progress(root, progressed)
                if requeue_stale():
                    return True
                if isinstance(batch_exc, OSError) and membership_changed():
                    return restart_inventory()
                retry_at = services_module.time.time() + 60.0
                self._set_project(
                    root, phase="deterministic", status="queued",
                    last_error=f"deterministic_batch_failed:{type(batch_exc).__name__}",
                    retry_after=retry_at, next_check_at=retry_at,
                )
                return True
        else:
            progressed = 0
            failed_update = False
            for p, digest in pending:
                try:
                    result = self.deterministic.update_file(root, p, digest)
                    # update_file reports a successful removal for vanished files.
                    updated = bool(result.get("success")) and not result.get("deleted")
                    progressed += int(updated)
                    if not updated and result.get("error_code") == "source_digest_mismatch":
                        stale_paths.add(p)
                    else:
                        failed_update |= not updated
                except Exception as index_exc:
                    services_module.logger.warning("Deterministic file update failed (%s)", type(index_exc).__name__)
                    failed_update = True
            if failed_update:
                if progressed:
                    with self._stats_lock:
                        self._stats["deterministic_files"] += progressed
                self._record_progress(root, progressed)
                if requeue_stale():
                    return True
                if membership_changed():
                    return restart_inventory()
                retry_at = services_module.time.time() + 60.0
                self._set_project(
                    root, phase="deterministic", status="queued",
                    last_error="deterministic_file_update_failed",
                    retry_after=retry_at, next_check_at=retry_at,
                )
                return True
        with self._stats_lock:
            self._stats["deterministic_files"] += progressed
        if progressed:
            self._record_progress(root, progressed)
        if requeue_stale():
            return True
        if callable(update_batch) and failed_count:
            # A directory can move after inventory but before this batch reads
            # it. Retrying the same missing paths cannot make progress.
            if membership_changed():
                return restart_inventory()
            retry_at = services_module.time.time() + 60.0
            self._set_project(root, phase="deterministic", status="queued",
                              last_error="deterministic_batch_incomplete",
                              retry_after=retry_at, next_check_at=retry_at)
        return True

    def _step_external_index(self, row: dict[str, Any], backend: str, next_phase: str) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        tools = self.external_tools
        if tools is None or not _external_index_enabled(self.config, tools, backend):
            self._set_project(root, phase=next_phase)
            return True

        def admitted() -> bool:
            return (self.external_tools is tools and _external_index_enabled(self.config, tools, backend)
                    and self._scheduler_background_allowed() and not self.scheduler.foreground_busy())

        def deferred() -> Exception:
            return services_module._RetryablePreprocessingError(
                "Optional external index is waiting for background admission",
                retry_after_seconds=60.0,
                error_code="external_index_background_deferred",
            )

        if not admitted():
            raise deferred()
        revision = self._external_revision(root)
        force_refresh = bool(row.get("force_refresh"))
        retry_count = 0
        with self._db_lock, services_module.closing(self._connect()) as con:
            state = con.execute(
                "SELECT revision_hash,status,error,retry_count,updated_at FROM external_index_state WHERE root=? AND backend=?",
                (root, backend),
            ).fetchone()
        if not force_refresh and state is not None and str(state[0]) == revision:
            prior_status = str(state[1])
            prior_error = str(state[2] or "")
            retry_count = max(0, int(state[3] or 0))
            permanent_error = self._external_error_is_revision_scoped(prior_error)
            if prior_status == "ready":
                self._set_project(root, phase=next_phase)
                return True
            if permanent_error and (retry_count >= 1 or not self._external_backend_available(backend)):
                if prior_status != "unavailable":
                    with self._db_lock, services_module.closing(self._connect()) as con:
                        con.execute(
                            "UPDATE external_index_state SET status='unavailable' WHERE root=? AND backend=? AND revision_hash=?",
                            (root, backend, revision),
                        )
                        con.commit()
                self._set_project(root, phase=next_phase)
                return True
            if prior_status in {"degraded", "unavailable"} and retry_count > 0:
                elapsed = max(0.0, services_module.time.time() - float(state[4] or 0.0))
                if elapsed < self._external_retry_delay(retry_count):
                    # External indexes are optional; advance preprocessing while
                    # this revision's bounded transient retry is cooling down.
                    self._set_project(root, phase=next_phase)
                    self._record_progress(root, 1)
                    return True
        if not services_module.Path(root).is_dir():
            result = {"success": False, "skipped": True, "error": "project root is missing"}
        else:
            # Revision hashing and state reads can outlast the initial grant.
            # Cached results above never start an external process.
            if not _external_index_enabled(self.config, self.external_tools, backend):
                self._set_project(root, phase=next_phase)
                return True
            if not admitted():
                raise deferred()
            from .external_tools import ExternalCodeIntelligence

            def publish_running() -> None:
                with self._db_lock, services_module.closing(self._connect()) as con:
                    con.execute(
                        "INSERT OR REPLACE INTO external_index_state(root,backend,revision_hash,status,updated_at,error,retry_count) VALUES(?,?,?,?,?,?,?)",
                        (root, backend, revision, "running", services_module.time.time(), "", retry_count),
                    )
                    con.commit()

            def before_launch() -> bool:
                if not admitted():
                    return False
                publish_running()
                return True

            # ExternalCodeIntelligence can check admission after language
            # discovery. Older adapters expose only the synchronous index call.
            guarded = isinstance(tools, ExternalCodeIntelligence)
            if not guarded:
                publish_running()
            try:
                if guarded:
                    result = tools.index(backend, root, can_start=before_launch)
                else:
                    result = tools.index(backend, root)
            except Exception as exc:
                # Optional external indexes must degrade to built-in preprocessing when
                # their client crashes, just like an explicit unsuccessful response.
                result = {"success": False, "error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(result, dict):
            result = {"success": False, "error": f"invalid {backend} index response"}
        if (result.get("error_code") == "external_index_background_deferred"
                and result.get("request_not_sent") is True):
            raise deferred()
        success = (result.get("success") is True and result.get("backend", backend) == backend
                   and all(result.get(key, False) is False for key in (
                       "skipped", "partial", "outcome_unknown", "in_progress", "cancelled",
                       "timed_out", "unavailable")))
        unavailable = result.get("skipped") is True
        error = "" if success else str(result.get("error") or result.get("reason") or "index failed")[:1000]
        if not success and not unavailable and self._external_error_is_revision_scoped(error):
            unavailable = True
        status = "ready" if success else "unavailable" if unavailable else "degraded"
        with self._db_lock, services_module.closing(self._connect()) as con:
            con.execute(
                "INSERT OR REPLACE INTO external_index_state(root,backend,revision_hash,status,updated_at,error,retry_count) VALUES(?,?,?,?,?,?,?)",
                (root, backend, revision, status, services_module.time.time(), error, retry_count + 1),
            )
            con.commit()
        with self._stats_lock:
            if success:
                self._stats["external_indexes"] += 1
            elif not unavailable:
                self._stats["external_index_failures"] += 1
        # A missing/broken optional backend must never strand preprocessing. Its
        # circuit/status remains visible and the built-in indexes stay authoritative.
        self._set_project(root, phase=next_phase)
        self._record_progress(root, 1)
        return True
