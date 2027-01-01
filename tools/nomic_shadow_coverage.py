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
import re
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
from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_text import decode_rag_text
from local_ai_hub.rag_workspaces import _original_document_source_id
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


def _verify_lexical_matches(con: sqlite3.Connection, workspaces: set[str] | None = None) -> dict[str, int]:
    """Sample actual FTS lookups. A content-table scan does not read postings."""
    from local_ai_hub.rag_search_helpers import fts_expanded_query_terms

    # Whole words between known separators avoid assuming how the tokenizer
    # splits identifiers, punctuation, combining marks or long token runs.
    word = re.compile(r"(?:^|[\s.,:;!?/()\[\]{}=])([^\W_]{3,48})(?=$|[\s.,:;!?/()\[\]{}=])")
    probed = hits = 0
    try:
        if workspaces is None:
            workspaces = {row[0] for row in con.execute("SELECT DISTINCT workspace FROM chunks")}
        for workspace in sorted(workspaces):
            checked = 0
            samples = con.execute(
                """SELECT path,chunk_no,text FROM chunks WHERE workspace=?
                   ORDER BY path,chunk_no LIMIT 32""", (workspace,))
            for path, ordinal, text in samples:
                match = word.search(text)
                if not match:
                    continue
                term = match[1]
                if not any(t.casefold() == term.casefold() for t in fts_expanded_query_terms(term)):
                    continue
                hit = con.execute("""
                    SELECT 1 FROM chunk_fts_path_rows m
                    CROSS JOIN chunk_fts ON chunk_fts.rowid=m.fts_rowid
                    WHERE m.workspace=? AND m.path=? AND chunk_fts.workspace=m.workspace
                      AND chunk_fts.path=m.path AND chunk_fts.chunk_no=?
                      AND chunk_fts MATCH ? LIMIT 1
                """, (workspace, path, ordinal, f'"{term}"')).fetchone()
                if hit is None:
                    raise ValueError("Nomic shadow lexical search missed the sampled chunk")
                checked += 1
                if checked == 3:
                    break
            if checked:
                probed += 1
                hits += checked
    except sqlite3.Error as exc:
        raise ValueError("Nomic shadow lexical search failed") from exc
    return {"lexical_match_workspaces": probed, "lexical_match_chunks": hits,
            "lexical_match_unprobed_workspaces": len(workspaces) - probed}


def _matches_declared_namespace(route: Any, *, language: str, space: str, device: str) -> bool:
    return (type(route) is dict and route.get("operation") == "document"
            and route.get("language") == language and route.get("backend") == "llama_cpp"
            and route.get("device") == device and route.get("embedding_space_id") == space)


class _SourceChunker(RAGStore):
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


def _standalone_source_inventory(
    con: sqlite3.Connection,
    source_snapshot: Mapping[tuple[str, str], bytes | str] | None = None,
) -> dict[str, Any]:
    """Report original standalone-source receipts without exposing source text.

    The receipt table is authoritative only when its schema is complete, every
    row binds one current standalone document, and every standalone document
    has a receipt. Legacy chunk rows alone never establish an original source.
    """
    required = {
        "workspace", "path", "root_path_sha256", "source_id", "generation", "raw_content_sha256",
        "indexed_input_sha256", "raw_content", "title", "metadata_json",
        "content_bytes", "updated_at_ns",
    }
    try:
        table = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rag_original_sources'"
        ).fetchone()
        missing_rows = con.execute("""
            SELECT COUNT(*)
            FROM rag_documents d
            LEFT JOIN project_file_owners o
              ON o.workspace=d.workspace AND o.path=d.path
            LEFT JOIN rag_original_sources s
              ON s.workspace=d.workspace AND s.path=d.path
            WHERE o.path IS NULL AND s.path IS NULL
        """).fetchone()[0] if table else con.execute("""
            SELECT COUNT(*)
            FROM rag_documents d
            LEFT JOIN project_file_owners o
              ON o.workspace=d.workspace AND o.path=d.path
            WHERE o.path IS NULL
        """).fetchone()[0]
        if not table:
            return {
                "status": "unknown_source_table_missing", "count": None,
                "missing_origin_documents": missing_rows, "inventory_sha256": None,
                "payload_status": "not_checked",
            }
        columns = {row[1] for row in con.execute("PRAGMA table_info(rag_original_sources)")}
        if not required.issubset(columns):
            return {
                "status": "unknown_source_table_schema", "count": None,
                "missing_origin_documents": missing_rows, "inventory_sha256": None,
                "payload_status": "not_checked",
            }
        orphan_rows = con.execute("""
            SELECT COUNT(*)
            FROM rag_original_sources s
            LEFT JOIN rag_documents d ON d.workspace=s.workspace AND d.path=s.path
            WHERE d.path IS NULL
        """).fetchone()[0]
        records = con.execute("""
            SELECT s.workspace,s.path,s.root_path_sha256,s.source_id,s.generation,s.raw_content_sha256,
                   s.indexed_input_sha256,s.content_bytes,s.updated_at_ns
            FROM rag_original_sources s
            JOIN rag_documents d ON d.workspace=s.workspace AND d.path=s.path
            LEFT JOIN project_file_owners o ON o.workspace=s.workspace AND o.path=s.path
            WHERE o.path IS NULL
            ORDER BY s.workspace,s.path
            LIMIT 10001
        """).fetchall()
        if len(records) > 10000:
            return {
                "status": "unknown_source_inventory_too_large", "count": None,
                "missing_origin_documents": missing_rows, "inventory_sha256": None,
                "payload_status": "not_checked",
            }
        seen = set()
        for row in records:
            workspace, path, root_digest, source_id, generation, raw_digest, input_digest, content_bytes, updated_ns = row
            if (type(workspace) is not str or not workspace or "\x00" in workspace
                    or type(path) is not str or not path or "\x00" in path
                    or type(root_digest) is not str or re.fullmatch(r"[a-f0-9]{64}", root_digest) is None
                    or type(source_id) is not str
                    or source_id != _original_document_source_id(root_digest, workspace, path)
                    or type(generation) is not int or generation < 1
                    or type(raw_digest) is not str or re.fullmatch(r"[a-f0-9]{64}", raw_digest) is None
                    or type(input_digest) is not str or re.fullmatch(r"[a-f0-9]{64}", input_digest) is None
                    or type(content_bytes) is not int or content_bytes < 0
                    or type(updated_ns) is not int or updated_ns < 1
                    or (workspace, path) in seen):
                return {
                    "status": "unknown_source_receipt_malformed", "count": None,
                    "missing_origin_documents": missing_rows, "inventory_sha256": None,
                    "payload_status": "not_checked",
                }
            seen.add((workspace, path))
        payload_status = "not_supplied"
        if source_snapshot is not None:
            payload_status = "matched"
            for workspace, path, _root_digest, _source_id, _generation, raw_digest, _input_digest, content_bytes, _updated_ns in records:
                raw = source_snapshot.get((workspace, path))
                if type(raw) is str:
                    payload = raw.encode("utf-8")
                elif type(raw) is bytes:
                    payload = raw
                else:
                    payload = None
                if (payload is None or len(payload) != content_bytes
                        or hashlib.sha256(payload).hexdigest() != raw_digest):
                    payload_status = "mismatch"
                    break
        inventory = [list(row) for row in records]
        digest = hashlib.sha256(json.dumps(
            inventory, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")).hexdigest()
        status = "verified" if missing_rows == 0 and orphan_rows == 0 else "partial_unknown"
        return {
            "status": status, "count": len(records) if status == "verified" else None,
            "receipt_rows": len(records), "missing_origin_documents": missing_rows,
            "orphan_receipts": orphan_rows, "inventory_sha256": digest,
            "payload_status": payload_status,
        }
    except (sqlite3.Error, TypeError, ValueError, OverflowError):
        return {
            "status": "unknown_source_inventory_unreadable", "count": None,
            "missing_origin_documents": None, "inventory_sha256": None,
            "payload_status": "not_checked",
        }


def _render_original_input(title: str, metadata_json: str, raw: str) -> str:
    """Mirror original-document replay, including the SQLite text contract."""
    if type(title) is not str or type(metadata_json) is not str or type(raw) is not str:
        raise ValueError("Nomic standalone source fields invalid")
    try:
        metadata = json.loads(metadata_json)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Nomic standalone source metadata invalid") from exc
    if type(metadata) is not dict:
        raise ValueError("Nomic standalone source metadata invalid")
    parts = [f"Title: {title}"]
    if metadata:
        parts.append(f"Metadata: {metadata_json}")
    parts.append(f"Content:\n{raw.strip()}")
    return "\n".join(parts)


def _standalone_final_candidate_coverage(
    legacy: sqlite3.Connection,
    candidate: sqlite3.Connection,
    source_snapshot: Mapping[tuple[str, str], bytes | str],
    source_count: int,
) -> dict[str, Any]:
    """Verify final conventional DB maps standalones to their original paths."""
    fields = (
        "candidate_workspace", "candidate_path", "original_workspace", "root_path_sha256",
        "source_id", "generation", "raw_content_sha256", "indexed_input_sha256",
        "content_bytes", "updated_at_ns", "candidate_content_hash",
    )
    try:
        columns = {row[1] for row in candidate.execute(
            "PRAGMA table_info(nomic_shadow_final_source_map)")}
        if not set(fields).issubset(columns):
            return {"status": "unknown_final_map_schema", "source_count": source_count,
                    "candidate_count": None}
        map_rows = candidate.execute(
            "SELECT " + ",".join("m." + field for field in fields)
            + ",f.source_hash,"
              "(SELECT COUNT(*) FROM files x WHERE x.workspace=m.candidate_workspace AND x.path=m.candidate_path),"
              "(SELECT COUNT(*) FROM rag_documents d WHERE d.workspace=m.candidate_workspace AND d.path=m.candidate_path),"
              "(SELECT COUNT(*) FROM project_file_owners o WHERE o.workspace=m.candidate_workspace AND o.path=m.candidate_path) "
              "FROM nomic_shadow_final_source_map m "
              "LEFT JOIN files f ON f.workspace=m.candidate_workspace AND f.path=m.candidate_path "
              "ORDER BY m.candidate_workspace,m.candidate_path"
        ).fetchall()
        originals = legacy.execute("""
            SELECT workspace,path,root_path_sha256,source_id,generation,raw_content_sha256,
                   indexed_input_sha256,title,metadata_json,content_bytes,updated_at_ns
            FROM rag_original_sources ORDER BY workspace,path
        """).fetchall()
        map_count = candidate.execute(
            "SELECT COUNT(*) FROM nomic_shadow_final_source_map").fetchone()[0]
        document_keys = candidate.execute("""
            SELECT d.workspace,d.path FROM rag_documents d
             WHERE NOT EXISTS (
                 SELECT 1 FROM project_file_owners o
                  WHERE o.workspace=d.workspace AND o.path=d.path
             )
             ORDER BY d.workspace,d.path
        """).fetchall()
    except sqlite3.Error:
        return {"status": "unknown_final_map_unreadable", "source_count": source_count,
                "candidate_count": None}
    if map_count != len(map_rows) or len(originals) != source_count or len(map_rows) != source_count:
        return {"status": "mismatch", "source_count": source_count, "candidate_count": 0}
    expected = {}
    for (workspace, path, root_digest, source_id, generation, raw_digest, input_digest,
         title, metadata_json, content_bytes, updated_ns) in originals:
        raw = source_snapshot.get((workspace, path))
        if type(raw) is str:
            raw_text = raw
        elif type(raw) is bytes:
            try:
                raw_text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return {"status": "unknown_source_payload_not_reverified",
                        "source_count": source_count, "candidate_count": None}
        else:
            return {"status": "unknown_source_payload_not_reverified",
                    "source_count": source_count, "candidate_count": None}
        try:
            indexed = _render_original_input(title, metadata_json, raw_text).encode("utf-8")
        except ValueError:
            return {"status": "mismatch", "source_count": source_count, "candidate_count": 0}
        if (len(raw_text.encode("utf-8")) != content_bytes
                or hashlib.sha256(indexed).hexdigest() != input_digest):
            return {"status": "mismatch", "source_count": source_count, "candidate_count": 0}
        key = (workspace, path)
        expected[key] = ((workspace, root_digest, source_id, generation, raw_digest,
                          input_digest, content_bytes, updated_ns), indexed)
    matched = set()
    candidate_keys = set()
    valid = 0
    for row in map_rows:
        (candidate_workspace, candidate_path, original_workspace, root_digest, source_id,
         generation, raw_digest, input_digest, content_bytes, updated_ns, candidate_hash,
         file_source_hash, file_count, document_count, owner_count) = row
        key = (original_workspace, candidate_path)
        pair = expected.get(key)
        candidate_key = (candidate_workspace, candidate_path)
        if (pair is None or key in matched or candidate_key in candidate_keys
                or candidate_workspace != original_workspace):
            return {"status": "mismatch", "source_count": source_count, "candidate_count": valid}
        matched.add(key)
        candidate_keys.add(candidate_key)
        receipt, indexed = pair
        if ((original_workspace, root_digest, source_id, generation, raw_digest,
             input_digest, content_bytes, updated_ns) != receipt
                or type(generation) is not int or type(content_bytes) is not int or type(updated_ns) is not int
                or candidate_path != key[1]
                or candidate_hash != input_digest
                or candidate_hash != hashlib.sha256(indexed).hexdigest()
                or file_source_hash != hashlib.sha1(indexed, usedforsecurity=False).hexdigest()
                or (file_count, document_count, owner_count) != (1, 1, 0)):
            return {"status": "mismatch", "source_count": source_count, "candidate_count": valid}
        valid += 1
    if matched != set(expected) or candidate_keys != {(ws, path) for ws, path in document_keys}:
        return {"status": "mismatch", "source_count": source_count, "candidate_count": valid}

    # Standalone-map coverage is one part of a complete candidate. The same
    # final DB must retain the exact project-owner roster and contain only its
    # owned project rows plus the standalone rows mapped above.
    try:
        legacy_owners = legacy.execute(
            "SELECT workspace,root,path FROM project_file_owners ORDER BY workspace,root,path"
        ).fetchall()
        candidate_owners = candidate.execute(
            "SELECT workspace,root,path FROM project_file_owners ORDER BY workspace,root,path"
        ).fetchall()
        project_pairs = {(workspace, path) for workspace, _root, path in legacy_owners}
        expected_file_pairs = sorted(candidate_keys | project_pairs)
        legacy_document_pairs = legacy.execute(
            "SELECT workspace,path FROM rag_documents ORDER BY workspace,path"
        ).fetchall()
        expected_document_pairs = sorted(candidate_keys | set(legacy_document_pairs))
        file_pairs = candidate.execute(
            "SELECT workspace,path FROM files ORDER BY workspace,path"
        ).fetchall()
        document_pairs = candidate.execute(
            "SELECT workspace,path FROM rag_documents ORDER BY workspace,path"
        ).fetchall()
        if (candidate_owners != legacy_owners
                or file_pairs != expected_file_pairs
                or document_pairs != expected_document_pairs):
            return {"status": "mismatch", "source_count": source_count, "candidate_count": valid}
        chunk_table = candidate.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunks'"
        ).fetchone()
        # Full _verify_connections checks chunk counts and dense ordinals.
        # This map-only projection rejects residual chunk groups when available.
        if chunk_table is not None:
            chunk_pairs = candidate.execute(
                "SELECT DISTINCT workspace,path FROM chunks ORDER BY workspace,path"
            ).fetchall()
            if any(pair not in set(expected_file_pairs) for pair in chunk_pairs):
                return {"status": "mismatch", "source_count": source_count, "candidate_count": valid}
    except sqlite3.Error:
        return {"status": "unknown_candidate_rows_unreadable", "source_count": source_count,
                "candidate_count": None}
    return {"status": "verified" if valid else "verified_zero",
            "source_count": source_count, "candidate_count": valid}


def _direct_chunk_roster_matches(candidate: sqlite3.Connection, expected_pairs: list[tuple[str, str]]) -> bool:
    """Every direct map entry needs a complete, dense chunk sequence and no residual rows."""
    groups = candidate.execute("""
        SELECT c.workspace,c.path,f.chunk_count,COUNT(*),COUNT(DISTINCT c.chunk_no),
               MIN(c.chunk_no),MAX(c.chunk_no),SUM(typeof(c.chunk_no) <> 'integer')
        FROM chunks c LEFT JOIN files f ON f.workspace=c.workspace AND f.path=c.path
        GROUP BY c.workspace,c.path,f.chunk_count ORDER BY c.workspace,c.path
    """)
    for pair, row in zip_longest(expected_pairs, groups):
        if pair is None or row is None or pair != (row[0], row[1]):
            return False
        declared, count, distinct, first, last, malformed = row[2:]
        if (type(declared) is not int or declared != count or count != distinct
                or first != 0 or last != count - 1 or malformed):
            return False
    return True


def _standalone_candidate_coverage(
    legacy: sqlite3.Connection,
    candidate: sqlite3.Connection,
    source_snapshot: Mapping[tuple[str, str], bytes | str] | None,
) -> dict[str, Any]:
    """Verify mapped standalone candidates against exact original submissions."""
    original = _standalone_source_inventory(legacy, source_snapshot)
    if original["status"] != "verified":
        return {"status": "unknown_original_inventory", "source_count": None, "candidate_count": None}
    if source_snapshot is None or original["payload_status"] != "matched":
        return {"status": "unknown_source_payload_not_reverified",
                "source_count": original["count"], "candidate_count": None}
    try:
        final_map = candidate.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='nomic_shadow_final_source_map'"
        ).fetchone()
    except sqlite3.Error:
        return {"status": "unknown_final_map_unreadable", "source_count": original["count"],
                "candidate_count": None}
    if final_map is not None:
        return _standalone_final_candidate_coverage(
            legacy, candidate, source_snapshot, original["count"])
    map_fields = (
        "candidate_workspace", "candidate_path", "original_workspace", "root_path_sha256",
        "source_id", "generation", "raw_content_sha256", "indexed_input_sha256",
        "content_bytes", "updated_at_ns", "candidate_content_hash",
    )
    try:
        table = candidate.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='nomic_shadow_source_map'"
        ).fetchone()
        if table is None:
            return {"status": "unknown_candidate_map_missing", "source_count": original["count"],
                    "candidate_count": None}
        columns = {row[1] for row in candidate.execute("PRAGMA table_info(nomic_shadow_source_map)")}
        if not set(map_fields).issubset(columns):
            return {"status": "unknown_candidate_map_schema", "source_count": original["count"],
                    "candidate_count": None}
        map_rows = candidate.execute(
            "SELECT " + ",".join("m." + field for field in map_fields)
            + ",f.source_hash FROM nomic_shadow_source_map m "
              "LEFT JOIN files f ON f.workspace=m.candidate_workspace AND f.path=m.candidate_path "
              "LEFT JOIN rag_documents d ON d.workspace=m.candidate_workspace AND d.path=m.candidate_path "
              "LEFT JOIN project_file_owners o ON o.workspace=m.candidate_workspace AND o.path=m.candidate_path "
              "ORDER BY m.candidate_workspace,m.candidate_path"
        ).fetchall()
    except sqlite3.Error:
        return {"status": "unknown_candidate_map_unreadable", "source_count": original["count"],
                "candidate_count": None}

    if original["count"] == 0 and not map_rows:
        try:
            unpaired_candidate_rows = any(
                candidate.execute(f"SELECT 1 FROM {table_name} LIMIT 1").fetchone() is not None
                for table_name in ("files", "rag_documents", "project_file_owners", "chunks")
            )
        except sqlite3.Error:
            return {"status": "unknown_candidate_rows_unreadable", "source_count": 0,
                    "candidate_count": None}
        if unpaired_candidate_rows:
            return {"status": "mismatch", "source_count": 0, "candidate_count": 0}
        return {"status": "verified_zero", "source_count": 0, "candidate_count": 0}

    source_rows = legacy.execute("""
        SELECT workspace,path,root_path_sha256,source_id,generation,raw_content_sha256,
               indexed_input_sha256,title,metadata_json,content_bytes,updated_at_ns
        FROM rag_original_sources ORDER BY workspace,path
    """).fetchall()
    originals: dict[tuple[str, str], tuple[tuple[Any, ...], bytes]] = {}
    for row in source_rows:
        workspace, path, root_digest, source_id, generation, raw_digest, input_digest, title, metadata_json, content_bytes, updated_ns = row
        raw = source_snapshot.get((workspace, path))
        if type(raw) is str:
            raw_text = raw
        elif type(raw) is bytes:
            try:
                raw_text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return {"status": "unknown_source_payload_not_reverified",
                        "source_count": original["count"], "candidate_count": None}
        else:
            return {"status": "unknown_source_payload_not_reverified",
                    "source_count": original["count"], "candidate_count": None}
        if (type(title) is not str or type(metadata_json) is not str
                or type(content_bytes) is not int or len(raw_text.encode("utf-8")) != content_bytes):
            return {"status": "mismatch", "source_count": original["count"], "candidate_count": None}
        try:
            indexed_bytes = _render_original_input(title, metadata_json, raw_text).encode("utf-8")
        except ValueError:
            return {"status": "mismatch", "source_count": original["count"], "candidate_count": None}
        indexed_digest = hashlib.sha256(indexed_bytes).hexdigest()
        if indexed_digest != input_digest:
            return {"status": "mismatch", "source_count": original["count"], "candidate_count": None}
        original_key = (workspace, source_id)
        originals[original_key] = (
            (workspace, root_digest, source_id, generation, raw_digest, input_digest,
             content_bytes, updated_ns), indexed_bytes,
        )

    candidate_keys: set[tuple[str, str]] = set()
    matched_originals: set[tuple[str, str]] = set()
    valid_count = 0
    mismatch = False
    for row in map_rows:
        (candidate_workspace, candidate_path, original_workspace, root_digest, source_id,
         generation, raw_digest, input_digest, content_bytes, updated_ns, candidate_hash,
         file_source_hash) = row
        candidate_key = (candidate_workspace, candidate_path)
        original_key = (original_workspace, source_id)
        if candidate_key in candidate_keys or original_key in matched_originals:
            mismatch = True
            continue
        candidate_keys.add(candidate_key)
        matched_originals.add(original_key)
        if (type(candidate_workspace) is not str or not candidate_workspace
                or type(candidate_path) is not str
                or re.fullmatch(r"source-[0-9]{5}\.txt", candidate_path) is None
                or type(original_workspace) is not str or not original_workspace
                or type(root_digest) is not str or re.fullmatch(r"[a-f0-9]{64}", root_digest) is None
                or type(source_id) is not str or re.fullmatch(r"ragdoc:[a-f0-9]{64}", source_id) is None
                or type(generation) is not int or generation < 1
                or type(raw_digest) is not str or re.fullmatch(r"[a-f0-9]{64}", raw_digest) is None
                or type(input_digest) is not str or re.fullmatch(r"[a-f0-9]{64}", input_digest) is None
                or type(content_bytes) is not int or content_bytes < 0
                or type(updated_ns) is not int or updated_ns < 1
                or type(candidate_hash) is not str or re.fullmatch(r"[a-f0-9]{64}", candidate_hash) is None):
            mismatch = True
            continue
        expected = originals.get(original_key)
        if expected is None:
            mismatch = True
            continue
        receipt, indexed_bytes = expected
        if ((original_workspace, root_digest, source_id, generation, raw_digest, input_digest,
             content_bytes, updated_ns) != receipt
                or type(candidate_hash) is not str
                or candidate_hash != input_digest
                or candidate_hash != hashlib.sha256(indexed_bytes).hexdigest()
                or type(file_source_hash) is not str
                or file_source_hash != hashlib.sha1(indexed_bytes, usedforsecurity=False).hexdigest()):
            mismatch = True
            continue
        joins = candidate.execute("""
            SELECT
              (SELECT COUNT(*) FROM files WHERE workspace=? AND path=?),
              (SELECT COUNT(*) FROM rag_documents WHERE workspace=? AND path=?),
              (SELECT COUNT(*) FROM project_file_owners WHERE workspace=? AND path=?)
        """, (candidate_workspace, candidate_path) * 3).fetchone()
        if joins != (1, 1, 1):
            mismatch = True
            continue
        valid_count += 1

    if matched_originals != set(originals) or len(map_rows) != len(originals):
        mismatch = True
    if candidate_keys:
        workspaces = {workspace for workspace, _path in candidate_keys}
        if len(workspaces) != 1:
            mismatch = True
        # The direct candidate DB is an isolated artifact. Reject residual rows
        # in every workspace, including rows outside the mapped workspace.
        if not mismatch:
            expected_pairs = sorted(candidate_keys)
            try:
                for table_name in ("files", "rag_documents", "project_file_owners"):
                    pairs = candidate.execute(
                        f"SELECT workspace,path FROM {table_name} ORDER BY workspace,path"
                    ).fetchall()
                    if pairs != expected_pairs:
                        mismatch = True
                        break
                if not mismatch and not _direct_chunk_roster_matches(candidate, expected_pairs):
                    mismatch = True
            except sqlite3.Error:
                return {"status": "unknown_candidate_rows_unreadable", "source_count": original["count"],
                        "candidate_count": None}
    if mismatch:
        return {"status": "mismatch", "source_count": original["count"], "candidate_count": valid_count}
    return {"status": "verified", "source_count": original["count"], "candidate_count": valid_count}


def _require_original_payloads(old: sqlite3.Connection, new: sqlite3.Connection,
                               originals: Mapping[tuple[str, str], bytes | str],
                               indexed: Mapping[tuple[str, str], bytes | str] | None,
                               roots: dict[str, Path], config: dict[str, Any]) -> None:
    """Bind the untrimmed submissions separately from the rendered chunk inputs."""
    from local_ai_hub.nomic_shadow_finalizer import _root_digest

    sql = """SELECT workspace,path,root_path_sha256,source_id,generation,
                    raw_content_sha256,indexed_input_sha256,raw_content,title,metadata_json,
                    content_bytes,updated_at_ns
               FROM rag_original_sources ORDER BY workspace,path"""
    try:
        # Validate both retained copies. Matching metadata alone cannot detect
        # a stale raw body or a candidate whose title has changed.
        seen = set()
        chunker = _SourceChunker(config)
        for before, after in zip_longest(old.execute(sql), new.execute(sql)):
            if (before is None or after is None or before != after
                    or any(type(a) is not type(b) for a, b in zip(before, after))):
                raise ValueError("Nomic original source payload or roster differs")
            key = (before[0], before[1])
            raw = originals.get(key)
            if type(raw) is bytes:
                raw = raw.decode("utf-8")
            if (key in seen or type(raw) is not str or raw != before[7]
                    or hashlib.sha256(raw.encode("utf-8")).hexdigest() != before[5]
                    or roots and (key[0] not in roots or _root_digest(roots[key[0]]) != before[2])):
                raise ValueError("Nomic original source or indexed input differs")
            rendered = _render_original_input(before[8], before[9], raw)
            if indexed is None:
                # The full directory scan covers project files only.
                seeds = chunker._text_chunks(rendered, size=1000, overlap=100)
                _verify_partition(new, chunker, key[0], key[1], seeds)
            else:
                supplied = indexed.get(key)
                if type(supplied) is not str or supplied != rendered:
                    raise ValueError("Nomic indexed source input differs")
            if hashlib.sha256(rendered.encode("utf-8")).hexdigest() != before[6]:
                raise ValueError("Nomic indexed source input differs")
            seen.add(key)
        if len(seen) != len(originals) or seen != set(originals):
            raise ValueError("Nomic standalone source roster differs")
    except sqlite3.Error as exc:
        raise ValueError("Nomic original source evidence unreadable") from exc


def _verify_connections(old: sqlite3.Connection, new: sqlite3.Connection, *,
                        legacy_fingerprint: str, candidate_fingerprint: str,
                        space: str, document_route: Callable[[str], dict[str, Any] | None],
                        source_snapshot: Mapping[tuple[str, str], bytes | str] | None = None,
                        standalone_snapshot: Mapping[tuple[str, str], bytes | str] | None = None,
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
    routes: dict[str, str] = {}
    workspaces: set[str] = set()
    files = old_chunks = candidate_chunks = 0
    for a, b in zip_longest(old.execute(files_sql), new.execute(files_sql)):
        if (a is None or b is None or a[:4] != b[:4] or not isinstance(a[2], str)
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
                expected_route_id = RAGIndexMixin._document_route_id(route)
                if not expected_route_id:
                    raise ValueError("Nomic shadow document route identity unavailable")
                routes[language] = expected_route_id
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
    matches = (_verify_lexical_matches(new, workspaces) if lexical else
               {"lexical_match_workspaces": 0, "lexical_match_chunks": 0,
                "lexical_match_unprobed_workspaces": len(workspaces)})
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
    # source_snapshot stores the indexed string for standalone documents.
    # Only an independent raw snapshot can establish the original submission.
    if standalone_snapshot is not None:
        if (not isinstance(standalone_snapshot, Mapping) or candidate_config is None
                or not (isinstance(source_snapshot, Mapping) or source_snapshot is None and scan_full_projects)):
            raise ValueError("Nomic standalone verification needs indexed sources or a full project scan")
        _require_original_payloads(old, new, standalone_snapshot, source_snapshot, verified_roots, candidate_config)
    standalone_inventory = _standalone_source_inventory(old, standalone_snapshot)
    standalone_coverage = _standalone_candidate_coverage(old, new, standalone_snapshot)
    if standalone_snapshot is not None and standalone_coverage["status"] not in ("verified", "verified_zero"):
        raise ValueError("Nomic standalone source coverage differs")
    return {"coverage_verified": True, "lexical_rows_verified": lexical, **matches,
            "full_scan_project_files": scanned,
            "source_chunks_verified": source_snapshot is not None,
            "workspace_roots_verified": workspace_roots is not None,
            "standalone_source_inventory": standalone_inventory,
            "standalone_candidate_coverage": standalone_coverage,
            "workspaces": len(workspaces), "files": files,
            "legacy_chunks": old_chunks, "candidate_chunks": candidate_chunks,
            "qualified_languages": len(routes), "legacy_fingerprint": legacy_fingerprint,
            "candidate_fingerprint": candidate_fingerprint, "embedding_space_id": space,
            "retrieval_quality_verified": False, "activation_allowed": False}


def verify_nomic_shadow_coverage(
    legacy_config: dict[str, Any], candidate_config: dict[str, Any], *,
    source_snapshot: Mapping[tuple[str, str], bytes | str] | None = None,
    standalone_snapshot: Mapping[tuple[str, str], bytes | str] | None = None,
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
            standalone_snapshot=standalone_snapshot,
            candidate_config=candidate_config, workspace_roots=workspace_roots,
            scan_full_projects=scan_full_projects,
        )
