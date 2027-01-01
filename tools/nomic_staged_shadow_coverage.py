"""Read-only verification of a closed Nomic finalizer artifact.

Caller supplies the build config, complete ordered registered roots, original
standalone payloads and owner result. Operator must keep indexes and roots
quiescent. No retrieval qualification or activation authority is granted.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from local_ai_hub.cache import stable_hash
from local_ai_hub.nomic_retrieval_config import declared_nomic_device
from local_ai_hub.nomic_shadow_finalizer import _source_identity, candidate_build_fingerprint
from local_ai_hub.nomic_shadow_producer import _IDENTITY_META_KEY, _route
from local_ai_hub.rag_storage import _require_nomic_index_leaves_ordinary, rag_index_fingerprint
from tools.nomic_shadow_coverage import (
    _SourceChunker, _meta, _standalone_candidate_coverage, _verify_connections, _verify_partition,
)


def _sha(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _file_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _closed_file(path: Path) -> None:
    _require_nomic_index_leaves_ordinary(path)
    if not path.is_file() or any(path.with_name(path.name + suffix).exists()
                                 for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("Nomic staged coverage requires existing quiescent databases")


def _connect_closed(path: Path) -> sqlite3.Connection:
    # A normal mode=ro connection can create WAL/SHM files for a WAL-mode
    # database. Immutable is safe only under the caller's quiescent ownership
    # contract and after rejecting all sidecars.
    _closed_file(path)
    return sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)


def _file_identity(path: Path) -> tuple[int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _roster(con: sqlite3.Connection, workspace: str) -> str:
    owners = con.execute("SELECT workspace,root,path FROM project_file_owners "
                         "WHERE workspace=? ORDER BY workspace,root,path", (workspace,)).fetchall()
    files = con.execute("SELECT workspace,path,source_hash,COALESCE(language,'und'),chunk_count "
                        "FROM files WHERE workspace=? ORDER BY workspace,path", (workspace,)).fetchall()
    sources = con.execute("""SELECT workspace,path,root_path_sha256,source_id,generation,
        raw_content_sha256,indexed_input_sha256,content_bytes,updated_at_ns
        FROM rag_original_sources WHERE workspace=? ORDER BY workspace,path""", (workspace,)).fetchall()
    return stable_hash({"schema": "hub-nomic-final-source-roster/1",
                        "project_owners": owners, "files": files, "standalone_receipts": sources})


def verify_staged_nomic_shadow_coverage(
    build_config: dict[str, Any], *, staged_result: dict[str, Any],
    workspace_roots: Mapping[str, str], source_snapshot: Mapping[tuple[str, str], bytes | str],
) -> dict[str, Any]:
    """Verify an isolated candidate against the retained index and current source.

    Roots must be the full registered workspace roster in original build order.
    Snapshot keys are standalone (workspace, path), with original raw payloads.
    """
    if declared_nomic_device(build_config) is not None:
        raise ValueError("Nomic staged build requires a retained non-Nomic config")
    state = Path(build_config["server"]["state_dir"]).absolute()
    if (type(staged_result) is not dict or staged_result.get("success") is not True
            or staged_result.get("owner_receipt_verified") is not True
            or staged_result.get("standalone_inventory_verified") is not True
            or type(staged_result.get("standalone_receipt_count")) is not int
            or type(staged_result.get("workspace_count")) is not int
            or staged_result.get("full_coverage_verified") is not False
            or staged_result.get("candidate_only") is not True
            or staged_result.get("production_authorized") is not False
            or staged_result.get("activation_allowed") is not False):
        raise ValueError("Nomic staged owner result invalid")
    identity = staged_result.get("identity")
    terminal = staged_result.get("owner_terminal_receipt")
    binding = staged_result.get("artifact_binding")
    if type(identity) is not dict or type(terminal) is not dict or type(binding) is not dict:
        raise ValueError("Nomic staged identity or terminal binding unavailable")
    if (binding.get("candidate_only") is not True
            or binding.get("production_authorized") is not False
            or binding.get("activation_allowed") is not False):
        raise ValueError("Nomic staged artifact binding is not candidate-only")
    device = identity.get("device")
    if device not in ("cpu", "cuda:0"):
        raise ValueError("Nomic staged device invalid")
    if (terminal.get("schema") != "hub-nomic-shadow-terminal-owner-receipt/1"
            or terminal.get("session_id") != identity.get("owner_session_id")
            or terminal.get("startup_receipt_sha256") != identity.get("owner_startup_receipt_sha256")
            or terminal.get("runtime_fingerprint") != identity.get("runtime_fingerprint")
            or terminal.get("model_digest") != identity.get("model_sha256")
            or terminal.get("device") != ("cpu" if device == "cpu" else "CUDA0")
            or terminal.get("cleanup_confirmed") is not True
            or type(terminal.get("terminal_ns")) is not int or terminal["terminal_ns"] < 1
            or type(terminal.get("native_process_identity")) not in (list, tuple)
            or list(terminal["native_process_identity"]) != identity.get("native_process_identity")):
        raise ValueError("Nomic staged terminal owner differs")
    path_value = staged_result.get("index_path")
    if type(path_value) is not str:
        raise ValueError("Nomic staged path invalid")
    stage = Path(path_value)
    parent = state / "rag-nomic-shadow" / ("cpu" if device == "cpu" else "cuda0") / ".staging"
    if (not stage.is_absolute() or stage.parent != parent
            or re.fullmatch(r"final-[0-9a-f]{32}\.sqlite3", stage.name) is None
            or stage.resolve() != stage or parent.resolve() != parent):
        raise ValueError("Nomic staged path is outside the configured staging directory")
    retained = state / "rag.sqlite3"
    if retained.resolve() != retained:
        raise ValueError("Nomic retained index path is not ordinary")
    for path in (retained, stage):
        _closed_file(path)
    original_files = tuple(_file_identity(path) for path in (retained, stage))
    if _file_sha(stage) != binding.get("artifact_sha256"):
        raise ValueError("Nomic staged artifact digest differs")
    if (not isinstance(workspace_roots, Mapping) or not workspace_roots
            or not isinstance(source_snapshot, Mapping)
            or len(workspace_roots) != staged_result.get("workspace_count")):
        raise ValueError("Nomic staged workspace roster unavailable")
    try:
        with closing(_connect_closed(retained)) as old, closing(_connect_closed(stage)) as new:
            for con in (old, new):
                con.execute("PRAGMA query_only=ON")
                con.execute("BEGIN")
            # Compare the complete global roster, including original payloads.
            # Receipt hashes alone cannot detect a changed raw body or title.
            from itertools import zip_longest

            source_rows_sql = """SELECT workspace,path,root_path_sha256,source_id,generation,
                raw_content_sha256,indexed_input_sha256,raw_content,title,metadata_json,
                content_bytes,updated_at_ns FROM rag_original_sources ORDER BY workspace,path"""
            missing = object()
            if any(left != right for left, right in zip_longest(
                    old.execute(source_rows_sql), new.execute(source_rows_sql), fillvalue=missing)):
                raise ValueError("Nomic staged original source payload or roster differs")
            rows = old.execute("""SELECT workspace,path,root_path_sha256,source_id,generation,
                raw_content_sha256,indexed_input_sha256,content_bytes,updated_at_ns
                FROM rag_original_sources ORDER BY workspace,source_id""").fetchall()
            keys = {(r[0], r[1]) for r in rows}
            if (keys != set(source_snapshot) or len(keys) != len(rows)
                    or len(rows) != staged_result["standalone_receipt_count"]):
                raise ValueError("Nomic staged original source roster differs")
            receipts = []
            for workspace, root in workspace_roots.items():
                if type(workspace) is not str or not workspace or type(root) is not str:
                    raise ValueError("Nomic staged workspace identity invalid")
                for ws, path, root_sha, source_id, generation, raw_sha, input_sha, size, updated in rows:
                    if ws == workspace:
                        receipts.append({"path": path, "receipt": {
                            "workspace": ws, "root_path_sha256": root_sha, "source_id": source_id,
                            "generation": generation, "raw_content_sha256": raw_sha,
                            "indexed_input_sha256": input_sha, "content_bytes": size,
                            "updated_at_ns": updated}})
            if len(receipts) != len(rows):
                raise ValueError("Nomic staged source outside registered workspace roster")
            owner_identity = {**identity, "identity_sha256": identity.get("embedding_space_id")}
            if _source_identity(owner_identity, receipts) != identity:
                raise ValueError("Nomic staged owner/source identity differs")
            stored = _meta(new, _IDENTITY_META_KEY)
            if stored is None or json.loads(stored) != identity:
                raise ValueError("Nomic staged database identity differs")
            build = candidate_build_fingerprint(build_config, identity)
            if (_meta(new, "nomic_shadow_final_build_fingerprint") != build
                    or staged_result.get("build_fingerprint") != build):
                raise ValueError("Nomic staged build configuration differs")
            roster = stable_hash({"schema": "hub-nomic-final-source-roster-set/1",
                                  "workspaces": [(ws, _roster(new, ws)) for ws in workspace_roots]})
            terminal_sha = _sha(terminal)
            binding_sha = stable_hash({
                "schema": "hub-nomic-final-artifact-binding/1", "source_roster_sha256": roster,
                "terminal_receipt_sha256": terminal_sha, "embedding_identity_sha256": identity["embedding_space_id"],
                "owner_session_id": identity["owner_session_id"],
                "owner_startup_receipt_sha256": identity["owner_startup_receipt_sha256"],
            })
            for name, actual, expected in (
                ("stored roster", _meta(new, "nomic_shadow_final_source_roster_sha256"), roster),
                ("stored terminal", _meta(new, "nomic_shadow_final_terminal_receipt_sha256"), terminal_sha),
                ("stored binding", _meta(new, "nomic_shadow_final_artifact_binding_sha256"), binding_sha),
                ("producer roster", staged_result.get("source_roster_sha256"), roster),
                ("receipt roster", binding.get("source_roster_sha256"), roster),
                ("receipt terminal", binding.get("terminal_receipt_sha256"), terminal_sha),
                ("receipt binding", binding.get("artifact_binding_sha256"), binding_sha),
            ):
                if actual != expected:
                    raise ValueError(f"Nomic staged {name} differs")
            report = _verify_connections(
                old, new, legacy_fingerprint=rag_index_fingerprint(build_config),
                candidate_fingerprint=identity["identity_sha256"], space=identity["embedding_space_id"],
                document_route=lambda language: _route(identity, language),
                candidate_config=build_config, workspace_roots=workspace_roots, scan_full_projects=True,
            )
            standalone = _standalone_candidate_coverage(old, new, source_snapshot)
            if standalone.get("status") not in ("verified", "verified_zero"):
                raise ValueError("Nomic staged standalone source coverage differs")
            # Hashes on chunks alone do not prove their text came from the
            # original submission. Reconstruct the exact indexed input and
            # replay the permitted deterministic partition for each document.
            chunker = _SourceChunker(build_config)
            for ws, path, title, metadata_json in old.execute(
                    "SELECT workspace,path,title,metadata_json FROM rag_original_sources"):
                raw = source_snapshot[(ws, path)]
                if type(raw) is bytes:
                    raw = raw.decode("utf-8")
                metadata = json.loads(metadata_json)
                parts = [f"Title: {title}"]
                if metadata:
                    parts.append(f"Metadata: {metadata_json}")
                parts.append(f"Content:\n{raw.strip()}")
                seeds = chunker._text_chunks("\n".join(parts), size=1000, overlap=100)
                _verify_partition(new, chunker, ws, path, seeds)
    except (sqlite3.Error, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("Nomic staged coverage evidence is unreadable") from exc
    for path in (retained, stage):
        _closed_file(path)
    if original_files != tuple(_file_identity(path) for path in (retained, stage)):
        raise ValueError("Nomic staged or retained index changed during verification")
    if _file_sha(stage) != binding.get("artifact_sha256"):
        raise ValueError("Nomic staged artifact changed during verification")
    return {**report, "standalone_candidate_coverage": standalone,
            "source_roster_sha256": roster, "build_fingerprint": build,
            "artifact_sha256": binding["artifact_sha256"], "candidate_only": True,
            "production_authorized": False, "activation_allowed": False,
            "retrieval_quality_verified": False}
