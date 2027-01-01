"""Private conventional-shape Nomic candidate index builder.

Builds an isolated staging database only. It never grants production authority.
"""
from __future__ import annotations

from contextlib import ExitStack, closing
import hashlib
from itertools import zip_longest
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Any

from .cache import stable_hash
from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from .nomic_managed_preset import NOMIC_Q5_SHA256
from .nomic_retrieval_config import nomic_shadow_candidate_space_id, nomic_shadow_owner_config
from .nomic_shadow_producer import (
    _IDENTITY_META_KEY, _ShadowStopped, _assert_db_identity, _check_shadow_active,
    _closed_stage_stamp, _native_process_pair, _reserve_shadow_stage, _scan_shadow_workspace,
    _shadow_source_lock, _shadow_sql, _StageReservation,
)
from .rag_workspaces import _original_document_source_id

_RECEIPT_KEYS = {
    "schema", "workspace", "path", "root_path_sha256", "source_id", "generation",
    "raw_content_sha256", "indexed_input_sha256", "content_bytes", "updated_at_ns",
}


def _candidate_model_projection(config: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    """Project the candidate model without changing the caller's configuration."""
    projected = dict(config)
    projected["models"] = {**config.get("models", {}),
                           "embedding": NOMIC_V2_MOE_MODEL, "embedding_backend": "llama_cpp",
                           "embedding_device": identity["device"], "embedding_digest": NOMIC_Q5_SHA256,
                           "embedding_dimension": 256, "embedding_normalized": True,
                           "embedding_input_protocol": nomic_input_protocol_id(256)}
    return projected


def candidate_build_fingerprint(config: dict[str, Any], identity: dict[str, Any]) -> str:
    """Bind the actual candidate model projection and owner to this build."""
    from .rag_storage import rag_index_fingerprint

    projected = _candidate_model_projection(config, identity)
    binding = {"schema": "hub-nomic-candidate-build/1",
               "rag_fingerprint": rag_index_fingerprint(projected), "owner": identity}
    # The retained RAG fingerprint deliberately ignores the private profile.
    # Bind it only here, without changing BGE storage or the vector space.
    if "nomic_shadow" in config:
        profile = config["nomic_shadow"]
        if (nomic_shadow_owner_config(config) is None
                or profile["device"] != identity["device"]
                or profile["runtime_fingerprint"] != identity.get("runtime_fingerprint")):
            raise ValueError("Nomic staging profile differs from the observed owner")
        binding.update(schema="hub-nomic-candidate-build/2", profile_sha256=stable_hash(profile))
    return stable_hash(binding)


def _root_digest(root: Path) -> str:
    return hashlib.sha256(os.path.normcase(str(root)).encode("utf-8")).hexdigest()


def validate_final_source_snapshots(root: Path, workspace: str,
                                    snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate complete receipt-bound original paths before candidate work starts."""
    if type(snapshots) is not list or len(snapshots) > 10_000:
        raise ValueError("Nomic final index source snapshots unavailable")
    root_sha = _root_digest(root)
    rows = []
    seen_paths: set[str] = set()
    seen_ids: set[str] = set()
    total_bytes = 0
    for snapshot in snapshots:
        if type(snapshot) is not dict or set(snapshot) != {
                "path", "receipt", "raw_content", "title", "metadata", "metadata_json", "indexed_input"}:
            raise ValueError("Nomic final index source snapshot schema invalid")
        path, receipt = snapshot["path"], snapshot["receipt"]
        raw, title = snapshot["raw_content"], snapshot["title"]
        metadata, metadata_json, indexed = snapshot["metadata"], snapshot["metadata_json"], snapshot["indexed_input"]
        if (type(receipt) is not dict or set(receipt) != _RECEIPT_KEYS
                or receipt.get("schema") != "hub-rag-original-document-source/1"
                or receipt.get("workspace") != workspace or receipt.get("path") != path
                or receipt.get("root_path_sha256") != root_sha
                or type(path) is not str or not path or type(title) is not str or not title
                or path != f"doc:{title}" or type(raw) is not str or not raw.strip() or "\0" in raw
                or type(metadata) is not dict or type(metadata_json) is not str
                or type(indexed) is not str):
            raise ValueError("Nomic final index source snapshot identity invalid")
        if (type(receipt.get("generation")) is not int or receipt["generation"] < 1
                or type(receipt.get("content_bytes")) is not int
                or type(receipt.get("updated_at_ns")) is not int or receipt["updated_at_ns"] < 1
                or type(receipt.get("raw_content_sha256")) is not str
                or re.fullmatch(r"[a-f0-9]{64}", receipt["raw_content_sha256"]) is None
                or type(receipt.get("indexed_input_sha256")) is not str
                or re.fullmatch(r"[a-f0-9]{64}", receipt["indexed_input_sha256"]) is None):
            raise ValueError("Nomic final index source receipt fields invalid")
        raw_bytes, indexed_bytes = raw.encode("utf-8"), indexed.encode("utf-8")
        try:
            parsed_metadata = json.loads(metadata_json)
        except (TypeError, ValueError):
            raise ValueError("Nomic final index metadata is invalid")
        expected_parts = [f"Title: {title}"]
        if metadata:
            expected_parts.append(f"Metadata: {metadata_json}")
        expected_parts.append(f"Content:\n{raw.strip()}")
        expected_indexed = "\n".join(expected_parts)
        if (type(parsed_metadata) is not dict or parsed_metadata != metadata
                or expected_indexed != indexed
                or hashlib.sha256(raw_bytes).hexdigest() != receipt["raw_content_sha256"]
                or len(raw_bytes) != receipt["content_bytes"]
                or hashlib.sha256(indexed_bytes).hexdigest() != receipt["indexed_input_sha256"]
                or _original_document_source_id(root_sha, workspace, path) != receipt.get("source_id")):
            raise ValueError("Nomic final index source snapshot digest/path mismatch")
        if path in seen_paths or receipt["source_id"] in seen_ids:
            raise ValueError("Nomic final index source snapshot duplicates identity")
        seen_paths.add(path)
        seen_ids.add(receipt["source_id"])
        total_bytes += len(indexed_bytes)
        if len(indexed_bytes) > 2_000_000 or total_bytes > 100_000_000:
            raise ValueError("Nomic final index source snapshots exceed bounds")
        rows.append({**snapshot, "receipt": dict(receipt)})
    return sorted(rows, key=lambda row: row["receipt"]["source_id"])


def _source_identity(owner_identity: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    if (type(owner_identity) is not dict or owner_identity.get("candidate_only") is not True
            or owner_identity.get("production_authorized") is not False
            or owner_identity.get("model") != NOMIC_V2_MOE_MODEL
            or owner_identity.get("model_sha256") != NOMIC_Q5_SHA256
            or owner_identity.get("backend") != "llama_cpp"
            or owner_identity.get("device") not in ("cpu", "cuda:0")
            or owner_identity.get("dimension") != 256 or owner_identity.get("normalized") is not True
            or owner_identity.get("input_protocol") != nomic_input_protocol_id(256)
            or type(owner_identity.get("runtime_fingerprint")) is not str
            or re.fullmatch(r"[a-f0-9]{64}", owner_identity["runtime_fingerprint"]) is None
            or owner_identity.get("embedding_space_id") != owner_identity.get("identity_sha256")
            or owner_identity.get("embedding_space_id") != nomic_shadow_candidate_space_id(
                owner_identity["device"], owner_identity["runtime_fingerprint"])
            or type(owner_identity.get("owner_session_id")) is not str
            or re.fullmatch(r"[a-f0-9]{32}", owner_identity["owner_session_id"]) is None
            or type(owner_identity.get("owner_startup_receipt_sha256")) is not str
            or re.fullmatch(r"[a-f0-9]{64}", owner_identity["owner_startup_receipt_sha256"]) is None
            or type(owner_identity.get("native_process_identity")) not in (tuple, list)
            or len(owner_identity["native_process_identity"]) != 2
            or any(type(value) is not int or value < 1
                   for value in owner_identity["native_process_identity"])):
        raise ValueError("Nomic final index owner identity invalid")
    projection = [{key: row["receipt"][key] for key in (
        "workspace", "root_path_sha256", "source_id", "generation",
        "raw_content_sha256", "indexed_input_sha256", "content_bytes", "updated_at_ns")}
        | {"path": row["path"]} for row in rows]
    result = dict(owner_identity)
    result["source_set_sha256"] = stable_hash(projection)
    result["identity_sha256"] = stable_hash({"space": owner_identity["embedding_space_id"],
                                             "source_set_sha256": result["source_set_sha256"]})
    return result


def _assert_standalone_roster(con: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    """Compare both complete stage tables, including the destination workspace."""
    with ExitStack() as cursors:
        mappings = cursors.enter_context(closing(con.execute("""
            SELECT m.candidate_workspace,m.candidate_path,m.original_workspace,m.root_path_sha256,
                   m.source_id,m.generation,m.raw_content_sha256,m.indexed_input_sha256,
                   m.content_bytes,m.updated_at_ns,m.candidate_content_hash,
                   (SELECT COUNT(*) FROM files WHERE workspace=m.candidate_workspace AND path=m.candidate_path),
                   (SELECT COUNT(*) FROM rag_documents WHERE workspace=m.candidate_workspace AND path=m.candidate_path),
                   (SELECT COUNT(*) FROM project_file_owners WHERE workspace=m.candidate_workspace AND path=m.candidate_path)
              FROM nomic_shadow_final_source_map m ORDER BY m.candidate_workspace,m.candidate_path
        """)))
        originals = cursors.enter_context(closing(con.execute("""
            SELECT workspace,path,root_path_sha256,source_id,generation,raw_content_sha256,
                   indexed_input_sha256,content_bytes,updated_at_ns,raw_content,title,metadata_json
              FROM rag_original_sources ORDER BY workspace,path
        """)))
        for row in sorted(rows, key=lambda r: (r["receipt"]["workspace"], r["path"])):
            receipt = row["receipt"]
            key = (receipt["workspace"], row["path"])
            version = (receipt["root_path_sha256"], receipt["source_id"], receipt["generation"],
                       receipt["raw_content_sha256"], receipt["indexed_input_sha256"],
                       receipt["content_bytes"], receipt["updated_at_ns"])
            expected_map = (*key, receipt["workspace"], *version, receipt["indexed_input_sha256"], 1, 1, 0)
            if tuple(next(mappings, ())) != expected_map:
                raise ValueError("Nomic final index source map or standalone ownership differs")
            expected_original = (*key, *version, row["raw_content"], row["title"], row["metadata_json"])
            if tuple(next(originals, ())) != expected_original:
                raise ValueError("Nomic final index standalone receipt or payload differs")
        if next(mappings, None) is not None or next(originals, None) is not None:
            raise ValueError("Nomic final index has extra standalone rows")


def _assert_roster(entries: list[dict[str, Any]], new: sqlite3.Connection, rows: list[dict[str, Any]]) -> None:
    """Check global stage invariants once under the full set of source locks."""
    workspaces = [entry["workspace"] for entry in entries]
    placeholders = ",".join("?" for _ in workspaces)
    needed = {"rag_documents", "project_file_owners", "files", "chunks", "rag_original_sources"}

    def begin_snapshot(con: sqlite3.Connection) -> None:
        con.execute("BEGIN")
        tables = {str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not needed.issubset(tables):
            raise ValueError("Nomic final index roster schema incomplete")

    begin_snapshot(new)
    for table in sorted(needed):
        if new.execute(
                f'SELECT 1 FROM "{table}" WHERE workspace IS NULL OR workspace NOT IN ({placeholders}) LIMIT 1',
                workspaces).fetchone():
            raise ValueError("Nomic final index contains rows outside bound workspace")
    for entry in entries:
        workspace = entry["workspace"]
        with closing(entry["source_store"]._connect()) as old:
            begin_snapshot(old)
            for query in (
                "SELECT workspace,path,content_hash,COALESCE(language,'und') FROM rag_documents WHERE workspace=? ORDER BY path",
                "SELECT workspace,root,path FROM project_file_owners WHERE workspace=? ORDER BY root,path",
                "SELECT workspace,path,source_hash,COALESCE(language,'und') FROM files WHERE workspace=? ORDER BY path",
            ):
                with (closing(old.execute(query, (workspace,))) as before,
                      closing(new.execute(query, (workspace,))) as after):
                    if any(a != b for a, b in zip_longest(map(tuple, before), map(tuple, after))):
                        raise ValueError("Nomic final index conventional source roster differs")
    if new.execute("""
            SELECT 1 FROM files f WHERE typeof(f.chunk_count) != 'integer' OR f.chunk_count < 0
               OR f.chunk_count != (SELECT COUNT(*) FROM chunks c
                                     WHERE c.workspace=f.workspace AND c.path=f.path) LIMIT 1
    """).fetchone():
        raise ValueError("Nomic final index chunk roster incomplete")
    if new.execute("""
            SELECT 1 FROM chunks c LEFT JOIN files f ON f.workspace=c.workspace AND f.path=c.path
             WHERE f.path IS NULL OR typeof(c.chunk_no) != 'integer'
                OR c.chunk_no < 0 OR c.chunk_no >= f.chunk_count LIMIT 1
    """).fetchone():
        raise ValueError("Nomic final index has unmapped chunks")
    _assert_standalone_roster(new, rows)


def _final_source_roster_digest(store: Any, workspace: str) -> str:
    """Digest the full conventional source roster, separate from vector identity."""
    with closing(store._connect()) as con:
        return _roster_digest_on_connection(con, workspace)


def _roster_digest_on_connection(con: sqlite3.Connection, workspace: str) -> str:
    project_owners = [tuple(row) for row in con.execute(
        "SELECT workspace,root,path FROM project_file_owners WHERE workspace=? ORDER BY workspace,root,path",
        (workspace,),
    )]
    files = [tuple(row) for row in con.execute(
        "SELECT workspace,path,source_hash,COALESCE(language,'und'),chunk_count "
        "FROM files WHERE workspace=? ORDER BY workspace,path", (workspace,),
    )]
    standalone = [tuple(row) for row in con.execute("""
        SELECT workspace,path,root_path_sha256,source_id,generation,raw_content_sha256,
               indexed_input_sha256,content_bytes,updated_at_ns
          FROM rag_original_sources WHERE workspace=? ORDER BY workspace,path
    """, (workspace,))]
    return stable_hash({
        "schema": "hub-nomic-final-source-roster/1",
        "project_owners": project_owners,
        "files": files,
        "standalone_receipts": standalone,
    })


_TERMINAL_FIELDS = frozenset({
    "schema", "session_id", "startup_receipt_sha256", "runtime_fingerprint", "model_digest",
    "device", "native_process_identity", "terminal_ns", "cleanup_confirmed",
})
_OWNER_EVIDENCE_KEY = "nomic_shadow_final_owner_evidence"
_INVENTORY_KEY = "nomic_shadow_final_inventory"
_MAX_OWNER_BYTES = 16_384


def _files_match(con: sqlite3.Connection, expected: set[str]) -> bool:
    rows = con.execute("SELECT DISTINCT workspace FROM files LIMIT ?", (len(expected) + 1,))
    return {row[0] for row in rows} == expected


def retained_files_match(store: Any, expected: set[str], *, should_stop: Any) -> bool:
    """Cheap rejection only. Never substitute for the full check after inventory."""
    with closing(store._connect()) as con:
        con.set_progress_handler(should_stop, 4096)
        con.execute("PRAGMA query_only=ON")
        return _files_match(con, expected)


def retained_roster_issue(entries: list[dict[str, Any]], *, should_stop: Any = None) -> str | None:
    """Reject impossible full coverage before admission and after owner cleanup.

    Read only workspace identifiers and publication markers. Close each
    snapshot before returning to the owner. A clear check cannot certify
    source content, chunk partitions, retrieval quality or activation.
    """
    from .rag_index import _decode_workspace_read_uncertainty

    mismatch = "nomic_shadow_retained_roster_mismatch"
    incomplete = "nomic_shadow_retained_publication_incomplete"
    groups: dict[int, tuple[Any, set[str]]] = {}
    seen: set[str] = set()
    for entry in entries:
        workspace, store = entry["workspace"], entry["source_store"]
        if type(workspace) is not str or not workspace or workspace in seen:
            return mismatch
        seen.add(workspace)
        groups.setdefault(id(store), (store, set()))[1].add(workspace)
    if not groups:
        return mismatch

    for store, expected in groups.values():
        with closing(store._connect()) as con:
            if should_stop is not None:
                con.set_progress_handler(should_stop, 4096)
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            for key, value in con.execute("""
                    SELECT key,value FROM rag_meta WHERE key GLOB 'workspace_read_uncertainty:*'
                        OR key GLOB 'workspace_reindex_target:*'"""):
                if (type(value) is not str or not value or key.startswith("workspace_reindex_target:")
                        or _decode_workspace_read_uncertainty(value)):
                    return incomplete
            # The final verifier requires equality with the populated files
            # roster. Other tables may be empty but cannot add a workspace.
            if not _files_match(con, expected):
                return mismatch
            for table in ("project_file_owners", "rag_documents", "rag_original_sources", "chunks"):
                rows = con.execute(f"SELECT DISTINCT workspace FROM {table} LIMIT ?", (len(expected) + 1,))
                if not {row[0] for row in rows} <= expected:
                    return mismatch
    return None


def _terminal_matches_owner(terminal: dict[str, Any], identity: dict[str, Any]) -> bool:
    # CUDA0 is the native startup label. The owner emits the normalized route
    # device in its terminal receipt, just as in the verified embedding space.
    process = terminal.get("native_process_identity")
    expected = identity.get("native_process_identity")
    return (identity.get("device") in ("cpu", "cuda:0")
            and terminal.get("device") == identity["device"]
            and terminal.get("schema") == "hub-nomic-shadow-terminal-owner-receipt/1"
            and terminal.get("session_id") == identity.get("owner_session_id")
            and terminal.get("startup_receipt_sha256") == identity.get("owner_startup_receipt_sha256")
            and terminal.get("runtime_fingerprint") == identity.get("runtime_fingerprint")
            and terminal.get("model_digest") == identity.get("model_sha256")
            and terminal.get("cleanup_confirmed") is True
            and type(terminal.get("terminal_ns")) is int and terminal["terminal_ns"] > 0
            and _native_process_pair(process) and _native_process_pair(expected)
            and tuple(process) == tuple(expected))


def _binding_metadata(con: sqlite3.Connection, verified: dict[str, Any],
                      built: dict[str, Any] | None) -> str:
    """Compare the exact persisted build with the owner that just closed."""
    def value(key: str) -> str:
        rows = con.execute(
            "SELECT CASE WHEN typeof(value)='text' AND length(CAST(value AS BLOB))<=? "
            "THEN value END FROM rag_meta WHERE key=? LIMIT 2", (_MAX_OWNER_BYTES, key),
        ).fetchall()
        if len(rows) != 1 or type(rows[0][0]) is not str:
            raise ValueError("Nomic final candidate metadata unavailable")
        return rows[0][0]

    raw = value(_IDENTITY_META_KEY)
    identity = json.loads(raw)
    if type(identity) is not dict:
        raise ValueError("Nomic final candidate identity unavailable")
    source_set = identity.get("source_set_sha256")
    space = verified.get("embedding_space_id")
    if (type(source_set) is not str or not re.fullmatch(r"[a-f0-9]{64}", source_set)
            or space != nomic_shadow_candidate_space_id(verified["device"], verified["runtime_fingerprint"])):
        raise ValueError("Nomic final candidate source or space identity invalid")
    # The stage additionally binds the source set. The terminal owner proves
    # the vector space, independent of the particular inputs indexed here.
    expected = {**verified, "source_set_sha256": source_set,
                "identity_sha256": stable_hash({"space": space, "source_set_sha256": source_set})}
    if (raw != json.dumps(expected, sort_keys=True, separators=(",", ":"), allow_nan=False)
            or verified.get("identity_sha256") not in (space, expected["identity_sha256"])
            or verified.get("source_set_sha256", source_set) != source_set):
        raise ValueError("Nomic final candidate stored owner differs")
    roster = value("nomic_shadow_final_source_roster_sha256")
    fingerprint = value("nomic_shadow_final_build_fingerprint")
    if not all(re.fullmatch(r"[a-f0-9]{64}", item) for item in (roster, fingerprint)):
        raise ValueError("Nomic final candidate metadata digest unavailable")
    if built is not None and (
            roster != built["source_roster_sha256"] or fingerprint != built["build_fingerprint"]
            or raw != json.dumps(built["identity"], sort_keys=True, separators=(",", ":"), allow_nan=False)):
        raise ValueError("Nomic final candidate changed during owner cleanup")
    return roster


def bind_verified_nomic_terminal_receipt(index_path: str | Path, terminal_receipt: Any,
                                         verified_owner_identity: dict[str, Any], *,
                                         built: dict[str, Any] | None = None,
                                         expected_stamp: tuple[int, int, int, int] | None = None) -> dict[str, Any]:
    """Bind verified cleanup evidence and final source roster to a staging artifact.

    `verified_owner_identity` must come from `nomic_shadow_candidate_identity`;
    this function cannot qualify a route or authorize activation.
    """
    path = Path(index_path)
    if (type(verified_owner_identity) is not dict
            or verified_owner_identity.get("candidate_only") is not True
            or verified_owner_identity.get("production_authorized") is not False
            or not path.is_file()):
        raise ValueError("Nomic final candidate receipt binding unavailable")
    if hasattr(terminal_receipt, "__dataclass_fields__"):
        from dataclasses import asdict
        terminal_receipt = asdict(terminal_receipt)
    if type(terminal_receipt) is not dict:
        raise ValueError("Nomic final candidate terminal receipt invalid")
    if not _terminal_matches_owner(terminal_receipt, verified_owner_identity):
        raise ValueError("Nomic final candidate terminal receipt does not match verified owner")
    try:
        canonical = json.dumps(terminal_receipt, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raise ValueError("Nomic final candidate terminal receipt is not canonicalizable") from None
    # Persist only the closed schema. Never copy owner internals or source
    # payloads into metadata. The independent HTTP digest covers the final DB.
    if set(terminal_receipt) != _TERMINAL_FIELDS or len(canonical) > _MAX_OWNER_BYTES:
        raise ValueError("Nomic final candidate terminal receipt schema differs")
    terminal_sha256 = hashlib.sha256(canonical).hexdigest()
    device_dir = "cpu" if verified_owner_identity["device"] == "cpu" else "cuda0"
    if (path.parent.parts[-3:] != ("rag-nomic-shadow", device_dir, ".staging")
            or not re.fullmatch(r"final-[a-f0-9]{32}\.sqlite3", path.name)):
        raise ValueError("Nomic terminal binding requires a private final stage")
    stamp = _closed_stage_stamp(path)
    if expected_stamp is not None and stamp != expected_stamp:
        raise ValueError("Nomic final stage changed during owner cleanup")
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)) as con:
        con.execute("BEGIN IMMEDIATE")
        roster_sha256 = _binding_metadata(con, verified_owner_identity, built)
        binding_sha256 = stable_hash({
            "schema": "hub-nomic-final-artifact-binding/1",
            "source_roster_sha256": roster_sha256,
            "terminal_receipt_sha256": terminal_sha256,
            "embedding_identity_sha256": verified_owner_identity["embedding_space_id"],
            "owner_session_id": verified_owner_identity.get("owner_session_id"),
            "owner_startup_receipt_sha256": verified_owner_identity.get("owner_startup_receipt_sha256"),
        })
        evidence = {
            _OWNER_EVIDENCE_KEY: canonical.decode("utf-8"),
            "nomic_shadow_final_terminal_receipt_sha256": terminal_sha256,
            "nomic_shadow_final_artifact_binding_sha256": binding_sha256,
        }
        prior = con.execute("SELECT key,value FROM rag_meta WHERE key IN (?,?,?) LIMIT 4",
                            tuple(evidence)).fetchall()
        if prior:
            if len(prior) != len(evidence) or dict(prior) != evidence:
                raise ValueError("Nomic final candidate already has different or partial owner evidence")
        else:
            con.executemany("INSERT INTO rag_meta(key,value) VALUES(?,?)", evidence.items())
        con.commit()
        checkpoint = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if checkpoint and type(checkpoint[0]) is int and checkpoint[0] != 0:
            raise ValueError("Nomic final candidate artifact checkpoint is busy")
    closed = _closed_stage_stamp(path)
    if closed[:2] != stamp[:2]:
        raise ValueError("Nomic final stage replaced at receipt commit")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if _closed_stage_stamp(path) != closed:
        raise ValueError("Nomic final stage changed while hashing")
    return {"source_roster_sha256": roster_sha256,
            "terminal_receipt_sha256": terminal_sha256,
            "artifact_binding_sha256": binding_sha256,
            "artifact_sha256": digest.hexdigest(),
            "candidate_only": True, "production_authorized": False,
            "activation_allowed": False}


def _checked_replay(result: Any, original: dict[str, Any]) -> tuple[int, int]:
    """A fresh staging store stamps its own first generation and write time."""
    if (type(result) is not dict or result.get("success") is not True
            or result.get("embedded") is not True or result.get("degraded") is not False
            or type(result.get("chunks_ingested")) is not int or result["chunks_ingested"] < 1
            or type(result.get("embedded_chunks")) is not int
            or result["embedded_chunks"] != result["chunks_ingested"]):
        raise ValueError("Nomic standalone source replay incomplete")
    receipt = result.get("source_receipt")
    if (type(receipt) is not dict or type(receipt.get("generation")) is not int
            or receipt["generation"] != 1 or type(receipt.get("updated_at_ns")) is not int
            or receipt["updated_at_ns"] < 1 or type(receipt.get("content_bytes")) is not int
            or receipt != {**original, "generation": 1, "updated_at_ns": receipt["updated_at_ns"]}):
        raise ValueError("Nomic standalone replay receipt differs")
    return receipt["updated_at_ns"], result["chunks_ingested"]


def _preserve_source_version(con: sqlite3.Connection, row: dict[str, Any],
                             replay: tuple[int, int]) -> None:
    # Only the private staging copy can inherit the original version. Compare
    # every stored payload field and the fresh write receipt in this transaction.
    r = row["receipt"]
    timestamp, chunks = replay
    updated = con.execute("""
        UPDATE rag_original_sources SET generation=?,updated_at_ns=?
         WHERE workspace=? AND path=? AND root_path_sha256=? AND source_id=?
           AND generation=1 AND updated_at_ns=? AND raw_content_sha256=?
           AND indexed_input_sha256=? AND content_bytes=? AND raw_content=?
           AND title=? AND metadata_json=?
           AND (SELECT COUNT(*) FROM chunks WHERE workspace=? AND path=?)=?
    """, (r["generation"], r["updated_at_ns"], r["workspace"], row["path"],
          r["root_path_sha256"], r["source_id"], timestamp, r["raw_content_sha256"],
          r["indexed_input_sha256"], r["content_bytes"], row["raw_content"],
          row["title"], row["metadata_json"], r["workspace"], row["path"], chunks))
    if updated.rowcount != 1:
        raise ValueError("Nomic staged standalone payload or write receipt changed")


def _initialize_empty_stage_sources(con: sqlite3.Connection) -> None:
    """Materialize the lazy original-source schema in a project-only private stage.

    Only called after every retained inventory has verified zero twice. Never
    create source rows or execute schema text supplied by a retained database.
    Keep this DDL in sync with rag_workspaces._write_original_document_source.
    """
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


def _require_current_inventory(source_store: Any, workspace: str, rows: list[dict[str, Any]]) -> None:
    reader = getattr(source_store, "list_original_document_source_receipts", None)
    if not callable(reader):
        raise ValueError("Nomic final index authoritative standalone inventory unavailable")
    inventory = reader(workspace, standalone_only=True)
    if (type(inventory) is not dict or inventory.get("status") != "verified"
            or type(inventory.get("count")) is not int
            or type(inventory.get("receipts")) is not list
            or inventory["count"] != len(inventory["receipts"])):
        raise ValueError("Nomic final index authoritative standalone inventory unknown")

    # The store enumerates paths, while snapshot identities use source IDs.
    # Consume each validated snapshot once, without changing its digest order.
    expected = {row["receipt"]["source_id"]: row["receipt"] for row in rows}
    for receipt in inventory["receipts"]:
        if type(receipt) is not dict or type(receipt.get("source_id")) is not str:
            raise ValueError("Nomic final index standalone receipt inventory invalid")
        original = expected.pop(receipt["source_id"], None)
        if (original is None or original != receipt
                or any(type(receipt[key]) is not type(value) for key, value in original.items())):
            raise ValueError("Nomic final index standalone receipt inventory changed")
    if expected:
        raise ValueError("Nomic final index standalone receipt inventory incomplete")


def build_final_nomic_candidate_index_set(*, config: dict[str, Any],
                                          workspace_entries: list[dict[str, Any]],
                                          owner_identity: dict[str, Any], services: Any,
                                          store_factory: Any, should_stop: Any = None) -> dict[str, Any]:
    """Build one candidate DB for a complete registered workspace set."""
    reservation: _StageReservation | None = None
    try:
        if (type(config) is not dict or type(workspace_entries) is not list or not workspace_entries
                or not callable(store_factory) or services is None):
            raise ValueError("Nomic final index request invalid")
        entries = []
        seen_workspaces: set[str] = set()
        seen_roots: set[str] = set()
        all_rows = []
        for entry in workspace_entries:
            _check_shadow_active(should_stop)
            if type(entry) is not dict or set(entry) != {"workspace", "root", "source_store", "source_snapshots"}:
                raise ValueError("Nomic final index workspace entry invalid")
            workspace, source_store, root = entry["workspace"], entry["source_store"], entry["root"]
            if type(workspace) is not str or not workspace or type(root) is not str:
                raise ValueError("Nomic final index workspace identity invalid")
            canonical = Path(root).resolve(strict=True)
            if not canonical.is_dir() or workspace in seen_workspaces or str(canonical).casefold() in seen_roots:
                raise ValueError("Nomic final index workspace roots duplicate or invalid")
            seen_workspaces.add(workspace); seen_roots.add(str(canonical).casefold())
            rows = validate_final_source_snapshots(canonical, workspace, entry["source_snapshots"])
            _require_current_inventory(source_store, workspace, rows)
            source_store.require_workspace_root_metadata(workspace=workspace, root=str(canonical))
            entries.append({"workspace": workspace, "root": canonical, "source_store": source_store, "rows": rows})
            all_rows.extend(rows)
        _check_shadow_active(should_stop)
        identity = _source_identity(owner_identity, all_rows)
        build_fingerprint = candidate_build_fingerprint(config, identity)
        state_dir = Path(config["server"]["state_dir"]).absolute()
        parent = state_dir / "rag-nomic-shadow" / ("cpu" if identity["device"] == "cpu" else "cuda0") / ".staging"
        parent.mkdir(parents=True, exist_ok=True)
        reservation = _reserve_shadow_stage(parent, f"final-{secrets.token_hex(16)}.sqlite3")
        stage = reservation.path
        projected = json.loads(json.dumps(_candidate_model_projection(config, identity),
                                          sort_keys=True, separators=(",", ":"), ensure_ascii=False))
        projected["nomic_candidate_shadow"] = {"identity": identity, "staging_db_path": str(stage),
                                                "candidate_only": True, "production_authorized": False}
        candidate_services = services(identity) if callable(services) else services
        if candidate_services is None:
            raise ValueError("Nomic final index embedding service unavailable")
        reservation.check()
        store = store_factory(projected, services=candidate_services)
        reservation.check()
        if (Path(store.db_path) != stage or store.index_fingerprint != identity["identity_sha256"]
                or getattr(store, "_nomic_candidate_shadow_identity", None) != identity):
            raise ValueError("Nomic final index store did not bind staging identity")
        service_identity = getattr(candidate_services, "identity", None)
        if service_identity is not None and service_identity != identity:
            raise ValueError("Nomic final index embedding service identity differs")
        route_method = getattr(store, "_embedding_retrieval_route", None)
        if not callable(route_method):
            raise ValueError("Nomic final index store has no candidate route guard")
        route = route_method("document", language="en")
        if (type(route) is not dict or route.get("model") != NOMIC_V2_MOE_MODEL
                or route.get("backend") != "llama_cpp" or route.get("device") != identity["device"]
                or route.get("embedding_space_id") != identity["embedding_space_id"]
                or route.get("candidate_identity_sha256") != identity["identity_sha256"]
                or route.get("candidate_only") is not True
                or route.get("production_authorized") is not False):
            raise ValueError("Nomic final index document route is not identity-bound")
        results = []
        replays = {}
        for entry in entries:
            workspace, canonical, rows = entry["workspace"], entry["root"], entry["rows"]
            reservation.check()
            result = _scan_shadow_workspace(store, canonical, workspace, should_stop)
            reservation.check()
            results.append(result)
            store.require_workspace_root_metadata(workspace=workspace, root=str(canonical))
            for row in rows:
                _check_shadow_active(should_stop)
                ingested = store.ingest_document(root=str(canonical), workspace=workspace,
                                                  content=row["raw_content"], title=row["title"], metadata=row["metadata"])
                replays[workspace, row["path"]] = _checked_replay(ingested, row["receipt"])
        with ExitStack() as locks:
            for entry in entries:
                source_store = entry["source_store"]
                if not callable(getattr(source_store, "_read_original_document_source", None)) or not callable(
                        getattr(source_store, "_get_workspace_lock", None)):
                    raise ValueError("Nomic original source revalidation unavailable")
                locks.enter_context(_shadow_source_lock(source_store, entry["workspace"], should_stop))
            for entry in entries:
                source_store, workspace, rows = entry["source_store"], entry["workspace"], entry["rows"]
                _check_shadow_active(should_stop)
                _require_current_inventory(source_store, workspace, rows)
                reader = source_store._read_original_document_source
                for row in rows:
                    _check_shadow_active(should_stop)
                    current = reader(row["receipt"])
                    expected = {key: row[key] for key in (
                        "receipt", "raw_content", "title", "metadata_json", "indexed_input")}
                    if type(current) is not dict or current != expected:
                        raise ValueError("Nomic original source changed during final index staging")
            reservation.check()
            with closing(sqlite3.connect(stage.as_uri() + "?mode=rw", uri=True, timeout=0)) as con:
                if not all_rows:
                    _initialize_empty_stage_sources(con)
                con.execute("""CREATE TABLE nomic_shadow_final_source_map(
                    candidate_workspace TEXT NOT NULL,candidate_path TEXT NOT NULL,
                    original_workspace TEXT NOT NULL,root_path_sha256 TEXT NOT NULL,
                    source_id TEXT NOT NULL,generation INTEGER NOT NULL,raw_content_sha256 TEXT NOT NULL,
                    indexed_input_sha256 TEXT NOT NULL,content_bytes INTEGER NOT NULL,
                    updated_at_ns INTEGER NOT NULL,candidate_content_hash TEXT NOT NULL,
                    PRIMARY KEY(candidate_workspace,candidate_path),UNIQUE(original_workspace,source_id))""")
                for entry in entries:
                  workspace, rows = entry["workspace"], entry["rows"]
                  source_store = entry["source_store"]
                  for row in rows:
                    _check_shadow_active(should_stop)
                    r = row["receipt"]
                    _preserve_source_version(con, row, replays[workspace, row["path"]])
                    current = con.execute("SELECT root_path_sha256,source_id,generation,raw_content_sha256,indexed_input_sha256,content_bytes,updated_at_ns FROM rag_original_sources WHERE workspace=? AND path=?",
                                          (workspace, row["path"])).fetchall()
                    expected_receipt = (r["root_path_sha256"], r["source_id"], r["generation"],
                                        r["raw_content_sha256"], r["indexed_input_sha256"],
                                        r["content_bytes"], r["updated_at_ns"])
                    if len(current) != 1 or tuple(current[0]) != expected_receipt:
                        raise ValueError("Nomic final index standalone receipt differs")
                    con.execute("INSERT INTO nomic_shadow_final_source_map VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                (workspace, row["path"], workspace, r["root_path_sha256"],
                                 r["source_id"], r["generation"], r["raw_content_sha256"],
                                 r["indexed_input_sha256"], r["content_bytes"], r["updated_at_ns"],
                                 r["indexed_input_sha256"]))
                con.execute("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                            (_IDENTITY_META_KEY, json.dumps(identity, sort_keys=True, separators=(",", ":"))))
                con.commit()
            _assert_db_identity(stage, identity, should_stop=should_stop)
            # Validation, roster digests and evidence publication share one
            # private SQLite snapshot. No model work occurs inside this transaction.
            with closing(store._connect()) as con, _shadow_sql(con, should_stop):
                _assert_roster(entries, con, all_rows)
                per_workspace = [(entry["workspace"], _roster_digest_on_connection(con, entry["workspace"]))
                                 for entry in entries]
                source_roster_sha256 = stable_hash({"schema": "hub-nomic-final-source-roster-set/1",
                                                    "workspaces": per_workspace})
                inventory = {"workspace_count": len(entries), "standalone_receipt_count": len(all_rows),
                             "standalone_inventory_verified": True}
                con.execute("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                            (_INVENTORY_KEY, json.dumps(inventory, sort_keys=True, separators=(",", ":"))))
                con.execute("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                            ("nomic_shadow_final_source_roster_sha256", source_roster_sha256))
                con.execute("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                            ("nomic_shadow_final_build_fingerprint", build_fingerprint))
                _check_shadow_active(should_stop)
                con.commit()
        reservation.check()
        if candidate_build_fingerprint(config, identity) != build_fingerprint:
            raise ValueError("Nomic staging profile or chunk policy changed during build")
        return {"success": True, "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "full_coverage_verified": False,
                "identity": identity, "index_path": str(stage),
                "build_fingerprint": build_fingerprint,
                "index_result": results[0] if len(results) == 1 else results,
                "source_roster_sha256": source_roster_sha256, **inventory}
    except Exception as exc:
        return {"success": False, "candidate_only": True, "production_authorized": False,
                "activation_allowed": False,
                "error_code": ("nomic_shadow_cancelled" if isinstance(exc, _ShadowStopped)
                               else "nomic_final_candidate_rejected"),
                **({"cancelled": True} if isinstance(exc, _ShadowStopped) else {}),
                "error": str(exc), "terminal": True, "retryable": False,
                "staging_retained": reservation.discard() if reservation is not None else False}


def build_final_nomic_candidate_index(*, config: dict[str, Any], root: str,
                                      workspace: str, source_store: Any,
                                      source_snapshots: list[dict[str, Any]],
                                      owner_identity: dict[str, Any], services: Any,
                                      store_factory: Any, should_stop: Any = None) -> dict[str, Any]:
    return build_final_nomic_candidate_index_set(
        config=config,
        workspace_entries=[{"workspace": workspace, "root": root, "source_store": source_store,
                            "source_snapshots": source_snapshots}],
        owner_identity=owner_identity, services=services, store_factory=store_factory, should_stop=should_stop,
    )
