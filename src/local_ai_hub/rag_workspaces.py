from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
from typing import Any

from .cache import stable_hash
from .json_utils import dumps as json_dumps
from .rag_outcomes import unconfirmed_embedding_result
from .rag_index import RAGIndexMixin, RAGWorkspaceBindingConflict, _decode_workspace_read_uncertainty
from .rag_chunking import _fragment_hash, _serialize_embedding
from .rag_constants import _INDEX_EMBED_BATCH_SIZE
from .scheduler import QueueFullError
from .sqlite_support import is_busy_error, retry_busy, write_transaction


RAGStore = None


class _RAGDocumentOwnershipConflict(RuntimeError):
    pass


class _RAGDocumentProvenanceChanged(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class OriginalDocumentSourceReceipt:
    """Safe metadata receipt for one exact original document submission."""

    schema: str
    workspace: str
    path: str
    root_path_sha256: str
    source_id: str
    generation: int
    raw_content_sha256: str
    indexed_input_sha256: str
    content_bytes: int
    updated_at_ns: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "workspace": self.workspace,
            "path": self.path,
            "root_path_sha256": self.root_path_sha256,
            "source_id": self.source_id,
            "generation": self.generation,
            "raw_content_sha256": self.raw_content_sha256,
            "indexed_input_sha256": self.indexed_input_sha256,
            "content_bytes": self.content_bytes,
            "updated_at_ns": self.updated_at_ns,
        }


def _canonical_source_key(value: Any) -> bool:
    return type(value) is str and bool(value) and value == value.strip() and "\x00" not in value


def _original_document_source_id(root_path_sha256: str, workspace: str, path: str) -> str:
    if (type(root_path_sha256) is not str or re.fullmatch(r"[a-f0-9]{64}", root_path_sha256) is None
            or type(workspace) is not str or not workspace
            or type(path) is not str or not path):
        raise ValueError("Original document source identity is invalid")
    identity = "\0".join((root_path_sha256, workspace, path)).encode("utf-8")
    return "ragdoc:" + hashlib.sha256(identity).hexdigest()


def _write_original_document_source(
    con: sqlite3.Connection, *, root_path_sha256: str, workspace: str, path: str,
    raw_content: str, indexed_input: str, title: str, metadata_json: str,
) -> OriginalDocumentSourceReceipt:
    """Store one bounded original source per document in the publish transaction."""
    source_id = _original_document_source_id(root_path_sha256, workspace, path)
    raw_bytes = raw_content.encode("utf-8")
    raw_digest = hashlib.sha256(raw_bytes).hexdigest()
    indexed_digest = hashlib.sha256(indexed_input.encode("utf-8")).hexdigest()
    con.execute("""
        CREATE TABLE IF NOT EXISTS rag_original_sources (
            workspace TEXT NOT NULL,
            path TEXT NOT NULL,
            root_path_sha256 TEXT NOT NULL,
            source_id TEXT NOT NULL,
            generation INTEGER NOT NULL CHECK(typeof(generation)='integer' AND generation>0),
            raw_content_sha256 TEXT NOT NULL,
            indexed_input_sha256 TEXT NOT NULL,
            raw_content TEXT NOT NULL,
            title TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            content_bytes INTEGER NOT NULL CHECK(typeof(content_bytes)='integer' AND content_bytes>=0),
            updated_at_ns INTEGER NOT NULL CHECK(typeof(updated_at_ns)='integer' AND updated_at_ns>0),
            PRIMARY KEY(workspace,path),
            UNIQUE(workspace,source_id)
        )
    """)
    con.execute("""
        CREATE TRIGGER IF NOT EXISTS rag_original_sources_delete_document
        AFTER DELETE ON rag_documents
        BEGIN
            DELETE FROM rag_original_sources
             WHERE workspace=OLD.workspace AND path=OLD.path;
        END
    """)
    previous = con.execute("""
        SELECT root_path_sha256,source_id,generation,raw_content_sha256,indexed_input_sha256,
               raw_content,title,metadata_json,content_bytes,updated_at_ns
          FROM rag_original_sources WHERE workspace=? AND path=?
    """, (workspace, path)).fetchone()
    if previous is not None and (previous[0] != root_path_sha256 or previous[1] != source_id):
        raise RuntimeError("Original document source root binding changed")
    unchanged = previous is not None and (
        previous[3] == raw_digest and previous[4] == indexed_digest
        and previous[5] == raw_content and previous[6] == title and previous[7] == metadata_json
        and previous[8] == len(raw_bytes)
    )
    if unchanged:
        generation = int(previous[2])
        updated_at_ns = int(previous[9])
    else:
        generation = int(previous[2]) + 1 if previous is not None else 1
        updated_at_ns = max(time.time_ns(), int(previous[9]) + 1 if previous is not None else 1)
    con.execute("""
        INSERT INTO rag_original_sources(
            workspace,path,root_path_sha256,source_id,generation,raw_content_sha256,
            indexed_input_sha256,raw_content,title,metadata_json,content_bytes,updated_at_ns
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(workspace,path) DO UPDATE SET
            root_path_sha256=excluded.root_path_sha256, source_id=excluded.source_id,
            generation=excluded.generation, raw_content_sha256=excluded.raw_content_sha256,
            indexed_input_sha256=excluded.indexed_input_sha256, raw_content=excluded.raw_content,
            title=excluded.title, metadata_json=excluded.metadata_json,
            content_bytes=excluded.content_bytes, updated_at_ns=excluded.updated_at_ns
    """, (workspace, path, root_path_sha256, source_id, generation, raw_digest, indexed_digest,
          raw_content, title, metadata_json, len(raw_bytes), updated_at_ns))
    return OriginalDocumentSourceReceipt(
        schema="hub-rag-original-document-source/1", workspace=workspace,
        path=path,
        root_path_sha256=root_path_sha256, source_id=source_id, generation=generation,
        raw_content_sha256=raw_digest, indexed_input_sha256=indexed_digest,
        content_bytes=len(raw_bytes), updated_at_ns=updated_at_ns,
    )


class RAGWorkspaceMixin(RAGIndexMixin):
    def workspace_names(self, query: str = "") -> list[str]:
        """List workspace identities without reading document or vector payloads."""
        query = query.strip().casefold()
        if len(query) > 256 or any(ord(char) < 32 for char in query):
            raise ValueError("workspace query is invalid")
        with closing(self._connect()) as con:
            names = [str(row[0]) for row in con.execute(
                "SELECT DISTINCT workspace FROM chunks ORDER BY workspace"
            )]
        return [name for name in names if query in name.casefold()]

    def workspace_listing(self, names: list[str]) -> list[dict[str, Any]]:
        """Count only the requested workspace page."""
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            return self._workspace_listing(con, names)

    @staticmethod
    def _workspace_listing(con: sqlite3.Connection, names: list[str]) -> list[dict[str, Any]]:
        result = []
        has_counts = any(row[1] == "chunk_count" for row in con.execute("PRAGMA table_info(files)"))
        for start in range(0, len(names), 400):
            batch = names[start:start + 400]
            placeholders = ",".join("?" for _ in batch)
            # File metadata stores the committed chunk count. Older rows use -1.
            counts = {row[0]: (row[1], row[2], row[3]) for row in con.execute(
                f"""SELECT workspace, SUM(chunk_count), SUM(chunk_count > 0),
                    SUM(chunk_count < 0) FROM files WHERE workspace IN ({placeholders})
                    GROUP BY workspace""", batch,
            )} if has_counts else {}
            for name in batch:
                count, files, unknown = counts.get(name, (0, 0, 1))
                if unknown:
                    count, files = con.execute(
                        "SELECT COUNT(*), COUNT(DISTINCT path) FROM chunks WHERE workspace=?",
                        (name,),
                    ).fetchone()
                result.append({"workspace": name, "chunks": count, "files": files})
        return result

    def list_workspaces(
        self, limit: int, offset: int, query: str = "",
    ) -> tuple[list[dict[str, Any]], int]:
        _, rows, total = self._workspace_page(limit, offset, query, set())
        return rows, total

    def _workspace_page(
        self, limit: int, offset: int, query: str, active: set[str],
    ) -> tuple[list[str], list[dict[str, Any]], int]:
        """Merge routed names before pagination and count local rows in the same snapshot."""
        query = query.strip().casefold()
        if len(query) > 256 or any(ord(char) < 32 for char in query):
            raise ValueError("workspace query is invalid")
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            names = [str(row[0]) for row in con.execute(
                "SELECT DISTINCT workspace FROM chunks ORDER BY workspace"
            )]
            matching = [name for name in names if query in name.casefold()]
            if active:
                matching = sorted(set(matching) | active)
            page = matching[offset:offset + limit]
            local = [name for name in page if name not in active]
            return page, self._workspace_listing(con, local), len(matching)

    def workspace_stats(
        self, workspaces: list[str], *, include_vector_coverage: bool = True,
        _connection: Any = None,
    ) -> dict[str, dict[str, Any]]:
        """Return persisted file, chunk, and metadata coverage for workspaces."""
        selected = list(dict.fromkeys(str(workspace) for workspace in workspaces if str(workspace)))
        if not selected:
            return {}
        if _connection is None:
            # Pin counts, generation and uncertainty across every SQL batch.
            with closing(self._connect()) as con:
                con.execute("BEGIN")
                return self._workspace_stats_snapshot(con, selected, include_vector_coverage)
        # Structural metadata views borrow only workspace_stats, without a store owner.
        return RAGWorkspaceMixin._workspace_stats_snapshot(self, _connection, selected, include_vector_coverage)

    def _workspace_stats_snapshot(
        self, con: Any, selected: list[str], include_vector_coverage: bool,
    ) -> dict[str, dict[str, Any]]:
        counts: dict[str, dict[str, int | None]] = {}
        # Inventory counts can use covering indexes without reading embedding payloads.
        vector_counts = (
            "SUM(CASE WHEN embedding IS NOT NULL AND length(embedding)>0 AND trim(embedding) NOT IN ('','[]') "
            "AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D') THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN embedding IS NULL OR length(embedding)=0 OR trim(embedding) IN ('','[]') "
            "OR (typeof(embedding)='blob' AND embedding=X'5B5D') THEN 1 ELSE 0 END)"
            if include_vector_coverage else "0, 0"
        )
        for offset in range(0, len(selected), 400):
            batch = selected[offset : offset + 400]
            placeholders = ",".join("?" for _ in batch)
            metadata_keys = [
                key
                for workspace in batch
                for key in (
                    self._workspace_index_generation_key(workspace),
                    self._workspace_read_uncertainty_key(workspace),
                )
            ]
            metadata_placeholders = ",".join("?" for _ in metadata_keys)
            rows = con.execute(
                f"""SELECT workspace, 'files', COUNT(*), COUNT(DISTINCT path), 0, 0
                    FROM files WHERE workspace IN ({placeholders}) GROUP BY workspace
                    UNION ALL
                    SELECT workspace, 'chunks', COUNT(*), COUNT(DISTINCT path),
                           {vector_counts}
                    FROM chunks WHERE workspace IN ({placeholders}) GROUP BY workspace""",
                (*batch, *batch),
            ).fetchall()
            metadata_rows = con.execute(
                f"SELECT key, value FROM rag_meta WHERE key IN ({metadata_placeholders})",
                metadata_keys,
            ).fetchall()
            for row in rows:
                workspace = str(row[0])
                stats = counts.setdefault(workspace, {})
                if row[1] == "files":
                    stats["files"] = int(row[2])
                else:
                    chunks = int(row[2])
                    stats["chunks"] = chunks
                    stats["chunked_files"] = int(row[3])
                    if include_vector_coverage:
                        stats["vector_chunks"] = int(row[4] or 0)
                        stats["empty_chunks"] = int(row[5] or 0)
                        stats["fully_indexed"] = chunks > 0 and stats["empty_chunks"] == 0
            metadata = {str(row[0]): row[1] for row in metadata_rows}
            for workspace in batch:
                stats = counts.setdefault(workspace, {})
                generation_key = self._workspace_index_generation_key(workspace)
                uncertainty_key = self._workspace_read_uncertainty_key(workspace)
                coverage_observed = (
                    "files" in stats or "chunks" in stats
                    or generation_key in metadata or uncertainty_key in metadata
                )
                stats["coverage_observed"] = coverage_observed
                if include_vector_coverage:
                    if coverage_observed:
                        stats.setdefault("vector_chunks", 0)
                        stats.setdefault("empty_chunks", 0)
                generation = metadata.get(generation_key)
                if generation is None:
                    # Missing metadata is the legacy generation-zero baseline.
                    stats["index_generation"] = 0
                else:
                    try:
                        parsed_generation = int(generation)
                        stats["index_generation"] = parsed_generation if parsed_generation >= 0 else None
                    except (TypeError, ValueError):
                        stats["index_generation"] = None
                uncertain_count = len(_decode_workspace_read_uncertainty(metadata.get(uncertainty_key)))
                if uncertain_count:
                    stats["read_uncertain_files"] = uncertain_count
        return counts

    def docset_index(
        self, name: str, *, root: str,
        document_languages: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        """Index an offline library or API documentation directory under a named docset workspace."""
        clean_name = str(name or "").strip().lower().replace(" ", "_")
        if not clean_name:
            return {"success": False, "error": "docset name is required"}
        return self.index(
            root, workspace=f"docset:{clean_name}", document_languages=document_languages,
        )

    def docset_search(
        self, name: str, *, query: str, top_k: int = 8,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Search an indexed offline library or API docset."""
        clean_name = str(name or "").strip().lower().replace(" ", "_")
        if not clean_name:
            return {"success": False, "error": "docset name is required"}
        return self.search(
            query, workspace=f"docset:{clean_name}", top_k=top_k,
            language=language,
        )

    def _prepare_ingest_workspace(self, *, root: str, workspace: str) -> tuple[Path, str]:
        if type(root) is not str or not root or root != root.strip() or "\x00" in root:
            raise ValueError("RAG ingestion requires a canonical repository root")
        try:
            root_path = Path(root).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("RAG ingestion root must be an existing repository directory") from exc
        if (
            not root_path.is_dir()
            or Path(root).is_symlink()
            or os.path.normcase(str(Path(root).absolute())) != os.path.normcase(str(root_path))
        ):
            raise ValueError("RAG ingestion root must be a real canonical directory")
        self.require_workspace_root(workspace=workspace, root=str(root_path))
        return root_path, workspace

    def _publish_ingest_workspace_binding(self, root: Path, workspace: str) -> None:
        project_context = self.project_context(root)
        self._sync_workspace_project_policy_identity(root, workspace, project_context)

    @staticmethod
    def _confined_diagram_path(root: Path, image_path: str) -> Path:
        if type(image_path) is not str or not image_path or image_path != image_path.strip() or "\x00" in image_path:
            raise ValueError("diagram image_path must be a canonical non-empty path")
        candidate = Path(image_path).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate = Path(os.path.abspath(candidate))
        try:
            relative = candidate.relative_to(root)
        except ValueError as exc:
            raise ValueError("diagram image must be inside the authorized repository root") from exc
        if not relative.parts:
            raise ValueError("diagram image path must identify a file inside the repository root")
        current = root
        final_stat: os.stat_result | None = None
        for part in relative.parts:
            current = current / part
            try:
                final_stat = current.lstat()
            except OSError as exc:
                raise ValueError("diagram image must exist inside the repository root") from exc
            if stat.S_ISLNK(final_stat.st_mode) or bool(
                getattr(final_stat, "st_file_attributes", 0) & 0x400
            ):
                raise ValueError("diagram image paths cannot contain symlinks or reparse points")
        if final_stat is None or not stat.S_ISREG(final_stat.st_mode):
            raise ValueError("diagram image path must identify a regular file")
        return candidate

    @staticmethod
    def _safe_open_diagram(root: Path, path: Path) -> tuple[int, os.stat_result]:
        try:
            parts = path.relative_to(root).parts
        except ValueError as exc:
            raise ValueError("diagram image must be inside the authorized repository root") from exc
        if not parts or any(part in ("", ".", "..") for part in parts):
            raise ValueError("diagram image path must identify a file inside the repository root")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        if os.name == "nt":
            # Windows' os.open follows junctions. Validate the final name of the
            # opened handle before reading; a path-based recheck can race again.
            fd = os.open(path, flags)
        else:
            nofollow = getattr(os, "O_NOFOLLOW", None)
            directory = getattr(os, "O_DIRECTORY", None)
            nonblock = getattr(os, "O_NONBLOCK", None)
            if (nofollow is None or directory is None or nonblock is None
                    or os.open not in os.supports_dir_fd):
                raise ValueError("secure diagram path traversal is unavailable")
            directory_flags = flags | directory | nofollow
            directory_fd = os.open(root, directory_flags)
            try:
                for part in parts[:-1]:
                    next_fd = os.open(part, directory_flags, dir_fd=directory_fd)
                    os.close(directory_fd)
                    directory_fd = next_fd
                # An attacker can replace the checked regular file with a FIFO;
                # do not block waiting for its writer before fstat rejects it.
                fd = os.open(parts[-1], flags | nofollow | nonblock, dir_fd=directory_fd)
            finally:
                os.close(directory_fd)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400):
                raise ValueError("diagram image path must identify a regular file without symlinks or reparse points")
            if os.name == "nt":
                import ctypes
                import msvcrt
                from ctypes import wintypes

                get_final = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
                get_final.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
                get_final.restype = wintypes.DWORD
                buffer = ctypes.create_unicode_buffer(32768)
                length = get_final(msvcrt.get_osfhandle(fd), buffer, len(buffer), 0)
                if not length or length >= len(buffer):
                    raise ValueError("cannot verify opened diagram path")
                actual = buffer.value
                if actual.startswith("\\\\?\\UNC\\"):
                    actual = "\\\\" + actual[8:]
                elif actual.startswith("\\\\?\\"):
                    actual = actual[4:]
                if os.path.normcase(os.path.normpath(actual)) != os.path.normcase(os.path.normpath(str(path))):
                    raise ValueError("opened diagram path differs from authorized path")
            return fd, st
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise

    def _read_original_document_source(self, receipt: dict[str, Any]) -> dict[str, Any] | None:
        """Return original text only for the current, fully verified receipt generation."""
        required = {
            "schema", "workspace", "path", "root_path_sha256", "source_id", "generation",
            "raw_content_sha256", "indexed_input_sha256", "content_bytes", "updated_at_ns",
        }
        if (type(receipt) is not dict or set(receipt) != required
                or receipt.get("schema") != "hub-rag-original-document-source/1"
                or not _canonical_source_key(receipt["workspace"])
                or not _canonical_source_key(receipt["path"])
                or type(receipt["source_id"]) is not str
                or any(type(receipt[key]) is not str or re.fullmatch(r"[a-f0-9]{64}", receipt[key]) is None
                       for key in ("root_path_sha256", "raw_content_sha256", "indexed_input_sha256"))
                or type(receipt["generation"]) is not int or receipt["generation"] <= 0
                or type(receipt["content_bytes"]) is not int or receipt["content_bytes"] < 0
                or type(receipt["updated_at_ns"]) is not int or receipt["updated_at_ns"] < 1):
            return None
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            table = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rag_original_sources'"
            ).fetchone()
            if table is None:
                return None
            rows = con.execute("""
                SELECT path,root_path_sha256,source_id,generation,raw_content_sha256,indexed_input_sha256,
                       raw_content,title,metadata_json,content_bytes,updated_at_ns
                  FROM rag_original_sources WHERE workspace=? AND source_id=? LIMIT 2
            """, (receipt["workspace"], receipt["source_id"])).fetchall()
        if len(rows) != 1:
            return None
        row = rows[0]
        path, root_path_sha256, source_id, generation, raw_digest, indexed_digest, raw_content, title, metadata_json, content_bytes, updated_at_ns = row
        if (path != receipt["path"] or root_path_sha256 != receipt["root_path_sha256"]
                or source_id != _original_document_source_id(root_path_sha256, receipt["workspace"], path)
                or type(generation) is not int or generation != receipt["generation"]
                or raw_digest != receipt["raw_content_sha256"]
                or indexed_digest != receipt["indexed_input_sha256"]
                or type(content_bytes) is not int or content_bytes != receipt["content_bytes"]
                or type(updated_at_ns) is not int or updated_at_ns != receipt["updated_at_ns"]
                or type(raw_content) is not str or type(title) is not str or type(metadata_json) is not str):
            return None
        raw_bytes = raw_content.encode("utf-8")
        if hashlib.sha256(raw_bytes).hexdigest() != raw_digest or len(raw_bytes) != content_bytes:
            return None
        try:
            metadata = json.loads(metadata_json)
        except (TypeError, ValueError):
            return None
        if type(metadata) is not dict:
            return None
        indexed_parts = [f"Title: {title}"]
        if metadata:
            indexed_parts.append(f"Metadata: {metadata_json}")
        indexed_parts.append(f"Content:\n{raw_content.strip()}")
        indexed_input = "\n".join(indexed_parts)
        if hashlib.sha256(indexed_input.encode("utf-8")).hexdigest() != indexed_digest:
            return None
        return {
            "receipt": dict(receipt), "raw_content": raw_content,
            "title": title, "metadata_json": metadata_json, "indexed_input": indexed_input,
        }

    def list_original_document_source_receipts(
        self, workspace: str, *, standalone_only: bool = True,
    ) -> dict[str, Any]:
        """List verified original-source receipt metadata without returning content."""
        unknown = {"status": "unknown", "count": None, "receipts": None,
                  "reason": "original_source_inventory_unavailable"}
        if not _canonical_source_key(workspace) or type(standalone_only) is not bool:
            return {**unknown, "reason": "original_source_inventory_request_invalid"}

        required_columns = {
            "rag_documents": {"workspace", "path"},
            "project_file_owners": {"workspace", "path"},
            "rag_original_sources": {
                "workspace", "path", "root_path_sha256", "source_id", "generation",
                "raw_content_sha256", "indexed_input_sha256", "content_bytes", "updated_at_ns",
            },
        }
        try:
            with closing(self._connect()) as con:
                con.execute("BEGIN")
                for table, columns in required_columns.items():
                    table_row = con.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                    ).fetchone()
                    if table_row is None:
                        return {**unknown, "reason": "original_source_inventory_schema_unavailable"}
                    present = {row[1] for row in con.execute(f'PRAGMA table_info("{table}")')}
                    if not columns.issubset(present):
                        return {**unknown, "reason": "original_source_inventory_schema_invalid"}

                ownership_filter = "" if not standalone_only else """
                    AND NOT EXISTS (
                        SELECT 1 FROM project_file_owners AS o
                         WHERE o.workspace=d.workspace AND o.path=d.path
                    )
                """
                rows = con.execute(f"""
                    SELECT d.path, s.root_path_sha256, s.source_id, s.generation,
                           s.raw_content_sha256, s.indexed_input_sha256,
                           s.content_bytes, s.updated_at_ns
                      FROM rag_documents AS d
                      LEFT JOIN rag_original_sources AS s
                        ON s.workspace=d.workspace AND s.path=d.path
                     WHERE d.workspace=? {ownership_filter}
                     ORDER BY d.path
                """, (workspace,)).fetchall()

            receipts: list[dict[str, Any]] = []
            seen_paths: set[str] = set()
            seen_ids: set[str] = set()
            for row in rows:
                (path, root_digest, source_id, generation, raw_digest, indexed_digest,
                 content_bytes, updated_at_ns) = row
                if (not _canonical_source_key(path) or path in seen_paths
                        or type(root_digest) is not str
                        or re.fullmatch(r"[a-f0-9]{64}", root_digest) is None
                        or type(source_id) is not str
                        or type(generation) is not int or generation < 1
                        or type(raw_digest) is not str
                        or re.fullmatch(r"[a-f0-9]{64}", raw_digest) is None
                        or type(indexed_digest) is not str
                        or re.fullmatch(r"[a-f0-9]{64}", indexed_digest) is None
                        or type(content_bytes) is not int or content_bytes < 0
                        or type(updated_at_ns) is not int or updated_at_ns < 1
                        or source_id in seen_ids):
                    return {**unknown, "reason": "original_source_inventory_receipt_invalid"}
                try:
                    expected_id = _original_document_source_id(root_digest, workspace, path)
                except ValueError:
                    return {**unknown, "reason": "original_source_inventory_receipt_invalid"}
                if source_id != expected_id:
                    return {**unknown, "reason": "original_source_inventory_receipt_invalid"}
                seen_paths.add(path)
                seen_ids.add(source_id)
                receipts.append({
                    "schema": "hub-rag-original-document-source/1",
                    "workspace": workspace,
                    "path": path,
                    "root_path_sha256": root_digest,
                    "source_id": source_id,
                    "generation": generation,
                    "raw_content_sha256": raw_digest,
                    "indexed_input_sha256": indexed_digest,
                    "content_bytes": content_bytes,
                    "updated_at_ns": updated_at_ns,
                })
            return {"status": "verified", "count": len(receipts),
                    "receipts": receipts, "reason": "complete"}
        except sqlite3.Error:
            return unknown

    def _require_nomic_document_namespace(self) -> None:
        from .nomic_retrieval_config import nomic_cuda_retrieval_space_id
        nomic_cuda_retrieval_space_id(self.config)

    def ingest_document(
        self,
        *,
        root: str,
        workspace: str,
        content: str,
        title: str = "",
        metadata: dict[str, Any] | None = None,
            ) -> dict[str, Any]:
        """Ingest raw document or specification content into a RAG workspace."""
        native_nomic = self._nomic_index_selected()

        def nomic_pending(reason="nomic_retrieval_qualification_unavailable"):
            return {"success": False, "workspace": workspace, "error_code": reason,
                    "index_preserved": True, "degraded": True, "terminal": True,
                    "retryable": False}

        if native_nomic:
            try:
                self._require_nomic_document_namespace()
            except (AttributeError, KeyError, TypeError, ValueError):
                return nomic_pending()
        try:
            _root_path, clean_ws = self._prepare_ingest_workspace(
                root=root, workspace=workspace
            )
        except RAGWorkspaceBindingConflict as exc:
            return {
                "success": False, "workspace": workspace,
                "error_code": "rag_workspace_binding_conflict",
                "error": str(exc), "status_code": 409,
                "terminal": True, "retryable": False,
            }
        except PermissionError:
            return {
                "success": False, "workspace": workspace,
                "error_code": "permission_denied", "error": "RAG workspace access denied",
                "status_code": 403, "terminal": True, "retryable": False,
            }
        except ValueError as exc:
            return {
                "success": False, "workspace": workspace,
                "error_code": "invalid_rag_workspace", "error": str(exc),
                "status_code": 400, "terminal": True, "retryable": False,
            }
        except Exception as exc:
            if is_busy_error(exc):
                return {
                    "success": False, "workspace": workspace,
                    "error_code": "rag_workspace_busy", "error": "RAG workspace is busy",
                    "status_code": 503, "terminal": False, "retryable": True,
                    "retry_after_seconds": 5,
                }
            return {
                "success": False, "workspace": workspace,
                "error_code": "rag_workspace_prepare_failed",
                "error": "RAG workspace preparation failed",
                "failure_kind": type(exc).__name__[:64],
                "status_code": 500, "terminal": True, "retryable": False,
            }
        if type(content) is not str:
            return {
                "success": False, "error_code": "invalid_document_content",
                "error": "document content must be text", "terminal": True,
                "retryable": False,
            }
        raw_text = content
        rag_cfg = self.config.get("rag", {})
        max_bytes = max(0, int(rag_cfg.get("max_file_bytes", 2_000_000)))
        content_bytes = len(raw_text.encode("utf-8"))
        if content_bytes > max_bytes:
            return {
                "success": False,
                "error": "document content exceeds configured file size limit",
                "content_bytes": content_bytes,
                "max_file_bytes": max_bytes,
            }
        clean_text = raw_text.strip()
        if not clean_text:
            return {"success": False, "error": "content is required"}

        doc_metadata = metadata if isinstance(metadata, dict) else {}
        try:
            document_language = self._document_language(doc_metadata.get("language"))
        except ValueError as exc:
            return {"success": False, "error_code": "invalid_document_language", "error": str(exc), "terminal": True, "retryable": False}
        doc_title = str(title or "").strip() or str(doc_metadata.get("title") or "").strip() or f"doc_{_fragment_hash(clean_text)[:8]}"
        doc_path = f"doc:{doc_title}"
        if not _canonical_source_key(doc_path):
            return {"success": False, "error_code": "invalid_document_title",
                    "error": "document title contains a null character", "terminal": True, "retryable": False}
        source_root_sha256 = hashlib.sha256(os.path.normcase(str(_root_path)).encode("utf-8")).hexdigest()
        source_metadata_json = json_dumps(doc_metadata, sort_keys=True, default=str)

        index_parts = [f"Title: {doc_title}"]
        if doc_metadata:
            index_parts.append(f"Metadata: {json_dumps(doc_metadata, sort_keys=True, default=str)}")
        index_parts.append(f"Content:\n{clean_text}")
        indexed_bytes = sum(len(part.encode("utf-8")) for part in index_parts) + len(index_parts) - 1
        if indexed_bytes > max_bytes:
            return {
                "success": False,
                "error": "indexed document exceeds configured file size limit",
                "indexed_bytes": indexed_bytes,
                "max_file_bytes": max_bytes,
            }
        indexed_text = "\n".join(index_parts)
        document_content_hash = _fragment_hash(indexed_text)
        document_language, embedding_route = self._embedding_document_route(document_language)
        def current_nomic_route():
            return (self._nomic_index_selected() == native_nomic and
                    (not native_nomic or (embedding_route is not None and
                     self._embedding_document_route(document_language) == (document_language, embedding_route))))

        if not current_nomic_route():
            return nomic_pending()
        route_id = self._document_route_id(embedding_route)
        with closing(self._connect()) as con:
            old_provenance = con.execute(
                "SELECT language,route_id,content_hash FROM rag_documents WHERE workspace=? AND path=?",
                (clean_ws, doc_path),
            ).fetchone()
        stored_language = str(old_provenance[0]) if old_provenance and old_provenance[0] is not None else None
        stored_route_id = str(old_provenance[1]) if old_provenance and old_provenance[1] is not None else None
        stored_content_hash = str(old_provenance[2]) if old_provenance and old_provenance[2] is not None else None
        expected_provenance = (stored_language, stored_route_id, stored_content_hash) if old_provenance else None
        provenance_changed = (
            document_language != stored_language or route_id != stored_route_id
            or document_content_hash != stored_content_hash
        )
        # No selected embedding route is not a confirmed change to another route.
        # An exact already-published document may retain its recorded vectors until
        # a real replacement can be embedded; changed content/language stays lexical.
        unavailable_same_document = (
            embedding_route is None and old_provenance is not None
            and document_language == stored_language and document_content_hash == stored_content_hash
            and isinstance(stored_route_id, str) and re.fullmatch(r"[a-f0-9]{64}", stored_route_id) is not None
        )
        preserve_matching_vectors = expected_provenance is not None and (
            not provenance_changed or unavailable_same_document
        )
        stored_file_identity = stable_hash({"content_hash": document_content_hash,
                                           "language": document_language, "route_id": stored_route_id})

        seeds = self._text_chunks(indexed_text, size=1000, overlap=100)
        if native_nomic:
            if not seeds or not current_nomic_route():
                return nomic_pending()
            try:
                prepared = self._prepare_nomic_chunk_groups(
                    [(seed, embedding_route) for seed in seeds])
            except Exception:
                return {**nomic_pending("document_embedding_outcome_unknown"), "outcome_unknown": True}
            if prepared.get("success") is not True:
                return {**prepared, "workspace": clean_ws, "index_preserved": True}
            raw_chunks = [part for parts in prepared["chunks"] for part in parts]
            if not raw_chunks or not current_nomic_route():
                return nomic_pending()
        else:
            raw_chunks = self._embedding_safe_chunks(seeds, embedding_route)
            if not raw_chunks:
                raw_chunks = [indexed_text[:1000]]

        records: list[dict[str, Any]] = []
        for i, ch_text in enumerate(raw_chunks):
            records.append({
                "chunk_no": i,
                "text": ch_text,
                "hash": _fragment_hash(ch_text),
                "embedding": None,
                "embedding_space": "",
            })

        lexical_only = embedding_route is None
        embedding_fallback = "embedding_route_unavailable" if lexical_only else None
        observed_embedding_space = ""
        embedding_failure_kind: str | None = None
        embedding_retryable: bool | None = None

        def use_lexical_fallback(
            reason: str, *, failure_kind: str, retryable: bool,
        ) -> None:
            nonlocal lexical_only, embedding_fallback, embedding_failure_kind
            nonlocal embedding_retryable, observed_embedding_space
            lexical_only = True
            embedding_fallback = reason
            embedding_failure_kind = failure_kind[:64]
            embedding_retryable = retryable
            observed_embedding_space = ""
            for record in records:
                record["embedding"] = None
                record["embedding_space"] = ""

        if embedding_route is not None and self.services is None:
            use_lexical_fallback(
                "embedding_backend_unavailable", failure_kind="EmbeddingServiceUnavailable",
                retryable=False,
            )

        if self.services is not None and not lexical_only:
            for offset in range(0, len(records), _INDEX_EMBED_BATCH_SIZE):
                batch_records = records[offset:offset + _INDEX_EMBED_BATCH_SIZE]
                if not current_nomic_route():
                    return nomic_pending()
                try:
                    vec_res = self.services.embed(
                        [record["text"] for record in batch_records],
                        priority=2,
                        query=False,
                        _embedding_operation="document",
                        language=document_language,
                    )
                except QueueFullError as exc:
                    if native_nomic:
                        return {**nomic_pending("embedding_admission_rejected"),
                                "retryable": bool(exc.retryable)}
                    use_lexical_fallback(
                        "embedding_admission_rejected", failure_kind="QueueFullError",
                        retryable=bool(exc.retryable),
                    )
                    break
                except TimeoutError:
                    if native_nomic:
                        return {**nomic_pending("document_embedding_outcome_unknown"),
                                "timed_out": True, "outcome_unknown": True}
                    use_lexical_fallback(
                        "document_embedding_timeout", failure_kind="TimeoutError", retryable=True,
                    )
                    break
                except Exception as exc:
                    if native_nomic:
                        return {**nomic_pending("document_embedding_outcome_unknown"), "outcome_unknown": True}
                    use_lexical_fallback(
                        "document_embedding_failed", failure_kind=type(exc).__name__, retryable=True,
                    )
                    break
                unconfirmed = unconfirmed_embedding_result(vec_res)
                if unconfirmed is not None:
                    if native_nomic:
                        return {**unconfirmed, "workspace": clean_ws, "index_preserved": True}
                    vec_res = unconfirmed
                if not isinstance(vec_res, dict) or not vec_res.get("success"):
                    error_code = vec_res.get("error_code") if isinstance(vec_res, dict) else None
                    safe_error_code = (
                        error_code[:64] if isinstance(error_code, str)
                        and error_code.isascii() and error_code.replace("_", "").isalnum()
                        else "document_embedding_failed"
                    )
                    if native_nomic:
                        return {**nomic_pending(safe_error_code),
                                "retryable": vec_res.get("retryable") is True}
                    use_lexical_fallback(
                        safe_error_code,
                        failure_kind="EmbeddingRequestFailed",
                        retryable=bool(vec_res.get("retryable", True)) if isinstance(vec_res, dict) else True,
                    )
                    break
                if not self._embedding_route_matches(embedding_route, vec_res):
                    use_lexical_fallback(
                        "embedding_route_identity_changed",
                        failure_kind="EmbeddingIdentityMismatch", retryable=False,
                    )
                    break
                vectors = vec_res.get("embeddings", [])
                if len(vectors) != len(batch_records):
                    use_lexical_fallback(
                        "embedding_count_mismatch", failure_kind="EmbeddingCountMismatch", retryable=True,
                    )
                    break
                embedding_space = self._embedding_space_id(vec_res)
                if observed_embedding_space and observed_embedding_space != embedding_space:
                    use_lexical_fallback(
                        "embedding_identity_changed", failure_kind="EmbeddingIdentityChanged",
                        retryable=False,
                    )
                    break
                observed_embedding_space = embedding_space
                for record, vector in zip(batch_records, vectors):
                    embedding = _serialize_embedding(vector)
                    if embedding is None:
                        # Keep lexical document ingestion available when one
                        # auxiliary vector is unusable. Publish no partial
                        # vector batch as a mixed semantic index.
                        use_lexical_fallback(
                            "invalid_embedding_vector", failure_kind="InvalidEmbeddingVector",
                            retryable=False,
                        )
                        break
                    record["embedding"] = embedding
                    record["embedding_space"] = embedding_space
                if lexical_only:
                    break

        if native_nomic and (lexical_only or not current_nomic_route()
                or observed_embedding_space != embedding_route.get("embedding_space_id")
                or any(not record["embedding"] for record in records)):
            return nomic_pending(embedding_fallback or "embedding_route_identity_changed")
        if not current_nomic_route():
            return nomic_pending()
        for r in records:
            if r["embedding"] is None:
                r["embedding"] = ""

        preserved_existing_vectors = False
        preserved_index_complete = False

        def complete_existing_vectors(con: Any) -> bool:
            if expected_provenance is None:
                return False
            return con.execute("""
                SELECT 1 FROM files f JOIN rag_documents d
                  ON d.workspace=f.workspace AND d.path=f.path
                JOIN chunks c ON c.workspace=f.workspace AND c.path=f.path
                WHERE f.workspace=? AND f.path=? AND d.language IS ? AND d.route_id IS ? AND d.content_hash IS ?
                  AND f.language IS ? AND f.route_id IS ? AND f.source_hash=? AND f.content_hash=? AND f.size=?
                  AND typeof(f.chunk_count)='integer' AND f.chunk_count>0
                GROUP BY f.workspace,f.path,f.chunk_count
                HAVING COUNT(*)=f.chunk_count AND COUNT(DISTINCT c.chunk_no)=f.chunk_count
                  AND MIN(c.chunk_no)=0 AND MAX(c.chunk_no)=f.chunk_count-1
                  AND COUNT(DISTINCT c.embedding_space)=1
                  AND SUM(CASE WHEN typeof(c.chunk_no)<>'integer'
                                  OR typeof(c.embedding) NOT IN ('text','blob') OR length(c.embedding)=0
                                  OR (typeof(c.embedding)='text' AND trim(c.embedding)='[]')
                                  OR (typeof(c.embedding)='blob' AND c.embedding=X'5B5D')
                                  OR typeof(c.embedding_space)<>'text' OR trim(c.embedding_space)=''
                               THEN 1 ELSE 0 END)=0
                LIMIT 1""",
                (clean_ws, doc_path, *expected_provenance, document_language, stored_route_id,
                 document_content_hash, stored_file_identity, indexed_bytes),
            ).fetchone() is not None

        def matching_existing_vectors(con: Any) -> bool:
            if expected_provenance is None or not preserve_matching_vectors:
                return False
            # The fast no-op read and the write transaction use the same exact
            # document provenance predicate. No stale pre-embedding observation
            # can claim the vectors of a concurrently replaced document.
            if unavailable_same_document:
                return complete_existing_vectors(con)
            return con.execute("""SELECT 1 FROM chunks c WHERE c.workspace=? AND c.path=?
                       AND c.embedding IS NOT NULL AND length(c.embedding)>0
                       AND NOT (typeof(c.embedding)='text' AND trim(c.embedding)='[]')
                       AND NOT (typeof(c.embedding)='blob' AND c.embedding=X'5B5D')
                       AND EXISTS (SELECT 1 FROM rag_documents d WHERE d.workspace=c.workspace AND d.path=c.path
                                   AND d.language IS ? AND d.route_id IS ? AND d.content_hash IS ?) LIMIT 1""",
                       (clean_ws, doc_path, *expected_provenance),
            ).fetchone() is not None

        source_receipt: OriginalDocumentSourceReceipt | None = None

        def publish_document() -> None:
            nonlocal preserved_existing_vectors, preserved_index_complete, source_receipt
            with self._get_workspace_lock(clean_ws):
                if not current_nomic_route():
                    raise _RAGDocumentProvenanceChanged("embedding route changed before publish")
                self._publish_ingest_workspace_binding(_root_path, clean_ws)
                with closing(self._connect()) as con, write_transaction(
                    con, max_duration_seconds=5.0, rollback_label="RAG document publish"
                ):
                    if con.execute(
                        "SELECT 1 FROM project_file_owners WHERE workspace=? AND path=? LIMIT 1",
                        (clean_ws, doc_path),
                    ).fetchone() is not None:
                        raise _RAGDocumentOwnershipConflict("RAG path belongs to a project source")
                    current = con.execute(
                        "SELECT language,route_id,content_hash FROM rag_documents WHERE workspace=? AND path=?",
                        (clean_ws, doc_path),
                    ).fetchone()
                    current_provenance = (
                        str(current[0]) if current[0] is not None else None,
                        str(current[1]) if current[1] is not None else None,
                        str(current[2]) if current[2] is not None else None,
                    ) if current else None
                    if current_provenance != expected_provenance:
                        raise _RAGDocumentProvenanceChanged("document language provenance changed before publish")
                    if not current_nomic_route():
                        raise _RAGDocumentProvenanceChanged("embedding route changed before document write")
                    if lexical_only and matching_existing_vectors(con):
                        preserved_index_complete = complete_existing_vectors(con)
                        preserved_existing_vectors = True
                        source_receipt = _write_original_document_source(
                            con, root_path_sha256=source_root_sha256, workspace=clean_ws, path=doc_path,
                            raw_content=raw_text, indexed_input=indexed_text, title=doc_title,
                            metadata_json=source_metadata_json,
                        )
                        return
                    if (self._stored_workspace_chunker_version(con, clean_ws) is None
                            and self._workspace_chunker_index_is_current(con, clean_ws)):
                        self._store_workspace_chunker_version(con, clean_ws)
                    con.execute("DELETE FROM chunks WHERE workspace=? AND path=?", (clean_ws, doc_path))
                    con.execute("DELETE FROM files WHERE workspace=? AND path=?", (clean_ws, doc_path))
                    fts_exists = con.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts'"
                    ).fetchone()
                    if fts_exists:
                        self._delete_chunk_fts_paths(con, clean_ws, [doc_path])

                    now_ns = time.time_ns()
                    con.execute(
                        "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) VALUES(?,?,?,?,?,?,?,?,?)",
                        (clean_ws, doc_path, now_ns, len(indexed_text.encode("utf-8")),
                         stable_hash({"content_hash": document_content_hash, "language": document_language, "route_id": route_id}),
                         document_content_hash, document_language, route_id, len(records)),
                    )
                    con.execute(
                        "INSERT INTO rag_documents(workspace,path,language,route_id,content_hash) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(workspace,path) DO UPDATE SET language=excluded.language, "
                        "route_id=excluded.route_id, content_hash=excluded.content_hash",
                        (clean_ws, doc_path, document_language, route_id, document_content_hash),
                    )
                    source_receipt = _write_original_document_source(
                    con, root_path_sha256=source_root_sha256, workspace=clean_ws, path=doc_path,
                        raw_content=raw_text, indexed_input=indexed_text, title=doc_title,
                        metadata_json=source_metadata_json,
                    )
                    con.executemany(
                        "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
                        [(clean_ws, doc_path, r["chunk_no"], r["hash"], r["text"], r["embedding"], r["embedding_space"]) for r in records],
                    )
                    if fts_exists:
                        self._insert_chunk_fts_rows(
                            con,
                            [(clean_ws, doc_path, r["chunk_no"], r["text"]) for r in records],
                        )
                    if observed_embedding_space and not lexical_only:
                        stored_space = self._stored_workspace_embedding_space(con, clean_ws)
                        reindex_target = self._stored_workspace_reindex_target(con, clean_ws)
                        if stored_space is None and not reindex_target:
                            conflicting_vectors = con.execute(
                                """SELECT 1 FROM chunks WHERE workspace=?
                                   AND embedding IS NOT NULL AND length(embedding)>0
                                   AND NOT (typeof(embedding)='text' AND trim(embedding)='[]')
                                   AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')
                                   AND COALESCE(embedding_space,'')<>? LIMIT 1""",
                                (clean_ws, observed_embedding_space),
                            ).fetchone()
                            if conflicting_vectors is None:
                                self._store_workspace_embedding_space(
                                    con, clean_ws, observed_embedding_space,
                                )
                    self._bump_workspace_index_generation(con, clean_ws)

        try:
            retry_busy(
                publish_document,
                retries=self._sqlite_write_retries,
                base_delay_seconds=min(0.25, max(0.01, self._sqlite_busy_seconds / 10.0)),
            )
        except Exception as exc:
            provenance_conflict = isinstance(exc, _RAGDocumentProvenanceChanged)
            ownership_conflict = isinstance(exc, _RAGDocumentOwnershipConflict)
            retryable = is_busy_error(exc) or isinstance(exc, TimeoutError)
            return {
                "success": False,
                "workspace": clean_ws,
                "document_title": doc_title,
                "error": "ingest_publish_failed",
                "error_code": "rag_path_ownership_conflict" if ownership_conflict
                else "language_provenance_changed_before_publish" if provenance_conflict
                else "rag_workspace_busy" if retryable else "ingest_publish_failed",
                "status_code": 409 if provenance_conflict or ownership_conflict else 503 if retryable else 500,
                "terminal": not retryable,
                "retryable": retryable,
                "failure_kind": type(exc).__name__[:64],
                **({"retry_after_seconds": 5} if retryable else {}),
            }

        if preserved_existing_vectors:
            return {
                "success": False, "workspace": clean_ws, "document_title": doc_title,
                "error_code": "embedding_retrieval_unavailable_index_preserved",
                "error": "configured embedding route is unavailable; existing document vectors were preserved",
                "index_preserved": True, "index_complete": preserved_index_complete,
                **({} if preserved_index_complete else {"recovery_action": "retry_document_ingestion"}),
                "request_not_sent": True, "retryable": False, "degraded": True,
                "fallback": "embedding_route_unavailable",
                "source_receipt": source_receipt.to_dict() if source_receipt is not None else None,
            }

        embedded_chunks = sum(bool(r["embedding_space"]) for r in records)
        embedded = embedded_chunks == len(records)
        return {
            "success": True,
            "workspace": clean_ws,
            "document_title": doc_title,
            "chunks_ingested": len(records),
            "embedded": embedded,
            "embedded_chunks": embedded_chunks,
            "embedding_status": "embedded" if embedded else "degraded",
            "degraded": not embedded,
            "retrieval_mode": "lexical_only" if lexical_only else "semantic",
            "fallback": embedding_fallback if lexical_only else None,
            "embedding_failure_kind": embedding_failure_kind,
            "embedding_retryable": embedding_retryable,
            "language_reindex_required": bool(old_provenance) and provenance_changed and lexical_only,
            "source_receipt": source_receipt.to_dict() if source_receipt is not None else None,
        }

    def ingest_diagram(
        self,
        *,
        root: str,
        workspace: str,
        image_path: str,
        caption: str = "",
        metadata: dict[str, Any] | None = None,
            ) -> dict[str, Any]:
        """Ingest architectural diagram, flowchart, or visual asset into RAG workspace."""
        if metadata is not None and not isinstance(metadata, dict):
            return {"success": False, "error": "diagram metadata must be an object", "diagram_indexed": False}
        reserved = {"type", "format", "image_path", "root", "workspace", "source", "diagram_content_mode", "vision_or_ocr_used"}
        if reserved.intersection(metadata or {}):
            return {"success": False, "error": "diagram metadata contains reserved provenance keys", "diagram_indexed": False}
        try:
            root_path, clean_ws = self._prepare_ingest_workspace(
                root=root, workspace=workspace
            )
            p_img = self._confined_diagram_path(root_path, image_path)
        except Exception as exc:
            return {"success": False, "workspace": workspace, "error": str(exc)}

        suffix = p_img.suffix.lower()
        if suffix not in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".bmp"):
            return {"success": False, "error": f"unsupported diagram format: {suffix}"}

        doc_title = f"diagram_{p_img.stem}_{_fragment_hash(str(p_img))[:16]}"

        diagram_text = ""
        svg_text_nodes: list[str] = []
        if suffix == ".svg":
            try:
                rag_cfg = self.config.get("rag", {})
                max_bytes = max(0, int(rag_cfg.get("max_file_bytes", 2_000_000)))
                fd, st = self._safe_open_diagram(root_path, p_img)
                try:
                    svg_file = open(fd, "rb")
                except BaseException:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    raise
                with svg_file:
                    if int(st.st_size) > max_bytes:
                        return {
                            "success": False,
                            "error": "diagram exceeds configured file size limit",
                            "diagram_indexed": False,
                        }
                    raw_bytes = svg_file.read(max_bytes + 1)
                if len(raw_bytes) > max_bytes:
                    return {
                        "success": False,
                        "error": "diagram exceeds configured file size limit",
                        "diagram_indexed": False,
                    }
                raw_svg = raw_bytes.decode("utf-8", errors="replace")
                texts = re.findall(r"<text[^>]*>(.*?)</text>", raw_svg, re.DOTALL | re.I)
                svg_text_nodes = [t.strip() for t in texts if t.strip()]
                diagram_text = f"SVG Diagram: {p_img.name}\nCaption: {caption}\nText nodes:\n" + "\n".join(svg_text_nodes)
            except Exception as exc:
                return {
                    "success": False,
                    "error": str(exc) if "symlink" in str(exc).lower() or "regular file" in str(exc).lower() else "diagram could not be read",
                    "diagram_indexed": False,
                }
        else:
            try:
                fd, st = self._safe_open_diagram(root_path, p_img)
                os.close(fd)
                file_size_kb = round(st.st_size / 1024, 1)
            except Exception as exc:
                return {"success": False, "error": str(exc), "diagram_indexed": False}
            diagram_text = f"Architectural Diagram / Visual Asset: {p_img.name}\nFormat: {suffix.lstrip('.')}\nSize: {file_size_kb} KB\nCaption: {caption}\nFile path: {str(p_img)}"

        res = self.ingest_document(
            root=str(root_path),
            workspace=clean_ws,
            content=diagram_text,
            title=doc_title,
            metadata={"type": "diagram", "format": suffix, "image_path": str(p_img), **(metadata or {})},
        )
        if isinstance(res, dict):
            res["diagram_indexed"] = bool(res.get("success"))
            res["image_path"] = str(p_img)
            res["diagram_content_mode"] = "svg_text_nodes" if svg_text_nodes else "metadata_only"
            res["vision_or_ocr_used"] = False
        return res

