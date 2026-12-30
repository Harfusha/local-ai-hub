from __future__ import annotations

from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Callable

from .cache import stable_hash
from .rag_index import RAGIndexMixin
from .rag_chunking import (
    _check_rag_publish_budget,
    _fragment_hash,
    _rag_source_still_current,
    _read_bounded_file,
    _serialize_embedding,
)
from . import rag_constants
from .rag_constants import (
    EmbeddingChunkContractUnavailable,
    ProjectPolicySyncError,
    _INDEX_EMBED_BATCH_SIZE,
    _RAGSourceChangedBeforePublish,
)
from .rag_text import decode_rag_text, source_override_matches
from .rag_outcomes import unconfirmed_embedding_result
from .request_budget import BudgetExceededError
from .scheduler import QueueFullError
from .sqlite_support import is_busy_error, retry_busy, write_transaction


RAGStore = None
RAG_CHUNKER_VERSION = rag_constants.RAG_CHUNKER_VERSION


class _RAGLanguageProvenanceChanged(RuntimeError):
    def __init__(self, paths: list[str]) -> None:
        self.paths = paths
        super().__init__("RAG document language provenance changed before publish")


class _RAGDeletedPathChanged(RuntimeError):
    def __init__(self, path: str) -> None:
        self.path = path
        super().__init__("RAG path reappeared or changed before deletion")


class _RAGDeletionOwnershipConflict(RuntimeError):
    pass


class RAGMaintenanceMixin(RAGIndexMixin):
    def prune_missing(
        self, root: str, workspace: str, current_paths: list[str], *,
        inventory_path_excluded: Callable[[str, bool], bool] | None = None,
    ) -> int:
        """Delete missing rows; only normal inventory maintenance may retire unindexed uncertainty."""
        current = set(current_paths)
        with self._get_workspace_lock(workspace,), closing(self._connect()) as con:
            # Snapshot never-indexed markers before policy/ownership deletion. An
            # arbitrary prune list (e.g. disabled RAG or structural staging) is
            # not evidence that a source was absent or intentionally excluded.
            uncertain_candidates: set[str] = set()
            uncertain = (self._workspace_read_uncertain_paths(con, workspace)
                         if inventory_path_excluded is not None else set())
            base = Path(root).resolve(strict=False)
            if uncertain:
                bound = con.execute("SELECT value FROM rag_meta WHERE key=?",
                                    (self._workspace_root_identity_key(workspace),)).fetchone()
                if (bound is not None and workspace == self.workspace_id(root)
                        and str(bound[0]) == self._project_root_identity(base)
                        and base.is_dir() and not Path(root).is_symlink()
                        and os.path.normcase(str(Path(root).absolute())) == os.path.normcase(str(base))):
                    inventory = {os.path.normcase(path) for path in current}
                    for rel in uncertain:
                        if (any(char in rel for char in "*?[]\\:\x00")
                                or any(part in {"", ".", ".."} for part in rel.split("/"))
                                or os.path.normcase(rel) in inventory):
                            continue
                        if not any(con.execute(
                            f"SELECT 1 FROM {table} WHERE workspace=? AND path=? LIMIT 1", (workspace, rel)
                        ).fetchone() is not None for table in ("files", "chunks", "rag_documents", "project_file_owners")):
                            uncertain_candidates.add(rel)
            policy_removed = 0
            if Path(root).is_dir():
                policy_context = self.project_context(root)
                policy_removed = self._sync_workspace_project_policy_identity(
                    root, workspace, policy_context
                )
            owner_root = str(base)
            owned = {str(r[0]) for r in con.execute(
                "SELECT path FROM project_file_owners WHERE workspace=? AND root=?",
                (workspace, owner_root),
            ).fetchall()}
            deleted = owned - current
            if inventory_path_excluded is not None:
                # The inventory may predate a concurrent source publication.
                # Retire only paths whose exclusion is still independently proven.
                confirmed_deleted: set[str] = set()
                for rel in deleted:
                    absent = self._uncertainty_path_is_absent(base, rel)
                    if not inventory_path_excluded(rel, absent):
                        continue
                    if absent:
                        # Recheck retained inventory after the first proof. A source
                        # reference can be republished while the file remains absent.
                        if (not self._uncertainty_path_is_absent(base, rel)
                                or not inventory_path_excluded(rel, True)
                                or not self._uncertainty_path_is_absent(base, rel)):
                            continue
                    confirmed_deleted.add(rel)
                deleted = confirmed_deleted
            for rel in deleted:
                con.execute(
                    "DELETE FROM project_file_owners WHERE workspace=? AND root=? AND path=?",
                    (workspace, owner_root, rel),
                )
                still_owned = con.execute(
                    "SELECT 1 FROM project_file_owners WHERE workspace=? AND path=? LIMIT 1",
                    (workspace, rel),
                ).fetchone()
                if still_owned is None:
                    self._delete_rag_path_rows(con, workspace, rel)
            clear_paths: set[str] = set()
            if inventory_path_excluded is not None:
                for rel in uncertain_candidates:
                    absent = self._uncertainty_path_is_absent(base, rel)
                    if inventory_path_excluded(rel, absent) and (
                        not absent or self._uncertainty_path_is_absent(base, rel)
                    ):
                        clear_paths.add(rel)
            uncertainty_changed = bool(clear_paths) and self._update_workspace_read_uncertainty(
                con, workspace, clear_paths=clear_paths, bump_generation=False,
            )
            if deleted or uncertainty_changed:
                self._bump_workspace_index_generation(con, workspace)
            if deleted:
                self._finish_file_chunker_migration(con, workspace)
            con.commit()
        return policy_removed + len(deleted)

    def _delete_rag_path_rows(self, con: sqlite3.Connection, workspace: str, path: str) -> None:
        # A stale project owner may predate the cross-kind ownership guard.
        # Retiring that owner must preserve a separately ingested document.
        if con.execute(
            "SELECT 1 FROM rag_documents WHERE workspace=? AND path=? LIMIT 1", (workspace, path),
        ).fetchone() is not None:
            return
        con.execute("DELETE FROM chunks WHERE workspace=? AND path=?", (workspace, path))
        con.execute("DELETE FROM files WHERE workspace=? AND path=?", (workspace, path))
        con.execute("DELETE FROM rag_file_chunker_versions WHERE workspace=? AND path=?", (workspace, path))
        self._delete_chunk_fts_paths(con, workspace, [path])

    def _finish_file_chunker_migration(self, con: sqlite3.Connection, workspace: str) -> None:
        """Promote only when every remaining file has a matching published version."""
        if self._workspace_chunker_index_is_current(con, workspace):
            return
        remaining = con.execute(
            """SELECT 1 FROM files f LEFT JOIN rag_file_chunker_versions v
               ON v.workspace=f.workspace AND v.path=f.path
               WHERE f.workspace=? AND
                 (v.version IS NOT ? OR v.source_hash IS NOT f.source_hash)
               LIMIT 1""",
            (workspace, self._rag_chunker_version()),
        ).fetchone()
        if remaining is not None:
            return
        orphan = con.execute(
            """SELECT 1 FROM chunks c LEFT JOIN files f
               ON f.workspace=c.workspace AND f.path=c.path
               WHERE c.workspace=? AND f.path IS NULL LIMIT 1""", (workspace,),
        ).fetchone()
        if orphan is None:
            self._store_workspace_chunker_version(con, workspace)
            con.execute("DELETE FROM rag_file_chunker_versions WHERE workspace=?", (workspace,))

    def remove_project(
        self, root: str, *, workspace: str, preserve_paths: set[str] | None = None
    ) -> int:
        """Delete indexed paths only when this exact root owns their provenance."""
        owner_root = str(Path(root).resolve())
        preserve = {str(path).replace("\\", "/") for path in (preserve_paths or set())}
        with self._get_workspace_lock(workspace,), closing(self._connect()) as con, write_transaction(
            con, max_duration_seconds=None, rollback_label="RAG project removal"
        ):
            paths = [str(row[0]) for row in con.execute(
                "SELECT path FROM project_file_owners WHERE workspace=? AND root=?",
                (workspace, owner_root),
            ).fetchall()]
            removed = 0
            for path in paths:
                con.execute(
                    "DELETE FROM project_file_owners WHERE workspace=? AND root=? AND path=?",
                    (workspace, owner_root, path),
                )
                still_owned = con.execute(
                    "SELECT 1 FROM project_file_owners WHERE workspace=? AND path=? LIMIT 1",
                    (workspace, path),
                ).fetchone()
                if still_owned is None and path not in preserve:
                    before = con.total_changes
                    self._delete_rag_path_rows(con, workspace, path)
                    removed += int(con.total_changes > before)
            if removed:
                self._bump_workspace_index_generation(con, workspace)
                self._finish_file_chunker_migration(con, workspace)
        return removed

    def remove_paths(self, *, workspace: str, paths: list[str]) -> int:
        """Remove explicitly known paths from a semantic workspace.

        Used when a newer deterministic analyzer proves that a declarative file no
        longer needs embeddings. This keeps rebuilt indexes free of stale semantic chunks.
        """
        unique = sorted({str(p).replace("\\", "/") for p in paths if str(p).strip()})
        if not unique:
            return 0
        removed = 0
        with self._get_workspace_lock(workspace,), closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            changes_before = con.total_changes
            for rel in unique:
                row = con.execute(
                    """SELECT 1 FROM files f WHERE f.workspace=? AND f.path=?
                       AND NOT EXISTS (SELECT 1 FROM rag_documents d
                                       WHERE d.workspace=f.workspace AND d.path=f.path)""",
                    (workspace, rel),
                ).fetchone()
                self._delete_rag_path_rows(con, workspace, rel)
                con.execute(
                    "DELETE FROM project_file_owners WHERE workspace=? AND path=?",
                    (workspace, rel),
                )
                removed += int(row is not None)
            if con.total_changes > changes_before:
                self._bump_workspace_index_generation(con, workspace)
                self._finish_file_chunker_migration(con, workspace)
            con.commit()
        return removed

    def _document_workspace_embedding_space(
        self, con: sqlite3.Connection, workspace: str,
    ) -> str | None:
        """Resolve a missing workspace identity only from consistent document rows."""
        document_rows = con.execute(
            "SELECT path,language,route_id,content_hash FROM rag_documents WHERE workspace=?",
            (workspace,),
        ).fetchall()
        file_rows = con.execute(
            "SELECT path,content_hash,source_hash,language,route_id,chunk_count "
            "FROM files WHERE workspace=?",
            (workspace,),
        ).fetchall()
        if not document_rows or len(document_rows) != len(file_rows):
            return None
        if con.execute(
            "SELECT 1 FROM project_file_owners WHERE workspace=? LIMIT 1", (workspace,),
        ).fetchone() is not None:
            return None

        documents: dict[str, tuple[Any, Any, Any]] = {}
        for row in document_rows:
            path, language, route_id, content_hash = row
            if (not isinstance(path, str) or "\0" in path or not path.startswith("doc:")
                    or not path[4:].strip() or path in documents):
                return None
            if language is not None:
                try:
                    if self._document_language(language) != language:
                        return None
                except (TypeError, ValueError):
                    return None
            if route_id is not None and (
                language is None or not isinstance(route_id, str)
                or not re.fullmatch(r"[0-9a-f]{64}", route_id)
            ):
                return None
            if not isinstance(content_hash, str) or not re.fullmatch(r"[0-9a-f]{40}", content_hash):
                return None
            documents[path] = (language, route_id, content_hash)

        files: dict[str, tuple[Any, ...]] = {}
        for row in file_rows:
            path = str(row[0])
            if not path.startswith("doc:") or path not in documents or path in files:
                return None
            language, route_id, source_hash = documents[path]
            if (row[3] != language or row[4] != route_id or row[2] != source_hash
                    or row[1] != stable_hash({
                        "content_hash": source_hash, "language": language, "route_id": route_id,
                    })):
                return None
            if type(row[5]) is not int or row[5] < 1:
                return None
            files[path] = tuple(row)
        if set(files) != set(documents):
            return None

        chunk_rows = con.execute(
            "SELECT path,chunk_no,content_hash,text,embedding,embedding_space "
            "FROM chunks WHERE workspace=? ORDER BY path,chunk_no",
            (workspace,),
        )
        chunk_counts = {path: 0 for path in files}
        has_chunks = False
        observed_spaces: set[str] = set()
        vector_spaces: set[str] = set()
        for row in chunk_rows:
            has_chunks = True
            path, chunk_no, content_hash, text_value, raw_embedding, raw_space = row
            if (not isinstance(path, str) or path not in documents
                    or type(chunk_no) is not int or chunk_no != chunk_counts.get(path)
                    or not isinstance(text_value, str)
                    or content_hash != _fragment_hash(text_value)):
                return None
            chunk_counts[path] += 1
            if raw_space is None or not isinstance(raw_space, str) or raw_space != raw_space.strip():
                return None
            space = raw_space
            if space:
                if not re.fullmatch(r"[0-9a-f]{64}", space):
                    return None
                observed_spaces.add(space)

            if raw_embedding is None:
                has_vector = False
            elif isinstance(raw_embedding, str):
                vector_text = raw_embedding.strip()
                has_vector = bool(vector_text) and vector_text != "[]"
            elif isinstance(raw_embedding, (bytes, bytearray, memoryview)):
                vector_bytes = bytes(raw_embedding)
                has_vector = bool(vector_bytes) and vector_bytes != b"[]"
            else:
                return None
            if has_vector:
                language, route_id, _content_hash = documents[path]
                if not space or language is None or route_id is None:
                    return None
                vector_spaces.add(space)

        if not has_chunks or len(vector_spaces) != 1 or len(observed_spaces) > 1:
            return None
        for path, file_row in files.items():
            expected_count = int(file_row[5])
            if chunk_counts[path] != expected_count:
                return None
        return next(iter(vector_spaces))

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
        _space_override: str | None = None, _identity_retry: bool = False,
    ) -> dict[str, Any]:
        """Index only explicitly dirty paths supplied by Local AI preprocessing.

        This avoids repeatedly walking a cold repository for each micro-step.
        """
        if type(expected_source_sha256) is dict and type(paths) is list:
            # Keep the qualified request's path/digest binding local throughout
            # embedding waits and the existing one-time identity retry.
            expected_source_sha256 = dict(expected_source_sha256)
            paths = list(paths)
        if expected_source_sha256 is not None and (
            type(expected_source_sha256) is not dict or type(paths) is not list
            or any(type(path) is not str or "\0" in path or "\\" in path
                   or path.startswith("/") or path[:2].endswith(":")
                   or any(part in {"", ".", ".."} for part in path.split("/")) for path in paths)
            or len(set(paths)) != len(paths)
            or set(expected_source_sha256) != set(paths)
            or any(type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None
                   for value in expected_source_sha256.values())
        ):
            return {"success": False, "workspace": workspace,
                    "error_code": "invalid_inventory_source_binding",
                    "operation_not_started": True, "retryable": False, "terminal": True}
        structural_identity = getattr(self, "_managed_structural_identity", None)
        structural = structural_identity is not None
        if structural:
            from .rag_structural_index import (build_structural_records, managed_chunk_hash, structural_span_row,
                                               pack_structural_vector, structural_blob_valid, _read_source, _sha)
        root_path = Path(root).resolve()
        if not root_path.is_dir():
            return {"success": False, "error": f"root directory does not exist: {root_path}"}
        try:
            document_languages = self._document_languages(root_path, document_languages)
        except ValueError as exc:
            return {"success": False, "error_code": "invalid_document_language", "error": str(exc), "terminal": True, "retryable": False}
        invalidated_sources = _invalidated_sources or {}
        if any(type(path) is not str or kind not in {"escaped", "directory"}
               for path, kind in invalidated_sources.items()):
            return {"success": False, "error_code": "invalid_deleted_path", "terminal": True, "retryable": False}
        requested_deleted: list[str] = []
        for raw_path in [*(deleted_paths or []), *invalidated_sources]:
            if type(raw_path) is not str or not raw_path.strip() or "\0" in raw_path:
                return {"success": False, "error_code": "invalid_deleted_path", "error": "deleted paths must be root-relative paths", "terminal": True, "retryable": False}
            relative = raw_path.replace("\\", "/")
            parts = relative.split("/")
            if (relative.startswith("/") or relative[:2].endswith(":")
                    or any(part in {"", ".", ".."} for part in parts)):
                return {"success": False, "error_code": "invalid_deleted_path", "error": "deleted paths must be normalized root-relative paths", "terminal": True, "retryable": False}
            if relative not in invalidated_sources:
                try:
                    (root_path / Path(*parts)).resolve(strict=False).relative_to(root_path)
                except (OSError, RuntimeError, ValueError):
                    return {"success": False, "error_code": "invalid_deleted_path", "error": "deleted path escapes the authorized root", "terminal": True, "retryable": False}
            requested_deleted.append("/".join(parts))
        requested_deleted = sorted(set(requested_deleted))
        project_context = self.project_context(root_path)
        document_languages = {**self._project_document_languages(project_context), **document_languages}
        if not self._project_phase_allowed(project_context, "rag"):
            return {
                "success": True, "workspace": workspace, "skipped": True,
                "reason": "project phase disabled", "processed_paths": [],
                "embedded_chunks": 0, "reused_chunks": 0,
            }
        path_policy = None
        if project_context is not None:
            api = self.project_config_api()
            policy_factory = getattr(api, "ProjectPathPolicy", None)
            if callable(policy_factory):
                path_policy = policy_factory(root_path, project_context.settings)
        embedding_route = None
        lexical_only = True
        embedding_space = _space_override or self._embedding_space_id()
        batch_embedding_space = None
        processed_paths: list[str] = []
        embedded_chunks = 0
        reused_chunks = 0
        from .rag_index_wait import RAGIndexStopped, RAGIndexWait

        waits = RAGIndexWait(should_yield, self._index_wait_timeout_seconds)
        with waits.workspace_lock(self._get_workspace_lock(workspace)) as stopped:
            if stopped is not None:
                return stopped
            try:
                self._sync_workspace_project_policy_identity(
                    root_path, workspace, project_context
                )
            except ProjectPolicySyncError as exc:
                return {"success": False, "error": str(exc), "retryable": exc.retryable}
            with closing(self._connect()) as con:
                stored_chunker_version = self._stored_workspace_chunker_version(con, workspace)
                workspace_has_index = (
                    con.execute(
                        "SELECT 1 FROM files WHERE workspace=? LIMIT 1", (workspace,),
                    ).fetchone() is not None
                    or con.execute(
                        "SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,),
                    ).fetchone() is not None
                )
            chunker_reindex_required = (
                workspace_has_index and stored_chunker_version != self._rag_chunker_version()
            )
            initialize_chunker_version = not workspace_has_index
            if structural and chunker_reindex_required:
                return {"success": False, "workspace": workspace, "error_code": "structural_rebuild_required",
                        "rebuild_required": True, "retryable": False, "terminal": True}
            with closing(self._connect()) as con:
                stored_space = self._stored_workspace_embedding_space(con, workspace)
                reindex_target = self._stored_workspace_reindex_target(con, workspace)
                if structural and reindex_target:
                    return {"success": False, "workspace": workspace, "error_code": "structural_rebuild_required",
                            "rebuild_required": True, "retryable": False, "terminal": True}
                if stored_space is None and not reindex_target:
                    unbound_vectors = con.execute(
                        """SELECT 1 FROM chunks WHERE workspace=? AND embedding IS NOT NULL
                           AND length(embedding)>0
                           AND NOT (typeof(embedding)='text' AND trim(embedding)='[]')
                           AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D') LIMIT 1""",
                        (workspace,),
                    ).fetchone()
                    if structural and unbound_vectors is not None:
                        return {"success": False, "workspace": workspace, "error_code": "structural_rebuild_required",
                                "rebuild_required": True, "retryable": False, "terminal": True}
                    if unbound_vectors is not None:
                        document_space = self._document_workspace_embedding_space(con, workspace)
                        if document_space is not None:
                            with write_transaction(
                                con, max_duration_seconds=5.0,
                                rollback_label="RAG document embedding-space recovery",
                            ):
                                current_space = self._stored_workspace_embedding_space(con, workspace)
                                current_target = self._stored_workspace_reindex_target(con, workspace)
                                if current_space is None and not current_target:
                                    if self._document_workspace_embedding_space(con, workspace) == document_space:
                                        self._store_workspace_embedding_space(con, workspace, document_space)
                                        self._bump_workspace_index_generation(con, workspace)
                            stored_space = self._stored_workspace_embedding_space(con, workspace)
                            reindex_target = self._stored_workspace_reindex_target(con, workspace)
                    if unbound_vectors is not None and stored_space is None and not reindex_target:
                        return {
                            "success": False, "workspace": workspace,
                            "error": "embedding_space_rebuild_required",
                            "error_code": "embedding_space_rebuild_required",
                            "rebuild_required": True, "retryable": False,
                            "recovery_instruction": "Run an explicit workspace reindex after verifying the configured embedding model.",
                        }
            if stored_space is not None and not self._embedding_space_is_resolved():
                embedding_space = stored_space
                embedding_space_resolved = True
            else:
                embedding_space_resolved = bool(stored_space or self._embedding_space_is_resolved())
            old_provenance: dict[str, tuple[str | None, str | None, str | None]] = {}
            if reindex_target and not _space_override:
                embedding_space = reindex_target
                embedding_space_resolved = True
            with closing(self._connect()) as con:
                normalized_paths = list(dict.fromkeys(
                    [str(path).replace("\\", "/") for path in paths] + requested_deleted
                ))
                for offset in range(0, len(normalized_paths), 500):
                    batch_paths = normalized_paths[offset:offset + 500]
                    if not batch_paths:
                        continue
                    placeholders = ",".join("?" for _ in batch_paths)
                    old_provenance.update({
                        str(row[0]): (str(row[1]) if row[1] is not None else None,
                                      str(row[2]) if row[2] is not None else None,
                                      str(row[3]) if row[3] is not None else None)
                        for row in con.execute(
                        f"SELECT path,language,route_id,source_hash FROM files WHERE workspace=? AND path IN ({placeholders})",
                            (workspace, *batch_paths),
                        ).fetchall()
                    })
            # 1. Read files and chunk
            file_data: list[dict[str, Any]] = []
            policy_deleted: set[str] = set()
            read_uncertain_paths: set[str] = set()
            inventory_stale_paths: set[str] = set()
            ignored_dirs = {
                str(name).lower() for name in self.config.get("rag", {}).get("ignore_dirs", [])
            }
            for rel in paths:
                if callable(should_yield) and should_yield():
                    self._publish_workspace_read_uncertainty(workspace, read_uncertain_paths)
                    return {
                        "success": True, "workspace": workspace, "preempted": True,
                        "processed_paths": processed_paths, "embedded_chunks": embedded_chunks,
                        "reused_chunks": reused_chunks,
                    }
                rel = str(rel).replace("\\", "/")
                # Preserve the caller's original path for no-follow I/O.
                # Resolving it here would hide an in-root symlink from the reader.
                path = root_path / rel
                try:
                    if ".." in path.relative_to(root_path).parts:
                        continue
                    relative_path = path.resolve(strict=False).relative_to(root_path)
                except (OSError, RuntimeError, ValueError):
                    # Absolute, escaped or invalid paths are not valid RAG
                    # inventory entries and must not reach a file reader.
                    continue
                ignored_parts = relative_path.parts[:-1]
                requested_path = Path(os.path.normpath(rel))
                if not requested_path.is_absolute():
                    ignored_parts = (*ignored_parts, *requested_path.parts[:-1])
                if any(part.lower() in ignored_dirs for part in ignored_parts):
                    policy_deleted.add(rel)
                    continue
                if not path.is_file():
                    continue
                try:
                    stat = path.stat()
                    cfg = self.config.get("rag", {})
                    extensions = {str(ext).lower() for ext in cfg.get("extensions", [])}
                    if extensions and path.suffix.lower() not in extensions:
                        api = self.project_config_api() if project_context is not None else None
                        if project_context is None or api is None or api.custom_extension_kind(path.name, project_context.settings) != "text":
                            policy_deleted.add(rel)
                            continue
                    max_bytes = max(0, int(cfg.get("max_file_bytes", 2_000_000)))
                    if project_context is not None and project_context.settings.max_file_size_bytes is not None:
                        max_bytes = min(max_bytes, int(project_context.settings.max_file_size_bytes))
                    if int(stat.st_size) > max_bytes:
                        policy_deleted.add(rel)
                        continue
                    allowed, kind = self._project_path_decision(
                        root_path, path, project_context, phase="rag", size_bytes=int(stat.st_size),
                        path_policy=path_policy,
                    )
                    if not allowed or kind == "binary":
                        policy_deleted.add(rel)
                        continue
                    override = (content_overrides or {}).get(rel)
                    if override is not None and len(str(override).encode("utf-8")) > max_bytes:
                        # An explicitly oversized override is a policy denial,
                        # even if the current file is small.
                        if structural:
                            read_uncertain_paths.add(rel)
                        else:
                            policy_deleted.add(rel)
                        continue
                    # A cached lexical snapshot cannot prove the file is still
                    # identical. Re-read the bounded live bytes at the final
                    # indexing boundary, even when an override was supplied.
                    raw = _read_bounded_file(path, max_bytes, root=root_path)
                    if raw is None:
                        read_uncertain_paths.add(rel)
                        continue
                    # The expected inventory witness replaces the earlier
                    # preprocessor source read; use these exact bounded bytes.
                    inventory_sha = (hashlib.sha256(raw).hexdigest()
                                     if expected_source_sha256 is not None else None)
                    if expected_source_sha256 is not None and inventory_sha != expected_source_sha256.get(rel):
                        inventory_stale_paths.add(rel)
                        read_uncertain_paths.add(rel)
                        continue
                    if structural:
                        try:
                            raw.decode("utf-8", errors="strict")
                            if b"\x00" in raw or relative_path.as_posix() != rel:
                                raise ValueError("unsupported structural original")
                        except (UnicodeDecodeError, ValueError):
                            self._publish_workspace_read_uncertainty(workspace, {rel})
                            return {"success": False, "workspace": workspace, "error_code": "structural_source_unsupported",
                                    "unsupported_paths": [rel], "processed_paths": [], "retryable": False, "terminal": True}
                    text = decode_rag_text(raw)
                    if text is None:
                        read_uncertain_paths.add(rel)
                        continue
                    if override is not None:
                        if not source_override_matches(raw, text, str(override)):
                            # Cached text must still be a normalization of the live bytes.
                            read_uncertain_paths.add(rel)
                            continue
                    file_hash = hashlib.sha1(raw, usedforsecurity=False).hexdigest()
                    stored_language, stored_route_id, _stored_source_hash = old_provenance.get(rel, (None, None, None))
                    language = document_languages[rel] if rel in document_languages else stored_language
                    language, route = self._embedding_document_route(language)
                    route_id = self._document_route_id(route)
                    structural_fields = {}
                    if structural_identity is not None:
                        if route_id is None:
                            return {"success": False, "workspace": workspace, "error_code": "embedding_route_unavailable",
                                    "processed_paths": [], "retryable": False, "terminal": True}
                        try:
                            spans, inputs, input_shas, source_sha, cache_hash = build_structural_records(
                                rel, raw, structural_identity, language=language, route_id=route_id)
                        except Exception:
                            return {"success": False, "workspace": workspace, "error_code": "structural_chunk_contract_unavailable",
                                    "unsupported_paths": [rel], "processed_paths": [], "retryable": False, "terminal": True}
                        chunks = [span.raw for span in spans]
                        structural_fields = {"structural_spans": spans, "embedding_inputs": inputs,
                                             "embedding_input_shas": input_shas, "structural_source_sha256": source_sha}
                    else:
                        chunks = self._embedding_safe_chunks(self._chunks(text, path=rel), route)
                        cache_hash = stable_hash({
                            "content_hash": file_hash, "language": language, "route_id": route_id,
                        })
                    file_data.append({
                        "rel": rel, "stat": stat, "file_hash": file_hash, "cache_hash": cache_hash,
                        "chunks": chunks, "max_bytes": max_bytes, "language": language,
                        "route": route, "route_id": route_id,
                        "provenance_changed": language != stored_language or route_id != stored_route_id,
                        "inventory_source_sha256": inventory_sha,
                        **structural_fields,
                    })
                except EmbeddingChunkContractUnavailable as exc:
                    return exc.result(workspace)
                except Exception:
                    read_uncertain_paths.add(rel)
                    continue

            self._publish_workspace_read_uncertainty(workspace, read_uncertain_paths)

            deleted_unique = sorted(
                set(requested_deleted)
                | policy_deleted
            )
            native_nomic = not structural and self._nomic_index_selected()
            if native_nomic and any(item["route"] is None for item in file_data):
                return {"success": False, "workspace": workspace, "degraded": True,
                        "error_code": "nomic_retrieval_qualification_unavailable",
                        "processed_paths": [], "index_preserved": True,
                        "request_not_sent": True, "terminal": True, "retryable": False}
            qualified_routes = {item["language"]: item["route"] for item in file_data if item["route"] is not None}
            vector_identities = {self._document_vector_identity(route) for route in qualified_routes.values()}
            if len(vector_identities) > 1:
                return {
                    "success": False, "workspace": workspace, "degraded": True,
                    "error_code": "mixed_embedding_route_identity",
                    "error": "language routes do not share one model, backend, device, digest, and vector identity",
                    "request_not_sent": True, "terminal": True, "retryable": False,
                }
            embedding_route = next(iter(qualified_routes.values()), None)
            lexical_only = embedding_route is None
            preserved_vectors = self._paths_with_stored_vectors(
                workspace, [item["rel"] for item in file_data if item["route"] is None],
            )
            deferred_paths = sorted(preserved_vectors)
            if deferred_paths:
                file_data = [item for item in file_data if item["rel"] not in preserved_vectors]
                if not file_data and not deleted_unique:
                    return {
                        "success": False, "workspace": workspace, "degraded": True,
                        "error_code": "embedding_retrieval_unavailable_index_preserved",
                        "error": "configured embedding route is unavailable; existing vector index was preserved",
                        "index_preserved": True, "preserved_paths": deferred_paths,
                        "request_not_sent": True, "retryable": False,
                        "fallback": "embedding_route_unavailable",
                    }
            if lexical_only:
                if stored_space is not None:
                    embedding_space = stored_space
            else:
                if structural and stored_space:
                    if self._embedding_space_is_resolved() and self._embedding_space_id() != stored_space:
                        return {"success": False, "workspace": workspace, "error_code": "structural_embedding_space_mismatch",
                                "rebuild_required": True, "retryable": False, "terminal": True}
                    embedding_space = stored_space
                else:
                    embedding_space = _space_override or self._embedding_space_id()
                embedding_space_resolved = bool(stored_space or self._embedding_space_is_resolved())
                if reindex_target and not _space_override:
                    embedding_space = reindex_target
                    embedding_space_resolved = True
            if not file_data and not deleted_unique:
                if read_uncertain_paths:
                    def publish_uncertain_only() -> None:
                        with closing(self._connect()) as con, write_transaction(
                            con, max_duration_seconds=5.0, rollback_label="RAG uncertainty publish"
                        ):
                            self._update_workspace_read_uncertainty(
                                con, workspace, uncertain_paths=read_uncertain_paths,
                            )

                    retry_busy(
                        publish_uncertain_only,
                        retries=self._sqlite_write_retries,
                        base_delay_seconds=min(0.25, max(0.01, self._sqlite_busy_seconds / 10.0)),
                    )
                return {
                    "success": True, "workspace": workspace, "preempted": False,
                    "embedding_space_id": stored_space or embedding_space,
                    "embedding_space_resolved": embedding_space_resolved,
                    "processed_paths": [], "embedded_chunks": 0, "reused_chunks": 0,
                    "read_uncertain_paths": sorted(read_uncertain_paths),
                    **({"inventory_stale_paths": sorted(inventory_stale_paths), "processed_source_sha256": {}}
                       if expected_source_sha256 is not None else {}),
                }

            # 2. Bulk load existing chunks
            all_rels = sorted({f["rel"] for f in file_data} | set(deleted_unique))
            old_chunks: dict[tuple[str, int, str], tuple[Any, str]] = {}
            with closing(self._connect()) as con:
                # Load in chunks of 500
                for i in range(0, len(all_rels), 500):
                    batch_rels = all_rels[i:i+500]
                    placeholders = ",".join("?" for _ in batch_rels)
                    rows = con.execute(
                        f"SELECT path,chunk_no,content_hash,embedding,embedding_space FROM chunks "
                        f"WHERE workspace=? AND path IN ({placeholders}) "
                        "AND embedding IS NOT NULL AND length(embedding)>0 "
                        "AND NOT (typeof(embedding)='text' AND trim(embedding)='[]') "
                        "AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')",
                        (workspace, *batch_rels),
                    ).fetchall()
                    for r in rows:
                        row_space = str(r[4] or "").strip()
                        if (embedding_space and row_space == embedding_space
                                and (structural_identity is None or structural_blob_valid(r[3], structural_identity["dimension"]))):
                            old_chunks[(str(r[0]), int(r[1]), str(r[2]))] = (r[3], row_space)

            # A cold non-BGE sentence-transformers route has no trustworthy
            # tokenizer limit until its selected model is loaded. Load only
            # when this workspace has a cache miss, then chunk with that exact
            # tokenizer before embedding admission.
            runtime = getattr(self.services, "embeddings", None)
            runtime_model = getattr(runtime, "model_name", None)
            runtime_backend = str(getattr(runtime, "backend", "")).casefold()
            prepare_contract = getattr(runtime, "prepare_document_chunking", None)
            route_models = {
                str(item["route"].get("model", "")).casefold()
                for item in file_data if isinstance(item.get("route"), dict)
            }
            cold_known_bge = route_models == {"harfusha/local-ai-hub-bge-small-en-v1-5-code"}
            has_pending_cache_miss = not structural and any(
                old_chunks.get((item["rel"], chunk_no, stable_hash({
                    "chunk_hash": _fragment_hash(chunk),
                    "language": item["language"],
                    "route_id": item["route_id"],
                }))) is None
                for item in file_data if item["route"] is not None
                for chunk_no, chunk in enumerate(item["chunks"])
            )
            uses_sentence_transformers = (
                runtime_backend not in {"", "ollama", "auto"}
                or (runtime_backend == "auto" and isinstance(runtime_model, str) and "/" in runtime_model)
            )
            if has_pending_cache_miss and native_nomic:
                positions = [(index, chunk_no) for index, item in enumerate(file_data)
                             if item["route"] is not None for chunk_no, chunk in enumerate(item["chunks"])]
                prepared = self._prepare_nomic_chunk_groups([
                    (file_data[index]["chunks"][chunk_no], file_data[index]["route"])
                    for index, chunk_no in positions], should_yield=should_yield)
                if prepared.get("success") is not True:
                    return {**prepared, "workspace": workspace, "processed_paths": []}
                grouped = {}
                for (index, _), parts in zip(positions, prepared["chunks"]):
                    grouped.setdefault(index, []).extend(parts)
                for index, parts in grouped.items():
                    file_data[index]["chunks"] = parts
            if (
                has_pending_cache_miss
                and not native_nomic
                and runtime is not None
                and getattr(runtime, "_model", None) is None
                and callable(prepare_contract)
                and uses_sentence_transformers
                and isinstance(runtime_model, str)
                and route_models == {runtime_model.casefold()}
                and not cold_known_bge
            ):
                route_gate = getattr(type(self.services), "_run_embedding_route", None)
                prepared = (self.services._run_embedding_route(runtime, prepare_contract)
                            if self.services is not None and callable(route_gate) else prepare_contract())
                if not isinstance(prepared, dict) or prepared.get("success") is not True:
                    failure = dict(prepared) if isinstance(prepared, dict) else {}
                    failure.update({"workspace": workspace, "processed_paths": []})
                    return failure
                loaded_model = getattr(runtime, "_model", None)
                loaded_name = getattr(runtime, "_loaded_model_name", None)
                if loaded_model is None or not isinstance(loaded_name, str):
                    return {
                        "success": False, "workspace": workspace, "processed_paths": [],
                        "error_code": "embedding_chunk_limit_unavailable",
                        "error": "The selected embedding model did not expose its loaded input limit.",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False,
                    }
                if loaded_name.casefold() != runtime_model.casefold():
                    return {
                        "success": False, "workspace": workspace, "processed_paths": [],
                        "error_code": "embedding_route_identity_changed",
                        "error": "The loaded embedding model differs from the selected route.",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False,
                    }
                max_length = getattr(loaded_model, "max_seq_length", None)
                if type(max_length) is not int or max_length <= 0:
                    return {
                        "success": False, "workspace": workspace, "processed_paths": [],
                        "error_code": "embedding_chunk_limit_unavailable",
                        "error": "The selected embedding model did not expose its loaded input limit.",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False,
                    }
                for item in file_data:
                    route = item["route"]
                    if route is not None and str(route.get("model", "")).casefold() == loaded_name.casefold():
                        item["chunks"] = self._embedding_safe_chunks(item["chunks"], route)

            # 3. Build records and identify missing embeddings
            all_missing_texts: list[str] = []
            missing_pointers: list[tuple[int, int]] = []  # (file_idx, record_idx)

            for f_idx, item in enumerate(file_data):
                rel = item["rel"]
                records: list[dict[str, Any]] = []
                for chunk_no, chunk in enumerate(item["chunks"]):
                    if structural_identity is not None:
                        chash = managed_chunk_hash(structural_identity, rel, item["language"], item["route_id"],
                                                   item["embedding_input_shas"][chunk_no])
                        embedding_text = item["embedding_inputs"][chunk_no]
                    else:
                        source_chunk_hash = _fragment_hash(chunk)
                        chash = (
                            stable_hash({"chunk_hash": source_chunk_hash, "language": item["language"], "route_id": item["route_id"]})
                            if item["language"] is not None or item["route_id"] is not None else source_chunk_hash
                        )
                        embedding_text = chunk
                    cached = old_chunks.get((rel, chunk_no, chash))
                    embedding = cached[0] if cached is not None else None
                    records.append({
                        "chunk_no": chunk_no, "text": chunk, "hash": chash, "embedding": embedding,
                        "embedding_space": cached[1] if embedding is not None and cached is not None else "",
                    })
                    if embedding is None and item["route"] is not None:
                        all_missing_texts.append(embedding_text)
                        missing_pointers.append((f_idx, len(records) - 1))
                    elif embedding is None:
                        records[-1]["embedding"] = ""
                    else:
                        reused_chunks += 1
                item["records"] = records

            # Reuse vectors for identical file content even after its source workspace is removed.
            if lexical_only:
                for file_item in file_data:
                    for record in file_item["records"]:
                        record["embedding"] = ""
                        record["embedding_space"] = ""
            elif all_missing_texts:
                content_hashes = list(dict.fromkeys(file_data[f_idx]["cache_hash"] for f_idx, _ in missing_pointers))
                cached_chunks: dict[tuple[str, int], tuple[str, Any]] = {}
                with closing(self._connect()) as con:
                    for i in range(0, len(content_hashes), 500):
                        batch_hashes = content_hashes[i:i + 500]
                        placeholders = ",".join("?" for _ in batch_hashes)
                        existing = {
                            str(row[0]) for row in con.execute(
                                f"SELECT content_hash FROM files WHERE workspace=? AND content_hash IN ({placeholders})",
                                (workspace, *batch_hashes),
                            ).fetchall()
                        }
                        batch_hashes = [content_hash for content_hash in batch_hashes if content_hash not in existing]
                        if not batch_hashes:
                            continue
                        placeholders = ",".join("?" for _ in batch_hashes)
                        rows = con.execute(
                            f"SELECT content_hash,chunk_index,chunk_text,embedding_blob "
                            f"FROM content_rag_chunks WHERE embedding_space=? AND content_hash IN ({placeholders}) "
                            "AND embedding_blob IS NOT NULL AND length(embedding_blob)>0 "
                            "AND NOT (typeof(embedding_blob)='text' AND trim(embedding_blob)='[]') "
                            "AND NOT (typeof(embedding_blob)='blob' AND embedding_blob=X'5B5D')",
                            (embedding_space, *batch_hashes),
                        ).fetchall()
                        cached_chunks.update(
                            ((str(row[0]), int(row[1])), (str(row[2]), row[3])) for row in rows
                        )
                if cached_chunks:
                    still_missing_texts: list[str] = []
                    still_missing_pointers: list[tuple[int, int]] = []
                    for (f_idx, rec_idx), text in zip(missing_pointers, all_missing_texts):
                        item = file_data[f_idx]
                        record = item["records"][rec_idx]
                        cached = cached_chunks.get((item["cache_hash"], record["chunk_no"]))
                        if (cached and cached[0] == text and cached[1]
                                and (structural_identity is None or structural_blob_valid(cached[1], structural_identity["dimension"]))):
                            record["embedding"] = cached[1]
                            record["embedding_space"] = embedding_space
                            reused_chunks += 1
                        else:
                            still_missing_texts.append(text)
                            still_missing_pointers.append((f_idx, rec_idx))
                    all_missing_texts = still_missing_texts
                    missing_pointers = still_missing_pointers

            # 4. Cross-workspace / cross-worktree instant chunk embedding reuse
            if all_missing_texts and not lexical_only:
                missing_hashes = [file_data[f_idx]["records"][rec_idx]["hash"] for f_idx, rec_idx in missing_pointers]
                global_chunks: dict[str, Any] = {}
                with closing(self._connect()) as con:
                    for i in range(0, len(missing_hashes), 500):
                        batch_h = missing_hashes[i:i + 500]
                        placeholders = ",".join("?" for _ in batch_h)
                        rows = con.execute(
                            f"SELECT content_hash, embedding FROM chunks WHERE embedding_space=? AND embedding_space<>'' AND content_hash IN ({placeholders}) "
                            "AND embedding IS NOT NULL AND length(embedding)>0 "
                            "AND NOT (typeof(embedding)='text' AND trim(embedding)='[]') "
                            "AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')",
                            (embedding_space, *batch_h),
                        ).fetchall()
                        for r in rows:
                            if (r[0] and r[1] and str(r[0]) not in global_chunks
                                    and (structural_identity is None or structural_blob_valid(r[1], structural_identity["dimension"]))):
                                global_chunks[str(r[0])] = r[1]

                if global_chunks:
                    still_missing_texts = []
                    still_missing_pointers = []
                    for (f_idx, rec_idx), text in zip(missing_pointers, all_missing_texts):
                        chash = file_data[f_idx]["records"][rec_idx]["hash"]
                        if chash in global_chunks:
                            file_data[f_idx]["records"][rec_idx]["embedding"] = global_chunks[chash]
                            file_data[f_idx]["records"][rec_idx]["embedding_space"] = embedding_space
                            reused_chunks += 1
                        else:
                            still_missing_texts.append(text)
                            still_missing_pointers.append((f_idx, rec_idx))
                    all_missing_texts = still_missing_texts
                    missing_pointers = still_missing_pointers

            # 5. Embed bounded batches. Do not publish partial vector batches.
            if all_missing_texts and not lexical_only:
                if callable(should_yield) and should_yield():
                    return {
                        "success": True, "workspace": workspace, "preempted": True,
                        "processed_paths": processed_paths, "embedded_chunks": embedded_chunks,
                        "reused_chunks": reused_chunks,
                    }
                by_language: dict[str | None, list[tuple[str, tuple[int, int]]]] = {}
                for text, pointer in zip(all_missing_texts, missing_pointers):
                    language = file_data[pointer[0]]["language"]
                    by_language.setdefault(language, []).append((text, pointer))
                for language, language_records in by_language.items():
                    route = self._embedding_retrieval_route("document", language=language)
                    if route is None:
                        return {"success": False, "workspace": workspace, "degraded": True,
                                "error_code": "embedding_route_unavailable", "request_not_sent": True,
                                "terminal": True, "retryable": False}
                    for offset in range(0, len(language_records), _INDEX_EMBED_BATCH_SIZE):
                        if offset and callable(should_yield) and should_yield():
                            return {
                                "success": True, "workspace": workspace, "preempted": True,
                                "processed_paths": processed_paths, "embedded_chunks": embedded_chunks,
                                "reused_chunks": reused_chunks,
                            }
                        batch = language_records[offset:offset + _INDEX_EMBED_BATCH_SIZE]
                        batch_texts = [row[0] for row in batch]
                        batch_pointers = [row[1] for row in batch]
                        try:
                            services = self.services
                            if services is None:
                                raise AttributeError("Embedding service unavailable")
                            vectors_result = services.embed(
                                batch_texts, priority=0 if callable(should_yield) else 2,
                                query=False, background=callable(should_yield),
                                _embedding_operation="document", language=language,
                            )
                        except QueueFullError as exc:
                            retryable = bool(exc.retryable)
                            return {
                                "success": False, "workspace": workspace,
                                "error_code": str(exc.reason or "embedding_admission_rejected"),
                                "error": "background document embedding admission deferred",
                                "status_code": 503, "operation_not_started": True,
                                "request_not_sent": True, "terminal": not retryable,
                                "retryable": retryable,
                                "retry_after_seconds": 5 if retryable else 0,
                                "processed_paths": [], "embedded_chunks": embedded_chunks,
                                "reused_chunks": reused_chunks,
                            }
                        except TimeoutError as exc:
                            return {
                                "success": False, "workspace": workspace,
                                "error_code": "embedding_timeout",
                                "error": "background document embedding timed out",
                                "status_code": 503, "failure_kind": type(exc).__name__[:64],
                                "outcome_unknown": True, "terminal": True, "retryable": False,
                                "timed_out": True, "processed_paths": [], "embedded_chunks": embedded_chunks,
                                "reused_chunks": reused_chunks,
                            }
                        except BudgetExceededError as exc:
                            return exc.result()
                        except Exception as exc:
                            return {"success": False, "workspace": workspace,
                                    "error_code": "document_embedding_outcome_unknown",
                                    "failure_kind": type(exc).__name__[:64],
                                    "outcome_unknown": True, "terminal": True, "retryable": False}
                        unconfirmed = unconfirmed_embedding_result(vectors_result)
                        if unconfirmed is not None:
                            return unconfirmed
                        if not vectors_result.get("success"):
                            return vectors_result
                        if not self._embedding_route_matches(route, vectors_result):
                            return {"success": False, "workspace": workspace, "degraded": True,
                                    "error_code": "embedding_route_identity_changed", "request_not_sent": False,
                                    "terminal": True, "retryable": False}
                        vectors = vectors_result.get("embeddings", [])
                        if len(vectors) != len(batch_pointers):
                            return {
                                "success": False,
                                "error_code": "embedding_count_mismatch",
                                "error": "embedding count mismatch during background RAG path step",
                            }
                        current_space = self._embedding_space_id(vectors_result)
                        if structural and ((stored_space and current_space != stored_space)
                                           or (reused_chunks and current_space != embedding_space)):
                            return {"success": False, "workspace": workspace, "error_code": "structural_embedding_space_mismatch",
                                    "rebuild_required": True, "retryable": False, "terminal": True, "processed_paths": []}
                        if batch_embedding_space is not None and current_space != batch_embedding_space:
                            # Successful calls only. Discard unpublished vectors and
                            # resolve the provider identity once more after a cold load.
                            if not _identity_retry:
                                return self.index_paths_step(
                                    str(root_path), workspace=workspace, paths=paths,
                                    should_yield=should_yield, content_overrides=content_overrides,
                                    expected_source_sha256=expected_source_sha256,
                                    document_languages=document_languages, deleted_paths=deleted_paths,
                                    _invalidated_sources=invalidated_sources,
                                    _space_override=current_space, _identity_retry=True,
                                )
                            return {
                                "success": False, "error_code": "embedding_identity_changed",
                                "error": "language routes returned different embedding spaces", "retryable": False,
                                "terminal": True, "request_not_sent": False,
                            }
                        if batch_embedding_space is None:
                            batch_embedding_space = current_space
                            if current_space != embedding_space:
                                if reused_chunks:
                                    if _identity_retry:
                                        return {
                                            "success": False, "workspace": workspace,
                                            "error_code": "embedding_identity_changed",
                                            "error": "Embedding space changed again during the identity retry; index was preserved.",
                                            "retryable": False, "terminal": True,
                                            "processed_paths": [], "index_preserved": True,
                                        }
                                    return self.index_paths_step(
                                        str(root_path), workspace=workspace, paths=paths,
                                        should_yield=should_yield, content_overrides=content_overrides,
                                        expected_source_sha256=expected_source_sha256,
                                        document_languages=document_languages, deleted_paths=deleted_paths,
                                        _invalidated_sources=invalidated_sources,
                                        _space_override=current_space, _identity_retry=True,
                                    )
                                embedding_space = batch_embedding_space
                            embedding_space_resolved = True
                        for (f_idx, rec_idx), vector in zip(batch_pointers, vectors):
                            embedding = (pack_structural_vector(vector, structural_identity["dimension"])
                                         if structural_identity is not None else _serialize_embedding(vector))
                            if embedding is None:
                                return {
                                    "success": False, "error_code": "invalid_embedding_vector",
                                    "error": "embedding backend returned an invalid vector",
                                }
                            file_data[f_idx]["records"][rec_idx]["embedding"] = embedding
                            file_data[f_idx]["records"][rec_idx]["embedding_space"] = batch_embedding_space
                        embedded_chunks += len(batch_pointers)

            if batch_embedding_space is None and not lexical_only and embedding_space_resolved:
                reused_spaces: set[str] = set()
                valid_reused_identity = True
                for item in file_data:
                    for record in item["records"]:
                        if not record["embedding"]:
                            continue
                        route = item["route"]
                        if route is None or self._document_route_id(route) != item["route_id"]:
                            valid_reused_identity = False
                            break
                        reused_space = record.get("embedding_space")
                        if not isinstance(reused_space, str) or not reused_space.strip():
                            valid_reused_identity = False
                            break
                        reused_spaces.add(reused_space.strip())
                    if not valid_reused_identity:
                        break
                if valid_reused_identity and len(reused_spaces) == 1:
                    batch_embedding_space = next(iter(reused_spaces))

            if structural and not stored_space and batch_embedding_space is None:
                # A published empty file is valid evidence, not proof of an
                # encoder space. Bind only the first actual vector result.
                embedding_space = ""
                embedding_space_resolved = False

            if callable(should_yield) and should_yield():
                return {
                    "success": True, "workspace": workspace, "preempted": True,
                    "processed_paths": processed_paths, "embedded_chunks": embedded_chunks,
                    "reused_chunks": reused_chunks,
                }


            # Re-validate after each SQLite busy/backoff, not merely after
            # embeddings: an editor may have changed the file during retry.
            def assert_deleted_source_unchanged(rel: str) -> None:
                if rel in invalidated_sources:
                    # Only database rows are removed. Never read an escaped
                    # target, and require the same classification at commit.
                    from .preprocess import checked_relative_source
                    if checked_relative_source(root_path, rel) == invalidated_sources[rel]:
                        return
                    raise _RAGDeletedPathChanged(rel)
                try:
                    (root_path / rel).lstat()
                except FileNotFoundError:
                    return
                except OSError as exc:
                    raise _RAGDeletedPathChanged(rel) from exc
                raise _RAGDeletedPathChanged(rel)

            def assert_current_sources() -> None:
                if structural:
                    stale = []
                    for item in file_data:
                        stat = item["stat"]
                        try:
                            raw, witness = _read_source(root_path, root_path / item["rel"])
                            if (witness[:4] != (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
                                    or _sha(raw) != item["structural_source_sha256"]):
                                stale.append(item["rel"])
                        except RuntimeError:
                            stale.append(item["rel"])
                    stale_sources = sorted(stale)
                else:
                    stale_sources = sorted(
                        item["rel"] for item in file_data
                        if not _rag_source_still_current(
                            root_path, item["rel"], expected_hash=item["file_hash"],
                            expected_size=int(item["stat"].st_size),
                            expected_mtime_ns=int(item["stat"].st_mtime_ns),
                            max_bytes=int(item["max_bytes"]),
                            **({"expected_sha256": item["inventory_source_sha256"]}
                               if expected_source_sha256 is not None else {}),
                        )
                    )
                if stale_sources:
                    raise _RAGSourceChangedBeforePublish(stale_sources)
                for rel in requested_deleted:
                    assert_deleted_source_unchanged(rel)

            # 5. Bulk SQLite transaction
            chunks_to_insert: list[tuple[Any, ...]] = []
            files_to_insert: list[tuple[Any, ...]] = []
            for item in file_data:
                rel = item["rel"]
                stat = item["stat"]
                for r in item["records"]:
                    chunks_to_insert.append((workspace, rel, r["chunk_no"], r["hash"], r["text"], r["embedding"], r["embedding_space"]))
                files_to_insert.append((
                    workspace, rel, int(stat.st_mtime_ns), int(stat.st_size), item["cache_hash"],
                    item["file_hash"], item["language"], item["route_id"], len(item["records"]),
                ))
                processed_paths.append(rel)

            def publish() -> None:
                publish_budget_seconds = 120.0
                with closing(self._connect()) as con, write_transaction(
                    con, max_duration_seconds=publish_budget_seconds,
                    rollback_label="RAG batch index publish",
                ):
                    # BEGIN IMMEDIATE may wait through SQLite busy/backoff.
                    # Recheck after it acquires the writer lock, before rows
                    # from a possibly stale source snapshot are published.
                    assert_current_sources()
                    publish_started = time.monotonic()
                    for item in file_data:
                        if con.execute(
                            "SELECT 1 FROM rag_documents WHERE workspace=? AND path=? LIMIT 1",
                            (workspace, item["rel"]),
                        ).fetchone() is not None:
                            raise _RAGDeletionOwnershipConflict(item["rel"])
                        current = con.execute(
                            "SELECT language,route_id,source_hash FROM files WHERE workspace=? AND path=?",
                            (workspace, item["rel"]),
                        ).fetchone()
                        current_identity = (
                            str(current[0]) if current and current[0] is not None else None,
                            str(current[1]) if current and current[1] is not None else None,
                            str(current[2]) if current and current[2] is not None else None,
                        ) if current else None
                        if current_identity != old_provenance.get(item["rel"]):
                            raise _RAGLanguageProvenanceChanged([item["rel"]])
                    for rel in deleted_unique:
                        current = con.execute(
                            "SELECT language,route_id,source_hash FROM files WHERE workspace=? AND path=?",
                            (workspace, rel),
                        ).fetchone()
                        current_identity = (
                            str(current[0]) if current[0] is not None else None,
                            str(current[1]) if current[1] is not None else None,
                            str(current[2]) if current[2] is not None else None,
                        ) if current else None
                        if current_identity != old_provenance.get(rel):
                            raise _RAGDeletedPathChanged(rel)
                        if rel in requested_deleted:
                            assert_deleted_source_unchanged(rel)
                            foreign_owner = con.execute(
                                "SELECT 1 FROM project_file_owners WHERE workspace=? AND path=? AND root<>? LIMIT 1",
                                (workspace, rel, str(root_path)),
                            ).fetchone()
                            document_owner = con.execute(
                                "SELECT 1 FROM rag_documents WHERE workspace=? AND path=? LIMIT 1", (workspace, rel),
                            ).fetchone()
                            if foreign_owner or document_owner:
                                raise _RAGDeletionOwnershipConflict(rel)
                    fts_exists = con.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts'"
                    ).fetchone()
                    _check_rag_publish_budget(
                        started_at=publish_started, stage="inspect_fts",
                        budget_seconds=publish_budget_seconds,
                    )
                    for i in range(0, len(all_rels), 500):
                        batch_rels = all_rels[i:i+500]
                        placeholders = ",".join("?" for _ in batch_rels)
                        con.execute(f"DELETE FROM chunks WHERE workspace=? AND path IN ({placeholders})", (workspace, *batch_rels))
                        con.execute(f"DELETE FROM files WHERE workspace=? AND path IN ({placeholders})", (workspace, *batch_rels))
                    if all_rels:
                        self._delete_chunk_fts_paths(con, workspace, all_rels)
                    _check_rag_publish_budget(
                        started_at=publish_started, stage="delete_old_rows",
                        budget_seconds=publish_budget_seconds,
                    )
                    con.executemany(
                        "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
                        chunks_to_insert,
                    )
                    _check_rag_publish_budget(
                        started_at=publish_started, stage="insert_chunks",
                        budget_seconds=publish_budget_seconds,
                    )
                    if structural:
                        con.executemany("INSERT INTO rag_structural_spans VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", [
                            structural_span_row(workspace, i, span)
                            for item in file_data for i, span in enumerate(item["structural_spans"])])
                    if fts_exists:
                        self._insert_chunk_fts_rows(
                            con,
                            [(c[0], c[1], c[2], c[4]) for c in chunks_to_insert],
                        )
                    elif structural:
                        raise RuntimeError("managed structural raw lexical index unavailable")
                    _check_rag_publish_budget(
                        started_at=publish_started, stage="insert_fts",
                        budget_seconds=publish_budget_seconds,
                    )
                    con.executemany(
                        "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) VALUES(?,?,?,?,?,?,?,?,?)",
                        files_to_insert,
                    )
                    _check_rag_publish_budget(
                        started_at=publish_started, stage="insert_files",
                        budget_seconds=publish_budget_seconds,
                    )
                    if structural:
                        con.executemany(
                            "INSERT OR REPLACE INTO content_rag_chunks "
                            "(content_hash,embedding_space,chunk_index,chunk_text,embedding_blob,created_at) VALUES(?,?,?,?,?,?)",
                            [(item["cache_hash"], record["embedding_space"], number,
                              item["embedding_inputs"][number], record["embedding"], time.time())
                             for item in file_data for number, record in enumerate(item["records"])])
                        _check_rag_publish_budget(
                            started_at=publish_started, stage="insert_structural_content_cas",
                            budget_seconds=publish_budget_seconds,
                        )
                    else:
                        for i in range(0, len(all_rels), 500):
                            batch_rels = all_rels[i:i + 500]
                            placeholders = ",".join("?" for _ in batch_rels)
                            con.execute(
                                "INSERT OR REPLACE INTO content_rag_chunks "
                                "(content_hash,embedding_space,chunk_index,chunk_text,embedding_blob,created_at) "
                                "SELECT f.content_hash,c.embedding_space,c.chunk_no,c.text,c.embedding,? "
                                "FROM chunks c JOIN files f ON f.workspace=c.workspace AND f.path=c.path "
                                f"WHERE c.workspace=? AND c.path IN ({placeholders}) "
                                "AND c.embedding IS NOT NULL AND length(c.embedding)>0 AND c.embedding_space<>'' "
                                "AND NOT (typeof(c.embedding)='text' AND trim(c.embedding)='[]') "
                                "AND NOT (typeof(c.embedding)='blob' AND c.embedding=X'5B5D')",
                                (time.time(), workspace, *batch_rels),
                            )
                            _check_rag_publish_budget(
                                started_at=publish_started, stage="insert_content_cas",
                                budget_seconds=publish_budget_seconds,
                            )
                    for rel in set(deleted_paths or []) | policy_deleted:
                        con.execute(
                            "DELETE FROM project_file_owners WHERE workspace=? AND root=? AND path=?",
                            (workspace, str(root_path), str(rel).replace("\\", "/")),
                        )
                    con.executemany(
                        "INSERT OR IGNORE INTO project_file_owners(workspace,root,path) VALUES(?,?,?)",
                        [(workspace, str(root_path), rel) for rel in processed_paths],
                    )
                    _check_rag_publish_budget(
                        started_at=publish_started, stage="update_project_file_owners",
                        budget_seconds=publish_budget_seconds,
                    )
                    stale_vectors = con.execute(
                        """SELECT 1 FROM chunks WHERE workspace=?
                           AND embedding IS NOT NULL AND length(embedding)>0
                           AND NOT (typeof(embedding)='text' AND trim(embedding)='[]')
                           AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')
                           AND COALESCE(embedding_space,'')<>? LIMIT 1""",
                        (workspace, embedding_space),
                    ).fetchone() if embedding_space else None
                    if embedding_space and stale_vectors is None:
                        self._store_workspace_embedding_space(con, workspace, embedding_space)
                    if reindex_target:
                        target_key = self._workspace_reindex_target_key(workspace)
                        if reindex_target == embedding_space and stale_vectors is None:
                            con.execute(
                                "DELETE FROM rag_meta WHERE key=? AND value=?",
                                (target_key, reindex_target),
                            )
                        elif embedding_space and reindex_target != embedding_space:
                            con.execute(
                                "UPDATE rag_meta SET value=? WHERE key=? AND value=?",
                                (embedding_space, target_key, reindex_target),
                            )
                    elif stale_vectors is not None and batch_embedding_space:
                        # The observed batch identity is authoritative. Pin it as
                        # the migration target while older vectors remain, so
                        # readers keep the committed space until reindex ends.
                        con.execute(
                            "INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                            (self._workspace_reindex_target_key(workspace), batch_embedding_space),
                        )
                    if initialize_chunker_version:
                        self._store_workspace_chunker_version(con, workspace)
                    elif not self._workspace_chunker_index_is_current(con, workspace):
                        # Record only files whose new chunks were published in
                        # this transaction. Never promote a mixed workspace.
                        con.executemany(
                            """INSERT OR REPLACE INTO rag_file_chunker_versions
                               (workspace,path,source_hash,version) VALUES(?,?,?,?)""",
                            [(workspace, item["rel"], item["file_hash"], self._rag_chunker_version())
                             for item in file_data],
                        )
                        con.executemany(
                            "DELETE FROM rag_file_chunker_versions WHERE workspace=? AND path=?",
                            [(workspace, rel) for rel in deleted_unique],
                        )
                        self._finish_file_chunker_migration(con, workspace)
                    uncertainty_changed = self._update_workspace_read_uncertainty(
                        con, workspace,
                        uncertain_paths=read_uncertain_paths,
                        clear_paths=set(all_rels),
                        bump_generation=False,
                    )
                    if all_rels or uncertainty_changed:
                        self._bump_workspace_index_generation(con, workspace)
                    _check_rag_publish_budget(
                        started_at=publish_started, stage="update_workspace_metadata",
                        budget_seconds=publish_budget_seconds,
                    )
                    # Source files can change while the SQLite writes run.
                    # Recheck before commit for every index type so a stale
                    # snapshot cannot become visible after this transaction.
                    assert_current_sources()

            try:
                retry_busy(
                    publish,
                    retries=self._sqlite_write_retries,
                    base_delay_seconds=min(0.25, max(0.01, self._sqlite_busy_seconds / 10.0)),
                )
            except RAGIndexStopped as exc:
                return dict(exc.result, workspace=workspace, processed_paths=[])
            except _RAGSourceChangedBeforePublish as exc:
                stale = set(exc.paths)
                self._publish_workspace_read_uncertainty(workspace, stale)
                return {
                    "success": False, "retryable": True, "workspace": workspace,
                    "error": "source_changed_before_publish",
                    "stale_source_paths": exc.paths,
                    "read_uncertain_paths": sorted(read_uncertain_paths | stale),
                }
            except _RAGLanguageProvenanceChanged as exc:
                return {
                    "success": False, "workspace": workspace, "status_code": 409,
                    "error_code": "language_provenance_changed_before_publish",
                    "error": str(exc), "stale_language_paths": exc.paths,
                    "retryable": False, "terminal": True,
                }
            except _RAGDeletionOwnershipConflict:
                return {
                    "success": False, "workspace": workspace, "error_code": "rag_path_ownership_conflict",
                    "error": "RAG path belongs to another source; existing rows were preserved",
                    "retryable": False, "terminal": True,
                }
            except _RAGDeletedPathChanged as exc:
                return {
                    "success": False, "workspace": workspace,
                    "error_code": "deleted_path_changed_before_publish",
                    "error": str(exc), "stale_paths": [exc.path],
                    "retryable": True, "terminal": False,
                }
            except Exception as exc:
                timed_out = isinstance(exc, TimeoutError)
                retryable = is_busy_error(exc) or timed_out
                result = {
                    "success": False, "workspace": workspace,
                    "error": "publish_failed",
                    "error_code": ("rag_publish_timeout" if timed_out else
                                   "rag_workspace_busy" if retryable else "publish_failed"),
                    "status_code": 503 if retryable else 500,
                    "terminal": not retryable,
                    "retryable": retryable,
                    "failure_kind": type(exc).__name__[:64],
                    **({"retry_after_seconds": 5} if retryable else {}),
                }
                if isinstance(exc, TimeoutError):
                    # The next scheduled step rechecks persistent source identity.
                    # Never treat pre-commit processed_paths as publication evidence.
                    result.update(error_detail=str(exc), timed_out=True, retryable=True)
                return result

        language_reindex_required = sorted(
            item["rel"] for item in file_data if item["provenance_changed"] and item["route"] is None
        )
        unqualified_paths = sorted(preserved_vectors | {
            item["rel"] for item in file_data
            if item["route"] is None and any(not record["embedding"] for record in item["records"])
        })
        if chunker_reindex_required:
            with closing(self._connect()) as con:
                chunker_reindex_required = not self._workspace_chunker_index_is_current(con, workspace)
        return {
            "success": True, "workspace": workspace, "preempted": False,
            "embedding_space_id": embedding_space,
            "embedding_space_resolved": embedding_space_resolved,
            "degraded": lexical_only or bool(language_reindex_required) or bool(unqualified_paths),
            "retrieval_mode": "lexical_only" if lexical_only else "semantic",
            "fallback": "embedding_route_unavailable" if lexical_only or language_reindex_required or unqualified_paths else None,
            "processed_paths": processed_paths, "embedded_chunks": embedded_chunks,
            "reused_chunks": reused_chunks,
            "language_reindex_required": language_reindex_required,
            "unqualified_paths": unqualified_paths,
            "remaining_changed_paths": deferred_paths,
            "policy_deleted_paths": sorted(policy_deleted),
            "read_uncertain_paths": sorted(read_uncertain_paths),
            "reindex_required": chunker_reindex_required,
            **({"processed_source_sha256": {
                    item["rel"]: item["structural_source_sha256"] if structural else item["inventory_source_sha256"]
                    for item in file_data}}
               if structural or expected_source_sha256 is not None else {}),
            **({"inventory_stale_paths": sorted(inventory_stale_paths)}
               if expected_source_sha256 is not None else {}),
        }

