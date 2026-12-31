"""Read-only, offline Nomic RAG cutover coverage preflight.

The old and candidate databases must be quiescent under the existing operator
owner. This proves matching persisted source coverage and candidate vector
integrity, not fresh filesystem coverage, native ownership, or retrieval quality.
Never changes config, creates an index, or grants activation.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
import hashlib
from itertools import zip_longest
import json
import math
from pathlib import Path
import sqlite3
import struct
from typing import Any, Callable

from local_ai_hub.cache import stable_hash
from local_ai_hub.nomic_managed_retrieval import qualified_nomic_retrieval_route
from local_ai_hub.rag_chunking import _fragment_hash
from local_ai_hub.nomic_retrieval_config import (
    nomic_cpu_index_filename, nomic_cpu_retrieval_declared, nomic_cpu_retrieval_space_id,
    nomic_cuda_index_filename, nomic_cuda_retrieval_declared, nomic_cuda_retrieval_space_id,
)
from local_ai_hub.rag_index import RAGIndexMixin, _decode_workspace_read_uncertainty
from local_ai_hub.rag_constants import RAG_CHUNKER_VERSION
from local_ai_hub.rag_storage import rag_index_fingerprint, _require_nomic_index_leaves_ordinary
from local_ai_hub.rag_storage import RAGStorageMixin
from local_ai_hub.rag_text import decode_rag_text
from tools.embedding_reset import RESET_VERSION, _connect


def _unit256(raw: Any) -> bool:
    try:
        if type(raw) is bytes:
            if len(raw) != 4 * 256:
                return False
            values = struct.unpack("<256f", raw)
        elif type(raw) is str:
            values = json.loads(raw)
            if type(values) is not list:
                return False
        else:
            return False
        return (len(values) == 256
                and all(type(v) in (float, int) and math.isfinite(v) for v in values)
                and abs(math.fsum(v * v for v in values) - 1.0) <= 1e-5)
    except (ValueError, TypeError, OverflowError, struct.error):
        return False


def _meta(con: sqlite3.Connection, key: str) -> str | None:
    row = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()
    if row and type(row[0]) is not str:
        raise ValueError("Nomic shadow index metadata is malformed")
    return row[0] if row else None


def _require_same_rows(old: sqlite3.Connection, new: sqlite3.Connection, sql: str) -> None:
    missing = object()
    if any(a != b for a, b in zip_longest(old.execute(sql), new.execute(sql), fillvalue=missing)):
        raise ValueError("Nomic shadow source ownership differs from retained index")


def _verify_lexical_rows(old: sqlite3.Connection, new: sqlite3.Connection, count: int) -> bool:
    """Preserve optional FTS coverage and check the scoped search row mapping."""
    lookup = "SELECT sql FROM sqlite_master WHERE type='table' AND name='chunk_fts'"
    schema = new.execute(lookup).fetchone()
    version = _meta(new, "chunk_fts_path_rows_version")
    if not schema and version is None and not old.execute(lookup).fetchone():
        return False
    if not schema or "using fts5" not in schema[0].lower() or version != "1":
        raise ValueError("Nomic shadow lexical index or path mapping unavailable")
    # Drive indexed lookups from FTS. Distinct chunk rowids catch a duplicate
    # replacing another ordinal even when all row counts still match.
    try:
        matched = new.execute("""
            SELECT COUNT(DISTINCT c.rowid)
            FROM chunk_fts f
            CROSS JOIN chunk_fts_path_rows m ON m.fts_rowid=f.rowid
            CROSS JOIN chunks c ON c.workspace=f.workspace AND c.path=f.path AND c.chunk_no=f.chunk_no
            WHERE m.workspace=f.workspace AND m.path=f.path AND c.text=f.text
              AND typeof(f.chunk_no)='integer'
        """).fetchone()[0]
        if (matched != count or new.execute("SELECT COUNT(*) FROM chunk_fts").fetchone()[0] != count
                or new.execute("SELECT COUNT(*) FROM chunk_fts_path_rows").fetchone()[0] != count):
            raise ValueError("Nomic shadow lexical rows differ from candidate chunks")
    except sqlite3.Error as exc:
        raise ValueError("Nomic shadow lexical index unreadable") from exc
    return True


def _matches_declared_namespace(route: Any, *, language: str, space: str, device: str) -> bool:
    return (type(route) is dict and route.get("operation") == "document"
            and route.get("language") == language and route.get("backend") == "llama_cpp"
            and route.get("device") == device and route.get("embedding_space_id") == space)


class _SourceChunker(RAGStorageMixin, RAGIndexMixin):
    """Reuse the indexer's pure splitting hooks without opening a store."""

    def __init__(self, config: dict[str, Any]):
        self.config = config


def _verify_partition(con: sqlite3.Connection, chunker: _SourceChunker, workspace: str,
                      path: str, seeds: list[str]) -> None:
    # Replay deterministic bisection, accepting a leaf only where the
    # next persisted part matches. Blank-only leaves are never published.
    rows = con.execute("SELECT text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no",
                       (workspace, path))
    current = next(rows, None)

    def matches(part: str) -> bool:
        nonlocal current
        if not part.strip():
            return True
        if current is None or (len(part) == 1 and part != current[0]):
            raise ValueError("Nomic chunk order or content differs from source")
        if part != current[0]:
            return False
        current = next(rows, None)
        return True

    for seed in seeds:
        chunker._split_chunks_by_fit([seed], matches, require_fit=True)
    if current is not None:
        raise ValueError("Nomic source has extra stored chunks")


def _verify_full_project_scan(con: sqlite3.Connection, config: dict[str, Any],
                              roots: Mapping[str, Path]) -> int:
    """Compare frozen, authorized full-index roots to the project rows only."""
    from local_ai_hub.rag_chunking import _read_bounded_file

    reader = _SourceChunker(config)
    checked = 0
    for workspace, root in roots.items():
        context = reader.project_context(root)
        if (context is None or context.resolution.error_codes or not context.config_is_current()
                or not reader._project_phase_allowed(context, "rag")):
            raise ValueError("Nomic full scan requires a current, enabled project policy")
        limit = int(config.get("rag", {}).get("max_file_bytes", 2_000_000))
        if context.settings.max_file_size_bytes is not None:
            limit = min(limit, int(context.settings.max_file_size_bytes))
        errors: set[str] = set()
        remaining = dict(con.execute(
            """SELECT f.path,f.source_hash FROM files f
               JOIN project_file_owners o ON o.workspace=f.workspace AND o.path=f.path
               WHERE f.workspace=?""", (workspace,)))
        for path in reader._iter_files(root, context, errors, report_size_gaps=True):
            # Paths come exclusively from discovery, never from SQLite.
            relative = path.relative_to(root).as_posix()
            expected = remaining.pop(relative, None)
            if expected is None:
                raise ValueError("Nomic full scan found an unindexed project file")
            raw = _read_bounded_file(path, limit, root=root)
            text = decode_rag_text(raw) if raw is not None else None
            if raw is None or text is None or hashlib.sha1(raw, usedforsecurity=False).hexdigest() != expected:
                raise ValueError("Nomic full scan found unreadable or changed project content")
            _verify_partition(con, reader, workspace, relative, reader._chunks(text, path=relative))
            checked += 1
        if errors or remaining or not context.config_is_current():
            raise ValueError("Nomic full scan incomplete or project policy changed")
    return checked


def _verify_source_chunks(con: sqlite3.Connection, config: dict[str, Any],
                          sources: Mapping[tuple[str, str], bytes | str]) -> None:
    chunker = _SourceChunker(config)
    checked = 0
    for workspace, path, digest, standalone in con.execute("""
            SELECT f.workspace,f.path,f.source_hash,d.path IS NOT NULL
            FROM files f LEFT JOIN rag_documents d ON f.workspace=d.workspace AND f.path=d.path"""):
        source = sources.get((workspace, path))
        if standalone:
            if type(source) is not str or _fragment_hash(source) != digest:
                raise ValueError("Nomic standalone source missing or changed")
            seeds = chunker._text_chunks(source, size=1000, overlap=100)
        else:
            if type(source) is not bytes or hashlib.sha1(source, usedforsecurity=False).hexdigest() != digest:
                raise ValueError("Nomic project source missing or changed")
            text = decode_rag_text(source)
            if text is None:
                raise ValueError("Nomic project source cannot be decoded")
            seeds = chunker._chunks(text, path=path)

        _verify_partition(con, chunker, workspace, path, seeds)
        checked += 1
    if checked != len(sources):
        raise ValueError("Nomic source inventory differs from indexed files")


def _verify_connections(old: sqlite3.Connection, new: sqlite3.Connection, *,
                        legacy_fingerprint: str, candidate_fingerprint: str,
                        space: str, document_route: Callable[[str], dict[str, Any] | None],
                        source_snapshot: Mapping[tuple[str, str], bytes | str] | None = None,
                        candidate_config: dict[str, Any] | None = None,
                        workspace_roots: Mapping[str, str] | None = None,
                        scan_full_projects: bool = False) -> dict[str, Any]:
    """Compare exact persisted metadata and payloads in two frozen snapshots."""
    if (legacy_fingerprint == candidate_fingerprint
            or _meta(old, "embedding_reset_version") != RESET_VERSION
            or _meta(old, "index_fingerprint") != legacy_fingerprint
            or _meta(new, "index_fingerprint") != candidate_fingerprint):
        raise ValueError("Nomic shadow and retained index fingerprints differ from their configs")
    # A failed first scan can publish uncertainty before a workspace has
    # any files. Check both snapshots independently of the files inventory.
    for con in (old, new):
        for key, value in con.execute("""
                SELECT key,value FROM rag_meta WHERE key GLOB 'workspace_read_uncertainty:*'
                    OR key GLOB 'workspace_reindex_target:*'"""):
            if (type(value) is not str or not value or key.startswith("workspace_reindex_target:")
                    or _decode_workspace_read_uncertainty(value)):
                raise ValueError("Nomic shadow or retained index publication is incomplete")
    _require_same_rows(old, new, "SELECT workspace,root,path FROM project_file_owners ORDER BY workspace,root,path")
    _require_same_rows(old, new, "SELECT workspace,path,content_hash,COALESCE(language,'und') FROM rag_documents ORDER BY workspace,path")

    # Source hash, not the route-dependent content hash or old chunk count:
    # Nomic's bounded tokenizer can legitimately split the same source differently.
    files_sql = """SELECT f.workspace,f.path,f.source_hash,COALESCE(f.language,'und'),
        f.chunk_count,(SELECT COUNT(*) FROM chunks c WHERE c.workspace=f.workspace AND c.path=f.path),
        f.route_id,f.language,f.content_hash FROM files f ORDER BY f.workspace,f.path"""
    missing = object()
    routes: dict[str, str] = {}
    workspaces: set[str] = set()
    files = old_chunks = candidate_chunks = 0
    for a, b in zip_longest(old.execute(files_sql), new.execute(files_sql), fillvalue=missing):
        if (a is missing or b is missing or a[:4] != b[:4] or not isinstance(a[2], str)
                or len(a[2]) != 40 or any(c not in "0123456789abcdef" for c in a[2])):
            raise ValueError("Nomic shadow source coverage differs from retained index")
        workspace, _, source_hash, language, _, _, route_id, stored_language, content_hash = b
        if (type(a[4]) is not int or type(b[4]) is not int or a[4] < 0 or b[4] < 0
                or a[4] != a[5] or b[4] != b[5] or (a[4] > 0 and b[4] == 0)):
            raise ValueError("Nomic shadow or retained index has incomplete file chunks")
        if b[4] > 0:
            if language not in routes:
                route = document_route(language)
                if (not isinstance(route, dict) or route.get("operation") != "document"
                        or route.get("language") != language or route.get("embedding_space_id") != space):
                    raise ValueError("Nomic shadow document/query qualification unavailable")
                routes[language] = RAGIndexMixin._document_route_id(route)
            if route_id != routes[language]:
                raise ValueError("Nomic shadow document route differs from qualified route")
            if content_hash != stable_hash({
                "content_hash": source_hash, "language": stored_language, "route_id": route_id,
            }):
                raise ValueError("Nomic shadow file content hash differs from source and route")
        workspaces.add(workspace)
        files += 1
        old_chunks += a[4]
        candidate_chunks += b[4]
    if not files or not old_chunks or not candidate_chunks:
        raise ValueError("Nomic shadow coverage is empty or not measured")
    for con, expected_count in ((old, old_chunks), (new, candidate_chunks)):
        if con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] != expected_count:
            raise ValueError("Nomic shadow or retained index has orphan chunks")
        # Match the source producer's dense zero-based integer ordinals, not
        # only its row count. The latter also matches a missing chunk replaced
        # by a row with an out-of-range or malformed ordinal.
        if con.execute("""SELECT 1 FROM chunks c JOIN files f
                ON c.workspace=f.workspace AND c.path=f.path
                GROUP BY c.workspace,c.path
                HAVING COUNT(*)<>COUNT(DISTINCT c.chunk_no)
                    OR MIN(c.chunk_no)<>0 OR MAX(c.chunk_no)<>f.chunk_count-1
                    OR SUM(CASE WHEN typeof(c.chunk_no)<>'integer' THEN 1 ELSE 0 END)>0
                LIMIT 1""").fetchone():
            raise ValueError("Nomic shadow or retained index has incomplete chunk ordinals")
        for table in ("rag_documents", "project_file_owners"):
            if con.execute(f"SELECT 1 FROM {table} f WHERE NOT EXISTS (SELECT 1 FROM files x "
                           "WHERE x.workspace=f.workspace AND x.path=f.path) LIMIT 1").fetchone():
                raise ValueError("Nomic shadow or retained index has orphan source metadata")
    if new.execute("""SELECT 1 FROM rag_documents d JOIN files f ON f.workspace=d.workspace AND f.path=d.path
            WHERE d.content_hash IS NOT f.source_hash OR COALESCE(d.language,'und') IS NOT COALESCE(f.language,'und')
            OR d.route_id IS NOT f.route_id LIMIT 1""").fetchone():
        raise ValueError("Nomic shadow standalone document provenance differs")
    if workspace_roots is not None and (
            not isinstance(workspace_roots, Mapping) or set(workspace_roots) != workspaces):
        raise ValueError("Nomic workspace root binding inventory differs")
    verified_roots: dict[str, Path] = {}
    for workspace in workspaces:
        generation_key = RAGIndexMixin._workspace_index_generation_key(workspace)
        publication_key = RAGIndexMixin._workspace_publication_key(workspace)
        root_key = RAGIndexMixin._workspace_root_identity_key(workspace)
        identity = _meta(old, root_key)
        if (not identity or len(identity) != 64 or any(c not in "0123456789abcdef" for c in identity)
                or identity != _meta(new, root_key)):
            raise ValueError("Nomic shadow workspace root binding missing, invalid or different")
        if workspace_roots is not None:
            # Only resolve operator-supplied paths. Both snapshots already agree
            # on the stored identity, so one runtime metadata check covers both.
            root = workspace_roots[workspace]
            if type(root) is not str or not Path(root).is_absolute():
                raise ValueError("Nomic workspace root binding needs an absolute path")
            try:
                resolved, bound = _SourceChunker(candidate_config or {})._verified_workspace_root_binding(
                    workspace=workspace, root=root, metadata_only=True, connection=new)
                if not bound:
                    raise ValueError("Nomic workspace root binding missing")
                verified_roots[workspace] = resolved
            except ValueError as exc:
                raise ValueError("Nomic workspace root binding failed runtime validation") from exc
            # The root digest alone does not bind individual files. Both
            # snapshots already have identical owner and standalone keys.
            if new.execute("""
                    SELECT 1 FROM files f
                    LEFT JOIN rag_documents d ON d.workspace=f.workspace AND d.path=f.path
                    LEFT JOIN project_file_owners o ON o.workspace=f.workspace AND o.path=f.path
                    WHERE f.workspace=? AND (
                        (d.path IS NULL AND o.root IS NOT ?)
                        OR (d.path IS NOT NULL AND o.path IS NOT NULL))
                    LIMIT 1""", (workspace, str(resolved))).fetchone():
                raise ValueError("Nomic project file owner differs from workspace binding")
        for con in (old, new):
            generation = _meta(con, generation_key)
            publication = _meta(con, publication_key)
            if (not generation or not generation.isascii() or not generation.isdecimal()
                    or int(generation) < 1 or generation != str(int(generation)) or not publication
                    or publication.partition(":")[0] != generation
                    or len(publication.partition(":")[2]) != 32
                    or any(c not in "0123456789abcdef" for c in publication.partition(":")[2])):
                raise ValueError("Nomic shadow or retained index publication is incomplete")
        if (_meta(new, RAGIndexMixin._workspace_embedding_space_key(workspace)) != space
                or _meta(new, RAGIndexMixin._workspace_chunker_version_key(workspace)) != RAG_CHUNKER_VERSION):
            raise ValueError("Nomic shadow workspace embedding or chunker identity differs")
    # Stream the actual candidate payload once. Standalone documents use the
    # fragment hash directly, project chunks also bind the language and route.
    for actual_space, raw, text, digest, language, route_id, standalone in new.execute("""
            SELECT c.embedding_space,c.embedding,c.text,c.content_hash,f.language,f.route_id,d.path IS NOT NULL
            FROM chunks c JOIN files f ON f.workspace=c.workspace AND f.path=c.path
            LEFT JOIN rag_documents d ON d.workspace=c.workspace AND d.path=c.path"""):
        if type(text) is not str or not text.strip():
            raise ValueError("Nomic shadow chunk text is missing")
        fragment = _fragment_hash(text)
        expected = fragment if standalone else stable_hash({
            "chunk_hash": fragment, "language": language, "route_id": route_id,
        })
        if digest != expected:
            raise ValueError("Nomic shadow chunk content hash differs from stored text")
        if actual_space != space or not _unit256(raw):
            raise ValueError("Nomic shadow contains incomplete or invalid 256D vectors")
    lexical = _verify_lexical_rows(old, new, candidate_chunks)
    if source_snapshot is not None:
        if candidate_config is None:
            raise ValueError("Nomic source verification requires the candidate config")
        _verify_source_chunks(new, candidate_config, source_snapshot)
    scanned = None
    if type(scan_full_projects) is not bool:
        raise ValueError("Nomic full scan requires an explicit boolean")
    if scan_full_projects:
        if workspace_roots is None or candidate_config is None:
            raise ValueError("Nomic full scan requires trusted workspace roots and config")
        scanned = _verify_full_project_scan(new, candidate_config, verified_roots)
    return {"coverage_verified": True, "lexical_rows_verified": lexical,
            "full_scan_project_files": scanned,
            "source_chunks_verified": source_snapshot is not None,
            "workspace_roots_verified": workspace_roots is not None,
            "workspaces": len(workspaces), "files": files,
            "legacy_chunks": old_chunks, "candidate_chunks": candidate_chunks,
            "qualified_languages": len(routes), "legacy_fingerprint": legacy_fingerprint,
            "candidate_fingerprint": candidate_fingerprint, "embedding_space_id": space,
            "retrieval_quality_verified": False, "activation_allowed": False}


def verify_nomic_shadow_coverage(
    legacy_config: dict[str, Any], candidate_config: dict[str, Any], *,
    source_snapshot: Mapping[tuple[str, str], bytes | str] | None = None,
    workspace_roots: Mapping[str, str] | None = None,
    scan_full_projects: bool = False,
) -> dict[str, Any]:
    """Use the exact prior and proposed configurations; open existing DBs read-only.

    Caller must retain exclusive stopped/quiescent ownership and pair this
    persisted coverage with a fresh source scan and held-out retrieval comparison.
    A configuration receipt or this coverage report alone cannot activate Nomic.
    """
    if (nomic_cuda_retrieval_declared(legacy_config) or nomic_cpu_retrieval_declared(legacy_config)):
        raise ValueError("Nomic shadow needs a retained non-Nomic configuration")
    candidate_cpu = nomic_cpu_retrieval_declared(candidate_config)
    candidate_cuda = nomic_cuda_retrieval_declared(candidate_config)
    if candidate_cpu == candidate_cuda:
        raise ValueError("Nomic shadow needs exactly one declared CPU or CUDA candidate")
    state = Path(legacy_config["server"]["state_dir"]).absolute()
    if state != Path(candidate_config["server"]["state_dir"]).absolute():
        raise ValueError("Nomic shadow and retained configuration must share the same state directory")
    legacy_fingerprint = rag_index_fingerprint(legacy_config)
    candidate_fingerprint = rag_index_fingerprint(candidate_config)
    if candidate_cpu:
        space = nomic_cpu_retrieval_space_id(candidate_config)
        candidate_name = nomic_cpu_index_filename(candidate_fingerprint)
    else:
        space = nomic_cuda_retrieval_space_id(candidate_config)
        candidate_name = nomic_cuda_index_filename(candidate_fingerprint)
    paths = (state / "rag.sqlite3", state / candidate_name)
    for path in paths:
        _require_nomic_index_leaves_ordinary(path)
        if not path.is_file() or any(path.with_name(path.name + suffix).exists()
                                    for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("Nomic shadow coverage requires both existing quiescent databases")
    expected_device = "cpu" if candidate_cpu else "cuda:0"

    def qualified_document_route(language: str) -> dict[str, Any] | None:
        route = qualified_nomic_retrieval_route(candidate_config, operation="document", language=language)
        return route if _matches_declared_namespace(
            route, language=language, space=space, device=expected_device) else None

    with closing(_connect(paths[0], read_only=True)) as old, closing(_connect(paths[1], read_only=True)) as new:
        for con in (old, new):
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
        return _verify_connections(
            old, new, legacy_fingerprint=legacy_fingerprint,
            candidate_fingerprint=candidate_fingerprint, space=space,
            document_route=qualified_document_route, source_snapshot=source_snapshot,
            candidate_config=candidate_config, workspace_roots=workspace_roots,
            scan_full_projects=scan_full_projects,
        )
