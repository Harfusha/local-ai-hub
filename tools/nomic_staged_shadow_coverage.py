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
from local_ai_hub.nomic_shadow_finalizer import (
    _INVENTORY_KEY, _MAX_OWNER_BYTES, _OWNER_EVIDENCE_KEY, _TERMINAL_FIELDS,
    _source_identity, _terminal_matches_owner, candidate_build_fingerprint,
)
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


def _recorded_object(con: sqlite3.Connection, key: str) -> dict[str, Any]:
    rows = con.execute(
        "SELECT CASE WHEN typeof(value)='text' AND length(CAST(value AS BLOB)) <= ? "
        "THEN value END FROM rag_meta WHERE key=? LIMIT 2", (_MAX_OWNER_BYTES, key),
    ).fetchall()
    if len(rows) != 1 or type(rows[0][0]) is not str:
        raise ValueError("Nomic staged evidence unavailable")
    raw = rows[0][0]
    value = json.loads(raw)
    if type(value) is not dict or raw != json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False,
            ensure_ascii=key != _OWNER_EVIDENCE_KEY):
        raise ValueError("Nomic staged evidence is not canonical")
    return value


def _recorded_evidence(con: sqlite3.Connection, summary: dict[str, Any], device: str) -> dict[str, Any]:
    identity = _recorded_object(con, _IDENTITY_META_KEY)
    terminal = _recorded_object(con, _OWNER_EVIDENCE_KEY)
    inventory = _recorded_object(con, _INVENTORY_KEY)
    if (identity.get("identity_sha256") != summary["candidate_identity_sha256"]
            or identity.get("device") != device
            or set(terminal) != _TERMINAL_FIELDS or _sha(terminal) != summary["owner_receipt_sha256"]
            or not _terminal_matches_owner(terminal, identity)):
        raise ValueError("Nomic recorded owner or identity differs")
    if (set(inventory) != {"standalone_inventory_verified", "standalone_receipt_count", "workspace_count"}
            or inventory["standalone_inventory_verified"] is not True
            or type(inventory["workspace_count"]) is not int
            or type(inventory["standalone_receipt_count"]) is not int
            or inventory["standalone_receipt_count"] != summary["source_count"]):
        raise ValueError("Nomic recorded inventory differs")
    roster = _meta(con, "nomic_shadow_final_source_roster_sha256")
    return {**inventory, "identity": identity, "owner_terminal_receipt": terminal,
            "source_roster_sha256": roster,
            "build_fingerprint": _meta(con, "nomic_shadow_final_build_fingerprint"),
            "artifact_binding": {
                "source_roster_sha256": roster,
                "terminal_receipt_sha256": summary["owner_receipt_sha256"],
                "artifact_binding_sha256": _meta(con, "nomic_shadow_final_artifact_binding_sha256"),
                "artifact_sha256": summary["artifact_sha256"],
            }}


def verify_recorded_nomic_shadow_coverage(
    build_config: dict[str, Any], *, operator_summary: dict[str, Any], device: str, stage_name: str,
    workspace_roots: Mapping[str, str], source_snapshot: Mapping[tuple[str, str], bytes | str],
) -> dict[str, Any]:
    """Verify a closed stage against the independently saved local admin response."""
    summary = operator_summary
    flags = {"success": True, "terminal": True, "retryable": False, "candidate_only": True,
             "qualified": False, "activation_allowed": False, "production_authorized": False}
    digests = {"artifact_sha256", "owner_receipt_sha256", "candidate_identity_sha256"}
    # The transport may append a trace or journal request ID. It has no
    # authority over the database selection or any of the three digests.
    if (type(summary) is not dict
            or set(summary) - {"request_id"} != flags.keys() | digests | {"status", "source_count"}
            or ("request_id" in summary and (type(summary["request_id"]) is not str
                or re.fullmatch(r"[!-~]{1,128}", summary["request_id"]) is None))
            or any(summary[key] is not expected for key, expected in flags.items())
            or summary["status"] != "candidate_index_prepared_unqualified"
            or type(summary["source_count"]) is not int or summary["source_count"] < 0
            or any(type(summary[key]) is not str or not re.fullmatch(r"[a-f0-9]{64}", summary[key])
                   for key in digests)):
        raise ValueError("Nomic operator summary invalid")
    if (device not in ("cpu", "cuda:0") or type(stage_name) is not str
            or not re.fullmatch(r"final-[0-9a-f]{32}\.sqlite3", stage_name)):
        raise ValueError("Nomic recorded stage selector invalid")
    parent = _stage_parent(build_config, device)
    return _verify_closed_stage(
        build_config, stage=parent / stage_name, device=device, artifact_sha=summary["artifact_sha256"],
        workspace_roots=workspace_roots, source_snapshot=source_snapshot, operator_summary=summary.copy(),
    )


def _stage_parent(config: dict[str, Any], device: str) -> Path:
    state = Path(config["server"]["state_dir"]).absolute()
    return state / "rag-nomic-shadow" / ("cpu" if device == "cpu" else "cuda0") / ".staging"


def verify_staged_nomic_shadow_coverage(
    build_config: dict[str, Any], *, staged_result: dict[str, Any],
    workspace_roots: Mapping[str, str], source_snapshot: Mapping[tuple[str, str], bytes | str],
) -> dict[str, Any]:
    """Verify an isolated candidate against the retained index and current source.

    Roots must be the full registered workspace roster in original build order.
    Snapshot keys are standalone (workspace, path), with original raw payloads.
    """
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
    if not _terminal_matches_owner(terminal, identity):
        raise ValueError("Nomic staged terminal owner differs")
    path_value = staged_result.get("index_path")
    if type(path_value) is not str:
        raise ValueError("Nomic staged path invalid")
    return _verify_closed_stage(
        build_config, stage=Path(path_value), device=device, artifact_sha=binding.get("artifact_sha256"),
        workspace_roots=workspace_roots, source_snapshot=source_snapshot, staged_result=staged_result,
    )


def _verify_closed_stage(
    build_config: dict[str, Any], *, stage: Path, device: str, artifact_sha: str,
    workspace_roots: Mapping[str, str], source_snapshot: Mapping[tuple[str, str], bytes | str],
    staged_result: dict[str, Any] | None = None, operator_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if declared_nomic_device(build_config) is not None:
        raise ValueError("Nomic staged build requires a retained non-Nomic config")
    state = Path(build_config["server"]["state_dir"]).absolute()
    parent = _stage_parent(build_config, device)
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
    if stage.stat().st_nlink != 1 or _file_sha(stage) != artifact_sha:
        raise ValueError("Nomic staged artifact digest differs")
    if (not isinstance(workspace_roots, Mapping) or not workspace_roots
            or not isinstance(source_snapshot, Mapping)):
        raise ValueError("Nomic staged workspace roster unavailable")
    try:
        with closing(_connect_closed(retained)) as old, closing(_connect_closed(stage)) as new:
            for con in (old, new):
                con.execute("PRAGMA query_only=ON")
                con.execute("BEGIN")
            if operator_summary is not None:
                staged_result = _recorded_evidence(new, operator_summary, device)
            if staged_result is None or len(workspace_roots) != staged_result.get("workspace_count"):
                raise ValueError("Nomic staged workspace roster unavailable")
            identity = staged_result["identity"]
            terminal = staged_result["owner_terminal_receipt"]
            binding = staged_result["artifact_binding"]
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
    except (sqlite3.Error, TypeError, KeyError, RecursionError, json.JSONDecodeError) as exc:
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
