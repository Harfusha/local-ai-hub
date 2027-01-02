from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import json
import importlib
import logging
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
from typing import Any, Iterable, Mapping

from .cache import SingleFlightCache, SQLiteCache, TieredCache, stable_hash
from .process_utils import canonical_workspace_id
from .rag_chunking import _markdown_heading_chunks, _regex_ast_chunks
from .rag_index import RAGIndexMixin
from .rag_constants import RAG_CHUNKER_VERSION, RAG_INDEX_COMPAT_VERSION
from .sqlite_support import (
    connect_sqlite,
    initialize_index_database,
    is_busy_error,
    retry_busy,
    sqlite_batches,
)


RAGStore = None


def rag_index_fingerprint(config: dict[str, Any]) -> str:
    from .nomic_retrieval_config import (
        declared_nomic_device, nomic_cpu_retrieval_space_id, nomic_cuda_retrieval_space_id,
    )

    device = declared_nomic_device(config)

    model_cfg = config.get("models", {})
    cpu_cfg = config.get("cpu_retrieval", {})
    rag_cfg = config.get("rag", {})
    return stable_hash({
        "app_version": RAG_INDEX_COMPAT_VERSION,
        "embedding": model_cfg.get("embedding"),
        "backend": model_cfg.get("embedding_backend"),
        "device": model_cfg.get("embedding_device"),
        "digest": model_cfg.get("embedding_digest"),
        "revision": model_cfg.get("embedding_revision"),
        "dimension": model_cfg.get("embedding_dimension", cpu_cfg.get("embedding_dimension")),
        "normalized": model_cfg.get("embedding_normalized"),
        **({"embedding_input_protocol": model_cfg["embedding_input_protocol"]}
           if model_cfg.get("embedding_input_protocol") is not None else {}),
        "max_seq": cpu_cfg.get("embedding_max_seq_length", 8192),
        "chunk_chars": rag_cfg.get("chunk_chars", 4500),
        "chunk_overlap": rag_cfg.get("chunk_overlap_chars", 450),
        **({"nomic_cuda_retrieval_space": nomic_cuda_retrieval_space_id(config)}
           if device == "cuda:0" else {}),
        **({"nomic_cpu_retrieval_space": nomic_cpu_retrieval_space_id(config)}
           if device == "cpu" else {}),
    })


def _require_nomic_index_leaves_ordinary(path: Path) -> None:
    # A different filename is not isolation if the leaf or a SQLite sidecar
    # is a symlink, junction or hardlink. The state directory's exclusive
    # existing Hub ownership remains required; this is not a racing-path lock.
    for leaf in (path, *(path.with_name(path.name + suffix) for suffix in ("-wal", "-shm", "-journal"))):
        try:
            info = leaf.lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & 1024):
            raise RuntimeError("Nomic CUDA RAG index or sidecar is not an ordinary independent file")


class RAGStorageMixin:
    @property
    def _index_hooks(self) -> RAGIndexMixin:
        """Only full stores provide indexing. Shadow storage must stay isolated."""
        if not isinstance(self, RAGIndexMixin):
            raise TypeError("This storage variant does not provide RAG indexing")
        return self

    def __init__(self, config: dict[str, Any], services: Any = None):
        self.config = config
        self.services = services
        from .nomic_retrieval_config import (
            declared_nomic_device, nomic_cpu_index_filename, nomic_cuda_index_filename,
        )

        state_dir = Path(config["server"]["state_dir"])
        candidate = config.get("nomic_candidate_shadow")
        if candidate is not None and getattr(type(self), "_supports_candidate_shadow_storage", False) is not True:
            raise RuntimeError("Nomic candidate storage is restricted to the candidate store")
        device = None if candidate is not None else declared_nomic_device(config)
        candidate_identity = None
        candidate_stage = None
        if candidate is not None:
            if (type(candidate) is not dict or set(candidate) != {
                    "identity", "staging_db_path", "candidate_only", "production_authorized"}
                    or candidate.get("candidate_only") is not True
                    or candidate.get("production_authorized") is not False
                    or type(candidate.get("identity")) is not dict):
                raise RuntimeError("Invalid Nomic candidate shadow storage identity")
            identity = candidate["identity"]
            candidate_device = identity.get("device")
            fingerprint = identity.get("identity_sha256")
            stage = Path(candidate["staging_db_path"])
            shadow_root = state_dir / "rag-nomic-shadow" / ("cpu" if candidate_device == "cpu" else "cuda0")
            if (candidate_device not in ("cpu", "cuda:0")
                    or type(fingerprint) is not str or re.fullmatch(r"[a-f0-9]{64}", fingerprint) is None
                    or getattr(self, "_reserved_stage", None) != stage
                    or stage.parent != shadow_root / ".staging"
                    or stage.suffix != ".sqlite3"
                    or device not in (None, candidate_device)):
                raise RuntimeError("Nomic candidate shadow path or device mismatch")
            candidate_identity, candidate_stage, device = identity, stage, candidate_device
        nomic = device is not None or candidate_identity is not None
        self._nomic_namespace_selected = nomic
        if nomic:
            if getattr(self, "_storage_variant_identity", None) is not None:
                raise RuntimeError("Nomic RAG cannot select a different structural embedding variant")
            self.index_fingerprint = (
                candidate_identity["identity_sha256"] if candidate_identity is not None
                else rag_index_fingerprint(config)
            )
            if candidate_identity is not None:
                self._nomic_candidate_shadow_identity = deepcopy(candidate_identity)
                self._nomic_candidate_shadow_identity_snapshot = json.dumps(
                    candidate_identity, sort_keys=True, separators=(",", ":"), allow_nan=False)
                self._nomic_candidate_shadow_path = candidate_stage
                self.db_path = candidate_stage
            else:
                filename = nomic_cpu_index_filename if device == "cpu" else nomic_cuda_index_filename
                self.db_path = state_dir / filename(self.index_fingerprint)
            _require_nomic_index_leaves_ordinary(self.db_path)
        state_dir.mkdir(parents=True, exist_ok=True)
        if not nomic:
            self.db_path = state_dir / "rag.sqlite3"
        self._workspace_locks: dict[str, threading.RLock] = {}
        self._workspace_locks_guard = threading.Lock()
        self._workspace_repository_ids: dict[str, str] = {}
        self._index_lock = threading.RLock()
        self._index_flights_lock = threading.Lock()
        self._index_flights: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._index_wait_timeout_seconds = float(
            config.get("resilience", {}).get("singleflight_wait_timeout_seconds", 240)
        )
        preprocessing_cfg = config.get("preprocessing", {})
        self._sqlite_busy_seconds = max(
            1.0, float(preprocessing_cfg.get("sqlite_busy_timeout_seconds", 5.0))
        )
        self._sqlite_write_retries = max(
            1, int(preprocessing_cfg.get("sqlite_write_retries", 6))
        )
        if not nomic:
            self.index_fingerprint = rag_index_fingerprint(config)
            variant_identity = getattr(self, "_storage_variant_identity", None)
            if variant_identity is not None:
                self.index_fingerprint = stable_hash({"base": self.index_fingerprint, "storage_variant": variant_identity})
        self.index_reset = False
        self.index_fingerprint_mismatch = self._validate_existing_database(self.db_path, self.index_fingerprint)
        if self.index_fingerprint_mismatch:
            if nomic:
                raise RuntimeError("Nomic RAG namespace fingerprint differs; retained index unchanged")
            self.index_reset = True
            logging.getLogger(__name__).warning(
                "RAG index fingerprint differs; continuing with per-workspace embedding-space checks and lexical fallback"
            )
        workspace_cfg = config.get("workspace_cache", {})
        self.search_cache = TieredCache(
            SQLiteCache(
                state_dir / "cache.sqlite",
                f"rag-search:{self.index_fingerprint if nomic else self.index_fingerprint[:16]}",
                int(workspace_cfg.get("rag_search_ttl_seconds", 86400)),
                int(workspace_cfg.get("rag_search_max_entries", 10000)),
            ),
            l1_entries=256, l1_ttl_seconds=900,
        )
        self.search_flight = SingleFlightCache(
            self.search_cache, enabled=True,
            wait_timeout_seconds=float(config.get("resilience", {}).get("singleflight_wait_timeout_seconds", 240)),
        )
        try:
            retry_busy(self._init_db, retries=5, base_delay_seconds=0.02)
        except sqlite3.DatabaseError as exc:
            if is_busy_error(exc):
                raise
            raise RuntimeError(
                "RAG database is unreadable; original database and sidecars were preserved; "
                "explicit offline recovery required"
            ) from exc

    @staticmethod
    def _validate_existing_database(db_path: Path, fingerprint: str) -> bool:
        if not db_path.exists():
            return False
        try:
            if db_path.stat().st_size:
                with db_path.open("rb") as database:
                    header = database.read(16)
                if header != b"SQLite format 3\x00":
                    raise RuntimeError(
                        "RAG database is unreadable; original database and sidecars were preserved; "
                        "explicit offline recovery required"
                    )
        except OSError as exc:
            raise RuntimeError(
                "RAG database could not be inspected read-only; original database and sidecars "
                "were preserved; explicit offline recovery required"
            ) from exc
        uri = db_path.resolve().as_uri() + "?mode=ro"
        try:
            with closing(connect_sqlite(uri, uri=True, timeout_seconds=1.0, read_only=True)) as con:
                known_tables = ("chunks", "files", "project_file_owners", "rag_meta", "chunk_fts", "rag_documents")
                tables = {str(row[0]) for row in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?,?,?,?,?)",
                    known_tables,
                )}
                canonical = {"chunks", "files", "project_file_owners", "rag_meta"}
                present = canonical.intersection(tables)
                if "chunk_fts" in tables:
                    present.add("chunk_fts")
                if not present:
                    return False
                for table in sorted(tables):
                    columns = {str(row[1]) for row in con.execute(f"PRAGMA table_info({table})")}
                    if "tenant" in columns:
                        raise RuntimeError(
                            "RAG database has retired tenant-shaped durable schema; database preserved"
                        )
                if not canonical.issubset(tables):
                    raise RuntimeError(
                        "RAG database has an incomplete or incompatible durable schema; database preserved"
                    )
                expected = {
                    "chunks": {"workspace", "path", "chunk_no", "content_hash", "text", "embedding", "embedding_space"},
                    "project_file_owners": {"workspace", "root", "path"},
                    "rag_meta": {"key", "value"},
                }
                for table, required in expected.items():
                    columns = {str(row[1]) for row in con.execute(f"PRAGMA table_info({table})")}
                    if columns != required:
                        raise RuntimeError(
                            "RAG database has an incompatible durable schema; database preserved"
                        )
                file_columns = {str(row[1]) for row in con.execute("PRAGMA table_info(files)")}
                if file_columns not in (
                    {"workspace", "path", "mtime_ns", "size", "content_hash"},
                    {"workspace", "path", "mtime_ns", "size", "content_hash", "source_hash", "language", "route_id"},
                    {"workspace", "path", "mtime_ns", "size", "content_hash", "source_hash", "language", "route_id", "chunk_count"},
                ):
                    raise RuntimeError(
                        "RAG database has an incompatible files schema; "
                        "original database and sidecars were preserved"
                    )
                if "rag_documents" in tables:
                    document_columns = {str(row[1]) for row in con.execute("PRAGMA table_info(rag_documents)")}
                    if document_columns not in (
                        {"workspace", "path", "language", "route_id"},
                        {"workspace", "path", "language", "route_id", "content_hash"},
                    ):
                        raise RuntimeError(
                            "RAG database has an incompatible rag_documents schema; "
                            "original database and sidecars were preserved"
                        )
                if "chunk_fts" in tables:
                    fts_columns = {str(row[1]) for row in con.execute("PRAGMA table_info(chunk_fts)")}
                    if "tenant" in fts_columns or fts_columns != {"workspace", "path", "chunk_no", "text"}:
                        raise RuntimeError(
                            "RAG database has an incompatible durable schema; database preserved"
                        )
                metadata = con.execute(
                    "SELECT value FROM rag_meta WHERE key='index_fingerprint'"
                ).fetchone()
                if metadata is None:
                    raise RuntimeError(
                        "RAG database is missing its index fingerprint; original database and sidecars "
                        "were preserved; explicit offline rebuild required"
                    )
                stored_fingerprint = str(metadata[0])
                return stored_fingerprint != fingerprint
        except sqlite3.DatabaseError as exc:
            raise RuntimeError(
                "RAG database is unreadable; original database and sidecars were preserved; "
                "explicit offline recovery required"
            ) from exc

    def _get_workspace_lock(self, workspace: str | None = None) -> threading.RLock:
        ws_key = str(workspace or "default")
        with self._workspace_locks_guard:
            if ws_key not in self._workspace_locks:
                self._workspace_locks[ws_key] = threading.RLock()
            return self._workspace_locks[ws_key]

    def _require_embedding_namespace(self) -> None:
        from .nomic_retrieval_config import declared_nomic_device

        # A physical namespace is selected once at construction. An in-place
        # model/config switch must never turn a retained BGE store into Nomic
        # or attach a legacy fallback to the selected Nomic database.
        try:
            config = getattr(self, "config", {})
            selected = getattr(self, "_nomic_namespace_selected", False)
            bound_candidate = getattr(self, "_nomic_candidate_shadow_identity", None)
            if bound_candidate is None:
                declared = declared_nomic_device(config) is not None
                if config.get("nomic_candidate_shadow") is not None or declared != selected or (selected and rag_index_fingerprint(config) != self.index_fingerprint):
                    raise ValueError("namespace configuration changed")
            else:
                candidate = config.get("nomic_candidate_shadow") if isinstance(config, Mapping) else None
                identity = candidate.get("identity") if type(candidate) is dict else None
                state_dir = Path(config["server"]["state_dir"]) if isinstance(config, Mapping) else None
                stage = Path(candidate["staging_db_path"]) if type(candidate) is dict else None
                device = identity.get("device") if type(identity) is dict else None
                expected_parent = (
                    state_dir / "rag-nomic-shadow" / ("cpu" if device == "cpu" else "cuda0") / ".staging"
                    if state_dir is not None else None
                )
                if (
                    not isinstance(config, Mapping)
                    or not selected
                    or type(candidate) is not dict
                    or set(candidate) != {"identity", "staging_db_path", "candidate_only", "production_authorized"}
                    or candidate.get("candidate_only") is not True
                    or candidate.get("production_authorized") is not False
                    or type(identity) is not dict
                    or identity != bound_candidate
                    or json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False) != self._nomic_candidate_shadow_identity_snapshot
                    or device not in ("cpu", "cuda:0")
                    or type(identity.get("identity_sha256")) is not str
                    or re.fullmatch(r"[a-f0-9]{64}", identity["identity_sha256"]) is None
                    or identity["identity_sha256"] != self.index_fingerprint
                    or stage != self.db_path
                    or stage != self._nomic_candidate_shadow_path
                    or stage.parent != expected_parent
                    or stage.suffix != ".sqlite3"
                ):
                    raise ValueError("candidate namespace configuration changed")
        except (TypeError, ValueError, KeyError) as exc:
            raise RuntimeError("RAG embedding namespace changed; restart or explicit migration required") from exc
    def _connect(self, *, wal: bool = True) -> sqlite3.Connection:
        self._require_embedding_namespace()
        con = connect_sqlite(self.db_path, timeout_seconds=5.0, wal=wal)
        try:
            con.execute("PRAGMA cache_size=-16000")
            con.execute("PRAGMA mmap_size=134217728")
        except sqlite3.OperationalError:
            pass
        return con

    def optimize(self) -> None:
        try:
            with closing(self._connect()) as con:
                con.execute("PRAGMA optimize")
                con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except (sqlite3.DatabaseError, OSError):
            pass

    def _init_db(self) -> None:
        fingerprint_mismatch = self._validate_existing_database(self.db_path, self.index_fingerprint)
        with closing(self._connect(wal=False)) as con:
            initialize_index_database(con)
            # Serialize schema inspection plus additive migration across Hub
            # processes; otherwise two cold starts can both decide to ALTER.
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                """CREATE TABLE IF NOT EXISTS chunks (
                    workspace TEXT NOT NULL,
                    path TEXT NOT NULL,
                    chunk_no INTEGER NOT NULL,
                    content_hash TEXT NOT NULL,
                    text TEXT NOT NULL,
                    embedding TEXT NOT NULL,
                    embedding_space TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (workspace, path, chunk_no)
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS files (
                    workspace TEXT NOT NULL,
                    path TEXT NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    size INTEGER NOT NULL,
                    content_hash TEXT NOT NULL,
                    source_hash TEXT,
                    language TEXT,
                    route_id TEXT,
                    chunk_count INTEGER NOT NULL DEFAULT -1,
                    PRIMARY KEY (workspace, path)
                )"""
            )
            file_columns = {str(row[1]) for row in con.execute("PRAGMA table_info(files)")}
            if "source_hash" not in file_columns:
                con.execute("ALTER TABLE files ADD COLUMN source_hash TEXT")
                con.execute("UPDATE files SET source_hash=content_hash WHERE source_hash IS NULL")
            if "language" not in file_columns:
                con.execute("ALTER TABLE files ADD COLUMN language TEXT")
            if "route_id" not in file_columns:
                con.execute("ALTER TABLE files ADD COLUMN route_id TEXT")
            if "chunk_count" not in file_columns:
                con.execute("ALTER TABLE files ADD COLUMN chunk_count INTEGER NOT NULL DEFAULT -1")
            con.execute(
                """CREATE TABLE IF NOT EXISTS content_rag_chunks (
                    content_hash TEXT NOT NULL,
                    embedding_space TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    chunk_text TEXT NOT NULL,
                    embedding_blob BLOB NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (content_hash, embedding_space, chunk_index)
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS rag_documents (
                    workspace TEXT NOT NULL,
                    path TEXT NOT NULL,
                    language TEXT,
                    route_id TEXT,
                    content_hash TEXT,
                    PRIMARY KEY (workspace, path)
                )"""
            )
            document_columns = {str(row[1]) for row in con.execute("PRAGMA table_info(rag_documents)")}
            if "content_hash" not in document_columns:
                con.execute("ALTER TABLE rag_documents ADD COLUMN content_hash TEXT")
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_content_rag_lookup "
                "ON content_rag_chunks(content_hash, embedding_space)"
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS project_file_owners (
                    workspace TEXT NOT NULL,
                    root TEXT NOT NULL,
                    path TEXT NOT NULL,
                    PRIMARY KEY (workspace, root, path)
                )"""
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_project_file_owners_path "
                "ON project_file_owners(workspace, path)"
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS rag_file_chunker_versions (
                    workspace TEXT NOT NULL,
                    path TEXT NOT NULL,
                    source_hash TEXT NOT NULL,
                    version TEXT NOT NULL,
                    PRIMARY KEY (workspace, path)
                )"""
            )
            try:
                con.execute(
                    """CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
                        workspace UNINDEXED,
                        path UNINDEXED,
                        chunk_no UNINDEXED,
                        text
                    )"""
                )
            except Exception:
                pass
            con.execute(
                """CREATE TABLE IF NOT EXISTS rag_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )"""
            )
            con.execute(
                """CREATE TABLE IF NOT EXISTS chunk_fts_path_rows (
                    fts_rowid INTEGER PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    path TEXT NOT NULL
                )"""
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_chunk_fts_path_rows_path "
                "ON chunk_fts_path_rows(workspace,path,fts_rowid)"
            )
            fts_exists = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts'"
            ).fetchone()
            mapped = con.execute(
                "SELECT value FROM rag_meta WHERE key='chunk_fts_path_rows_version'"
            ).fetchone()
            if fts_exists is not None and mapped is None:
                con.execute(
                    """INSERT OR IGNORE INTO chunk_fts_path_rows(fts_rowid,workspace,path)
                       SELECT rowid,workspace,path FROM chunk_fts"""
                )
                con.execute(
                    "INSERT INTO rag_meta(key,value) VALUES('chunk_fts_path_rows_version','1')"
                )
            con.execute(
                "INSERT OR IGNORE INTO rag_meta(key,value) VALUES('index_fingerprint',?)",
                (self.index_fingerprint,),
            )
            if fingerprint_mismatch:
                self.index_fingerprint_mismatch = True
            con.execute("CREATE INDEX IF NOT EXISTS idx_chunks_workspace ON chunks(workspace)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_chunks_embedding_space ON chunks(workspace, embedding_space, path, chunk_no)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_chunks_content_hash ON chunks(content_hash)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_files_workspace ON files(workspace)")
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_files_document_route "
                "ON files(workspace,language,route_id)"
            )
            initialize_variant = getattr(self, "_initialize_storage_variant_schema", None)
            if callable(initialize_variant):
                initialize_variant(con)
            con.commit()

    def _insert_chunk_fts_rows(self, con: Any, rows: list[tuple[str, str, int, str]]) -> None:
        # Each FTS5 savepoint flushes pending terms into a new segment.
        # Avoid hundreds of small segments and repeated merges on full rebuilds.
        batch_size = 4096
        for offset in range(0, len(rows), batch_size):
            batch = rows[offset : offset + batch_size]
            con.execute("SAVEPOINT chunk_fts_insert")
            try:
                con.executemany(
                    "INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
                    batch,
                )
                last_rowid = int(con.execute("SELECT last_insert_rowid()").fetchone()[0])
                first_rowid = last_rowid - len(batch) + 1
                con.executemany(
                    "INSERT INTO chunk_fts_path_rows(fts_rowid,workspace,path) VALUES(?,?,?)",
                    [
                        (first_rowid + index, row[0], row[1])
                        for index, row in enumerate(batch)
                    ],
                )
                con.execute("RELEASE chunk_fts_insert")
            except BaseException:
                con.execute("ROLLBACK TO chunk_fts_insert")
                con.execute("RELEASE chunk_fts_insert")
                raise

    def _delete_chunk_fts_paths(
        self, con: Any, workspace: str, paths: Iterable[str],
    ) -> None:
        selected = list(dict.fromkeys(str(path) for path in paths if str(path)))
        if not selected:
            return
        has_fts = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts'"
        ).fetchone() is not None
        for offset in range(0, len(selected), 400):
            batch = selected[offset : offset + 400]
            placeholders = ",".join("?" for _ in batch)
            params = (workspace, *batch)
            if has_fts:
                con.execute(
                    f"DELETE FROM chunk_fts WHERE rowid IN (SELECT fts_rowid FROM chunk_fts_path_rows "
                    f"WHERE workspace=? AND path IN ({placeholders}))",
                    params,
                )
            con.execute(
                f"DELETE FROM chunk_fts_path_rows WHERE workspace=? AND path IN ({placeholders})",
                params,
            )

    @staticmethod
    def workspace_id(root: str) -> str:
        return canonical_workspace_id(root)

    def has_workspace_chunks(self, *, workspace: str) -> bool:
        """Return whether a workspace has semantic chunks before model work."""
        if type(workspace) is not str or not workspace:
            return False
        with closing(self._connect()) as con:
            return con.execute(
                "SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,)
            ).fetchone() is not None

    def _paths_with_stored_vectors(self, workspace: str, paths: list[str]) -> set[str]:
        """Find existing vectors even when their route is unavailable."""
        if not paths:
            return set()
        found: set[str] = set()
        with closing(self._connect()) as con:
            for offset in range(0, len(paths), 500):
                batch = paths[offset:offset + 500]
                placeholders = ",".join("?" for _ in batch)
                found.update(str(row[0]) for row in con.execute(
                    f"""SELECT DISTINCT path FROM chunks WHERE workspace=? AND path IN ({placeholders})
                       AND embedding IS NOT NULL AND length(embedding)>0
                       AND NOT (typeof(embedding)='text' AND trim(embedding)='[]')
                       AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')""",
                    (workspace, *batch),
                ))
        return found

    def indexed_paths(self, *, workspace: str, paths: list[str]) -> set[str]:
        """Return requested paths already persisted in a workspace index."""
        if type(workspace) is not str or not workspace:
            raise ValueError("RAG workspace must be a non-empty string")
        if not isinstance(paths, list):
            raise TypeError("RAG indexed paths must be a list")
        normalized = list(dict.fromkeys(paths))
        if any(type(path) is not str or not path for path in normalized):
            raise ValueError("RAG indexed paths must be non-empty strings")
        if not normalized:
            return set()

        found: set[str] = set()
        with closing(self._connect()) as con:
            embedding_space = (
                self._index_hooks._stored_workspace_reindex_target(con, workspace)
                or self._index_hooks._stored_workspace_embedding_space(con, workspace)
            )
            # Leave room for the workspace parameter below SQLite's usual
            # bound-variable limit.
            for offset in range(0, len(normalized), 900):
                batch = normalized[offset:offset + 900]
                placeholders = ",".join("?" for _ in batch)
                space_filter = (
                    " AND NOT EXISTS (SELECT 1 FROM chunks c "
                    "WHERE c.workspace=f.workspace AND c.path=f.path "
                    "AND (c.embedding IS NULL OR trim(c.embedding) IN ('','[]')"
                )
                params: tuple[Any, ...] = (workspace, *batch)
                if embedding_space:
                    space_filter += " OR COALESCE(c.embedding_space,'')<>?"
                    params = (*params, embedding_space)
                space_filter += "))"
                rows = con.execute(
                    f"SELECT f.path,f.language,f.route_id FROM files f WHERE f.workspace=? "
                    f"AND f.path IN ({placeholders}) AND f.chunk_count>0 "
                    "AND (SELECT COUNT(*) FROM chunks c WHERE c.workspace=f.workspace AND c.path=f.path)=f.chunk_count "
                    f"{space_filter}",
                    params,
                ).fetchall()
                route_cache: dict[tuple[str | None, str | None], bool] = {}
                for row in rows:
                    path, language, route_id = str(row[0]), row[1], row[2]
                    if not isinstance(language, str) or not language or not isinstance(route_id, str):
                        continue
                    identity = (language, route_id)
                    if identity not in route_cache:
                        route = self._index_hooks._embedding_retrieval_route("document", language=language)
                        route_cache[identity] = (
                            route is not None and self._index_hooks._document_route_id(route) == route_id
                        )
                    if route_cache[identity]:
                        found.add(path)
        return found

    def indexed_lexical_paths(self, *, workspace: str, paths: list[str]) -> set[str]:
        """Return paths with current lexical chunks, including vectorless/degraded rows."""
        if type(workspace) is not str or not workspace:
            raise ValueError("RAG workspace must be a non-empty string")
        if not isinstance(paths, list):
            raise TypeError("RAG lexical indexed-path check must be a list")
        normalized = list(dict.fromkeys(paths))
        if any(type(path) is not str or not path for path in normalized):
            raise ValueError("RAG lexical indexed paths must be non-empty strings")
        found: set[str] = set()
        with closing(self._connect()) as con:
            for offset in range(0, len(normalized), 900):
                batch = normalized[offset:offset + 900]
                placeholders = ",".join("?" for _ in batch)
                rows = con.execute(
                    f"SELECT f.path,f.language,f.chunk_count, "
                    "(SELECT COUNT(*) FROM chunks c WHERE c.workspace=f.workspace AND c.path=f.path) "
                    f"FROM files f WHERE f.workspace=? AND f.path IN ({placeholders})",
                    (workspace, *batch),
                ).fetchall()
                for row in rows:
                    path, language = str(row[0]), row[1]
                    chunk_count, actual_count = int(row[2]), int(row[3])
                    if chunk_count < 0 or actual_count != chunk_count:
                        continue
                    if chunk_count == 0:
                        found.add(path)
                        continue
                    if not isinstance(language, str) or not language:
                        found.add(path)
                        continue
                    route = self._index_hooks._embedding_retrieval_route("document", language=language)
                    if route is None:
                        found.add(path)
        return found

    def chunker_migration_paths(self, root: str, *, workspace: str, limit: int = 128) -> list[str]:
        """Return owned files whose published chunks still need the current chunker."""
        if not isinstance(workspace, str) or not workspace or type(limit) is not int or limit < 1:
            raise ValueError("valid workspace and positive limit required")
        with closing(self._connect()) as con:
            if self._index_hooks._workspace_chunker_index_is_current(con, workspace):
                return []
            return [str(row[0]) for row in con.execute(
                """SELECT o.path FROM project_file_owners o
                   JOIN files f ON f.workspace=o.workspace AND f.path=o.path
                   LEFT JOIN rag_file_chunker_versions v
                     ON v.workspace=f.workspace AND v.path=f.path
                   WHERE o.workspace=? AND o.root=?
                     AND (v.version IS NOT ? OR v.source_hash IS NOT f.source_hash)
                   ORDER BY o.path LIMIT ?""",
                (workspace, str(Path(root).resolve()), RAG_CHUNKER_VERSION, limit),
            )]

    def paths_needing_reindex(
        self, root: str, *, workspace: str, limit: int = 128,
    ) -> list[str]:
        """Return paths with stale vectors or a newly qualified document route."""
        if type(workspace) is not str or not workspace:
            raise ValueError("RAG workspace must be a non-empty string")
        if type(limit) is not int or limit < 1:
            raise ValueError("RAG reindex limit must be a positive integer")
        project_root = str(Path(root).resolve())
        declarations = self._project_document_languages(self.project_context(project_root))
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            embedding_space = self._index_hooks._stored_workspace_reindex_target(con, workspace)
            if not embedding_space and self._index_hooks._embedding_space_is_resolved():
                embedding_space = self._index_hooks._embedding_space_id()
            paths = set()
            if not self._index_hooks._workspace_chunker_index_is_current(con, workspace):
                paths.update(self.chunker_migration_paths(project_root, workspace=workspace, limit=limit))
                if len(paths) >= limit:
                    return sorted(paths)[:limit]
            if embedding_space and self._index_hooks._workspace_has_stale_vectors(con, workspace, embedding_space):
                paths.update(str(row[0]) for row in con.execute(
                    """SELECT o.path FROM project_file_owners o WHERE o.workspace=? AND o.root=? AND EXISTS (
                           SELECT 1 FROM chunks c WHERE c.workspace=o.workspace AND c.path=o.path
                             AND c.embedding IS NOT NULL AND length(c.embedding)>0
                             AND COALESCE(c.embedding_space,'')<>?
                       ) ORDER BY o.path LIMIT ?""",
                    (workspace, project_root, embedding_space, limit),
                ))
            if len(paths) < limit:
                owned_files = """FROM project_file_owners o
                    JOIN files f ON f.workspace=o.workspace AND f.path=o.path
                    WHERE o.workspace=? AND o.root=? AND f.chunk_count>0"""
                qualified_languages = {}
                for batch in sqlite_batches(sorted(declarations)):
                    placeholders = ",".join("?" for _ in batch)
                    for path, stored_language in con.execute(
                        f"SELECT o.path,f.language {owned_files} AND o.path IN ({placeholders}) ORDER BY o.path",
                        (workspace, project_root, *batch),
                    ):
                        language = declarations[path]
                        if language == stored_language:
                            continue
                        if language not in qualified_languages:
                            qualified_languages[language] = self._index_hooks._embedding_retrieval_route("document", language=language)
                        if qualified_languages[language] is not None:
                            paths.add(path)
                    if len(paths) >= limit:
                        return sorted(paths)[:limit]
                languages = con.execute(
                    f"SELECT DISTINCT f.language {owned_files} AND f.language IS NOT NULL ORDER BY f.language",
                    (workspace, project_root),
                ).fetchall()
                identity_known = self._index_hooks._embedding_space_cache_identity_known()
                for (language,) in languages:
                    route = self._index_hooks._embedding_retrieval_route("document", language=language)
                    if route is None:
                        continue
                    # A lexical-only file can acquire its first route even
                    # while the embedder is cold. Existing route identities
                    # need a loaded identity before scheduling a replacement.
                    route_filter = "f.route_id IS NOT ?" if identity_known else "f.route_id IS NULL"
                    route_args = (self._index_hooks._document_route_id(route),) if identity_known else ()
                    paths.update(str(row[0]) for row in con.execute(
                        f"SELECT o.path {owned_files} AND f.language=? AND {route_filter} ORDER BY o.path LIMIT ?",
                        (workspace, project_root, language, *route_args, limit),
                    ))
                    if len(paths) >= limit:
                        break
        return sorted(paths)[:limit]

    def indexed_chunk_paths(self, *, workspace: str, paths: list[str]) -> set[str]:
        """Return requested paths with persisted semantic chunks."""
        if type(workspace) is not str or not workspace:
            raise ValueError("RAG workspace must be a non-empty string")
        if not isinstance(paths, list):
            raise TypeError("RAG indexed chunk paths must be a list")
        normalized = list(dict.fromkeys(paths))
        if any(type(path) is not str or not path for path in normalized):
            raise ValueError("RAG indexed chunk paths must be non-empty strings")
        if not normalized:
            return set()

        found: set[str] = set()
        with closing(self._connect()) as con:
            for offset in range(0, len(normalized), 900):
                batch = normalized[offset:offset + 900]
                placeholders = ",".join("?" for _ in batch)
                rows = con.execute(
                    f"SELECT DISTINCT path FROM chunks WHERE workspace=? AND path IN ({placeholders})",
                    (workspace, *batch),
                ).fetchall()
                found.update(str(row[0]) for row in rows)
        return found

    def project_config_api(self) -> Any | None:
        """Load project policy lazily so shared revisions without the API still work."""
        try:
            return importlib.import_module("local_ai_hub.project_config")
        except ModuleNotFoundError as exc:
            if exc.name == "local_ai_hub.project_config":
                return None
            raise

    def project_context(self, root: str | Path) -> Any | None:
        api = self.project_config_api()
        if api is None:
            return None
        state_dir = self.config.get("server", {}).get("state_dir", "state")
        return api.resolve_project_context(root, state_dir)

    @staticmethod
    def _project_document_languages(project_context: Any | None) -> Mapping[str, str]:
        settings = getattr(project_context, "settings", None)
        return getattr(settings, "preprocess_document_languages", {})

    def _project_phase_allowed(self, project_context: Any | None, phase: str) -> bool:
        if project_context is None:
            return True
        api = self.project_config_api()
        return True if api is None else bool(api.phase_is_allowed(project_context.settings, phase))

    def _project_path_decision(
        self,
        root: str | Path,
        path: str | Path,
        project_context: Any | None,
        *,
        phase: str,
        size_bytes: int,
        path_policy: Any | None = None,
    ) -> tuple[bool, str | None]:
        if project_context is None:
            return True, None
        api = self.project_config_api()
        if api is None:
            return True, None
        settings = project_context.settings
        kind = api.custom_extension_kind(Path(path).name, settings)
        if path_policy is None:
            allowed = api.path_is_allowed(
                root,
                path,
                settings,
                phase=phase,
                binary=kind == "binary",
                size_bytes=size_bytes,
            )
        else:
            allowed = path_policy.allows(
                path,
                phase=phase,
                binary=kind == "binary",
                size_bytes=size_bytes,
            )
        return bool(allowed), kind

    def _iter_files(
        self,
        root: Path,
        project_context: Any | None = None,
        discovery_errors: set[str] | None = None,
        *,
        report_size_gaps: bool = False,
    ) -> Iterable[Path]:
        cfg = self.config.get("rag", {})
        extensions = {x.lower() for x in cfg.get("extensions", [])}
        ignored = {str(name).lower() for name in cfg.get("ignore_dirs", [])}
        max_bytes = int(cfg.get("max_file_bytes", 2_000_000))
        api = self.project_config_api() if project_context is not None else None
        settings = project_context.settings if project_context is not None else None
        if settings is not None and settings.max_file_size_bytes is not None:
            max_bytes = min(max_bytes, int(settings.max_file_size_bytes))
        pending = [Path(root)]
        while pending:
            current = pending.pop()
            if api is not None and settings is not None and not api.may_descend(
                root, current, settings, phase="rag",
                hard_denied=current != root and current.name.lower() in ignored,
            ):
                continue
            try:
                entries = sorted(os.scandir(current), key=lambda entry: entry.name)
            except OSError:
                if discovery_errors is not None:
                    rel = current.relative_to(root).as_posix() if current != root else ""
                    discovery_errors.add(rel)
                continue
            child_dirs: list[Path] = []
            for entry in entries:
                try:
                    entry_stat = entry.stat(follow_symlinks=False)
                    is_reparse_point = bool(
                        getattr(entry_stat, "st_file_attributes", 0) & 0x400
                    )
                    if entry.is_symlink() or is_reparse_point:
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() not in ignored:
                            child = Path(entry.path)
                            if api is None or settings is None or api.may_descend(
                                root, child, settings, phase="rag",
                            ):
                                child_dirs.append(child)
                        continue
                    path = Path(entry.path)
                    if extensions and path.suffix.lower() not in extensions:
                        kind = api.custom_extension_kind(path.name, settings) if api is not None and settings is not None else None
                        if kind != "text":
                            continue
                    stat = entry.stat(follow_symlinks=True)
                    size_bytes = int(stat.st_size)
                    if size_bytes > max_bytes and not report_size_gaps:
                        continue
                    if api is not None and settings is not None:
                        allowed, kind = self._project_path_decision(
                            root, path, project_context, phase="rag", size_bytes=size_bytes,
                        )
                        if not allowed or kind == "binary":
                            continue
                    if size_bytes > max_bytes:
                        # An offline full-coverage check must account for
                        # policy-eligible files beyond the reader's limit.
                        if discovery_errors is not None:
                            discovery_errors.add(path.relative_to(root).as_posix())
                        continue
                    yield path
                except OSError:
                    if discovery_errors is not None:
                        rel = Path(entry.path).relative_to(root).as_posix()
                        discovery_errors.add(rel)
                    continue
            pending.extend(reversed(child_dirs))

    def _chunks(self, text: str, path: str = "") -> list[str]:
        """Split text into semantically meaningful chunks.

        For source code files, try syntax-aware splitting first and conservative
        lexical block grouping second. Unsupported formats use paragraph splitting.
        """
        cfg = self.config.get("rag", {})
        size = int(cfg.get("chunk_chars", 4500))
        overlap = min(int(cfg.get("chunk_overlap_chars", 450)), size // 3)

        def bounded(chunks: list[str]) -> list[str]:
            return [part for chunk in chunks for part in (
                [chunk] if len(chunk) <= size else self._index_hooks._text_chunks(chunk, size, overlap)
            )]

        if len(text) <= size:
            return [text] if text.strip() else []

        # Determine language from extension for AST-aware chunking
        ext = Path(path).suffix.lower() if path else ""
        LANGUAGE_MAP = {
            ".py": "python",
            ".cs": "c_sharp",
            ".ts": "typescript", ".tsx": "typescript",
            ".js": "javascript", ".jsx": "javascript",
            ".rs": "rust",
            ".go": "go",
            ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp",
            ".c": "c",
            ".java": "java",
            ".rb": "ruby",
            ".php": "php",
            ".sql": "sql",
        }
        lang = LANGUAGE_MAP.get(ext)
        if ext == ".py":
            py_chunks = self._python_ast_chunks(text, size, overlap)
            if py_chunks:
                return bounded(py_chunks)
        if lang:
            ast_chunks = self._ast_chunks(text, lang, size, overlap)
            if ast_chunks:
                return bounded(ast_chunks)
        if lang in {"typescript", "javascript", "c_sharp", "go", "rust", "java", "cpp", "c", "php"}:
            lexical_chunks = _regex_ast_chunks(text, lang, size)
            if lexical_chunks:
                return bounded(lexical_chunks)
        if ext in {".md", ".markdown", ".rst"}:
            md_chunks = _markdown_heading_chunks(text, size, overlap)
            if md_chunks:
                return bounded(md_chunks)

        # Paragraph-aware fallback (original logic)
        return self._index_hooks._text_chunks(text, size, overlap)

    def _python_ast_chunks(self, text: str, size: int, overlap: int) -> list[str]:
        """Split Python code along AST boundaries (classes, functions) with module import headers."""
        import ast
        try:
            tree = ast.parse(text)
        except Exception:
            return []

        lines = text.splitlines(keepends=True)
        if not lines:
            return []

        import_lines: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                import_lines.extend(lines[node.lineno - 1 : node.end_lineno])
        preamble = "".join(import_lines).strip()
        if len(preamble) > 400:
            preamble = preamble[:400] + "\n# ... imports truncated ..."
        preamble_header = f"# [Module context]\n{preamble}\n\n" if preamble else ""

        chunks: list[str] = []
        covered = [False] * len(lines)

        def mark_covered(node: Any) -> None:
            for index in range(node.lineno - 1, node.end_lineno):
                covered[index] = True

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                block = "".join(lines[node.lineno - 1 : node.end_lineno]).strip()
                full_chunk = f"{preamble_header}{block}" if preamble_header and not block.startswith(preamble[:50]) else block
                if len(full_chunk) <= size:
                    chunks.append(full_chunk)
                    mark_covered(node)
                else:
                    if isinstance(node, ast.ClassDef):
                        cls_header = f"class {node.name}:\n"
                        for item in node.body:
                            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                mark_covered(item)
                                m_block = "".join(lines[item.lineno - 1 : item.end_lineno]).strip()
                                sub = f"{preamble_header}{cls_header}    # method {item.name}\n{m_block}"
                                if len(sub) <= size:
                                    chunks.append(sub)
                                else:
                                    header_prefix = f"# [Enclosing: class {node.name} -> def {item.name}]\n"
                                    chunk_size = max(32, size - len(header_prefix)) if len(header_prefix) < size else size
                                    sub_chunks = self._index_hooks._text_chunks(sub, chunk_size, overlap)
                                    for idx, sc in enumerate(sub_chunks):
                                        if idx > 0 and header_prefix.strip() not in sc and len(header_prefix) + len(sc) <= size:
                                            sc = f"{header_prefix}{sc}"
                                        chunks.append(sc)
                    else:
                        mark_covered(node)
                        fn_sig = "".join(lines[node.lineno - 1 : (node.body[0].lineno - 1 if getattr(node, "body", None) else node.end_lineno)]).strip()
                        if not fn_sig:
                            fn_sig = f"def {getattr(node, 'name', 'function')}"
                        header_prefix = f"# [Enclosing: {fn_sig}]\n"
                        chunk_size = max(32, size - len(header_prefix)) if len(header_prefix) < size else size
                        sub_chunks = self._index_hooks._text_chunks(full_chunk, chunk_size, overlap)
                        for idx, sc in enumerate(sub_chunks):
                            if idx > 0 and header_prefix.strip() not in sc and len(header_prefix) + len(sc) <= size:
                                sc = f"{header_prefix}{sc}"
                            chunks.append(sc)

        # Definitions are not the whole module: retain constants, docstrings,
        # decorators, top-level statements and non-method class members too.
        gaps: list[str] = []
        gap_start = 0
        while gap_start < len(lines):
            if covered[gap_start]:
                gap_start += 1
                continue
            gap_end = gap_start + 1
            while gap_end < len(lines) and not covered[gap_end]:
                gap_end += 1
            gap = "".join(lines[gap_start:gap_end])
            if gap.strip():
                gaps.append(gap)
            gap_start = gap_end
        for gap in gaps:
            chunks.extend(self._index_hooks._text_chunks(gap, size, overlap))

        return [c for c in chunks if c.strip()]

    def _ast_chunks(self, text: str, language: str, size: int, overlap: int) -> list[str]:
        """Try to split code using tree-sitter AST boundaries."""
        # Try to load the appropriate language grammar
        try:
            from tree_sitter import Parser
            lang_obj = self._index_hooks._get_ts_language(language)
            if lang_obj is None:
                return []
            parser = Parser(lang_obj)
            tree = parser.parse(text.encode("utf-8", errors="replace"))
        except Exception:
            return []

        # Top-level node types that represent logical code units
        BLOCK_TYPES = {
            "class_definition", "class_declaration", "class_body",
            "function_definition", "function_declaration", "method_declaration",
            "method_definition", "arrow_function",
            "struct_item", "impl_item", "fn_item",
            "func_literal", "function_declaration",
            "namespace_declaration", "struct_declaration",
            "interface_declaration", "enum_declaration",
        }

        def _collect_blocks(node: Any, depth: int = 0) -> list[tuple[int, int]]:
            """Collect byte ranges of top-level logical blocks."""
            if node.type in BLOCK_TYPES and depth <= 2:
                return [(node.start_byte, node.end_byte)]
            blocks: list[tuple[int, int]] = []
            for child in node.children:
                blocks.extend(_collect_blocks(child, depth + 1))
            return blocks

        encoded = text.encode("utf-8", errors="replace")
        blocks = _collect_blocks(tree.root_node)

        if not blocks:
            return []

        chunks: list[str] = []
        covered_end = 0

        # Merge any leading preamble (imports, module declarations) into first block
        if blocks and blocks[0][0] > 0:
            preamble = encoded[:blocks[0][0]].decode("utf-8", errors="replace").strip()
            if preamble:
                blocks[0] = (0, blocks[0][1])

        for start_b, end_b in sorted(blocks):
            # Keep imports, decorators, comments and top-level statements between
            # AST blocks. Previously only preamble and trailing text survived.
            if start_b > covered_end:
                gap = encoded[covered_end:start_b].decode("utf-8", errors="replace").strip()
                if gap:
                    chunks.extend(self._index_hooks._text_chunks(gap, size, overlap))
            block_text = encoded[start_b:end_b].decode("utf-8", errors="replace").strip()
            if not block_text:
                continue
            if len(block_text) <= size:
                chunks.append(block_text)
            else:
                chunks.extend(self._index_hooks._text_chunks(block_text, size, overlap))
            covered_end = max(covered_end, end_b)

        # Any trailing text after last block
        if covered_end < len(encoded):
            tail = encoded[covered_end:].decode("utf-8", errors="replace").strip()
            if tail:
                chunks.extend(self._index_hooks._text_chunks(tail, size, overlap))

        return [c for c in chunks if c.strip()]

