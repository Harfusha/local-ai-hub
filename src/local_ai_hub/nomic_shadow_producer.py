"""Private candidate-only Nomic RAG producer.

This module writes only a fingerprinted shadow database. It cannot qualify or
activate a production retrieval route.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Any, Iterator, TypeGuard

from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from .nomic_managed_preset import NOMIC_Q5_SHA256
from .nomic_retrieval_config import (
    nomic_shadow_candidate_identity, nomic_shadow_candidate_space_id,
)
from .rag import RAGStore
from .rag_storage import _require_nomic_index_leaves_ordinary

_IDENTITY_META_KEY = "nomic_candidate_shadow_identity"


def _owner_receipt_sha256(receipt: dict[str, Any]) -> str:
    raw = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                     allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _route(identity: dict[str, Any], language: str) -> dict[str, Any]:
    return {
        "operation": "document", "language": language,
        "model": NOMIC_V2_MOE_MODEL, "backend": "llama_cpp",
        "device": identity["device"], "model_digest": NOMIC_Q5_SHA256,
        "embedding_space_id": identity["embedding_space_id"],
        "runtime_fingerprint": identity["runtime_fingerprint"],
        "candidate_identity_sha256": identity["identity_sha256"],
        "candidate_only": True, "production_authorized": False,
    }


class _CandidateServices:
    def __init__(self, owner: Any, identity: dict[str, Any], source_store: Any,
                 startup_receipt: dict[str, Any]):
        self._startup_sha = _owner_receipt_sha256(startup_receipt)
        self._startup_keys = tuple(startup_receipt)
        self.owner = owner
        self.identity = identity
        self.source_store = source_store

    def prepare_nomic_document_chunks(self, texts: list[str], *, language: str,
                                      splitter: Any, **_kwargs: Any) -> dict[str, Any]:
        from .nomic_candidate_execution import _certified_nomic_document_chunks
        from .nomic_managed_owner import NomicOwnerError

        if (type(texts) is not list or not texts or not callable(splitter)
                or any(type(text) is not str or not text.strip() or "\0" in text for text in texts)):
            return {"success": False, "error_code": "nomic_candidate_input_invalid",
                    "terminal": True, "retryable": False}
        try:
            groups = _certified_nomic_document_chunks(
                self.owner, texts, splitter, _route(self.identity, language),
                self.owner._session_should_stop or (lambda: False))
        except NomicOwnerError:
            return {"success": False, "error_code": "nomic_candidate_chunk_fit_failed",
                    "terminal": True, "retryable": False}
        return {"success": True, "chunks": groups,
                "runtime_fingerprint": self.identity["runtime_fingerprint"],
                "embedding_space_id": self.identity["embedding_space_id"],
                "candidate_identity_sha256": self.identity["identity_sha256"],
                "candidate_only": True, "production_authorized": False}

    def embed(self, texts: list[str], *, query: bool = False, language: str = "en", **_kwargs: Any) -> dict[str, Any]:
        if (query is not False or type(texts) is not list or not texts
                or any(type(text) is not str or not text.strip() or "\0" in text for text in texts)):
            return {"success": False, "error_code": "nomic_candidate_operation_invalid",
                    "terminal": True, "retryable": False}
        from .nomic_candidate_execution import _positive_vectors

        invalid = {"success": False, "error_code": "nomic_candidate_embedding_unavailable",
                   "terminal": True, "retryable": False}
        receipt = getattr(self.owner, "_receipt", None)
        try:
            if type(receipt) is not dict or _owner_receipt_sha256(receipt) != self._startup_sha:
                return invalid
        except (TypeError, ValueError, OverflowError):
            return invalid
        count = len(texts)
        result = self.owner.embed(texts, query=False, deadline=self.owner._session_deadline,
                                  should_stop=self.owner._session_should_stop)
        if type(result) is not dict or result.get("success") is not True:
            if type(result) is dict and result.get("success") is False:
                return {k: v for k, v in result.items() if k not in ("embeddings", "vectors")}
            return invalid
        # The managed owner returns its startup fields with every batch.
        # Check the detached snapshot before projecting device and space names.
        try:
            echoed = {key: result[key] for key in self._startup_keys}
            current = getattr(self.owner, "_receipt", None)
            if (type(current) is not dict or _owner_receipt_sha256(current) != self._startup_sha
                    or _owner_receipt_sha256(echoed) != self._startup_sha
                    or not _positive_vectors(result, receipt, count, device=self.identity["device"])
                    or result.get("candidate_only", True) is not True
                    or result.get("backend", "llama_cpp") != "llama_cpp"
                    or result.get("embedding_space_id", self.identity["embedding_space_id"])
                    != self.identity["embedding_space_id"]
                    or result.get("candidate_identity_sha256", self.identity["identity_sha256"])
                    != self.identity["identity_sha256"]
                    or any(result.get(key, False) is not False for key in (
                        "degraded", "fallback", "production_authorized", "activation_allowed"))
                    or any(not math.isclose(math.hypot(*vector), 1.0, abs_tol=1e-5)
                           for vector in result["embeddings"])):
                return invalid
        except (KeyError, OverflowError, TypeError, ValueError):
            return invalid
        return {**result, "model": NOMIC_V2_MOE_MODEL, "backend": "llama_cpp",
                "device": self.identity["device"], "model_digest": NOMIC_Q5_SHA256,
                "embedding_space_id": self.identity["embedding_space_id"],
                "runtime_fingerprint": self.identity["runtime_fingerprint"],
                "candidate_identity_sha256": self.identity["identity_sha256"],
                "candidate_only": True, "production_authorized": False}


def _require_vacant_shadow_path(path: Path) -> None:
    """An absent DB with a surviving journal is still an occupied SQLite name."""
    if path.parent.resolve(strict=True) != path.parent:
        raise RuntimeError("Nomic shadow directory is redirected")
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise FileExistsError("Nomic candidate shadow index or sidecar already exists")


def _closed_stage_stamp(path: Path) -> tuple[int, int, int, int]:
    """Observe a closed private DB under the Hub's exclusive staging directory."""
    if path.resolve(strict=True) != path:
        raise ValueError("Nomic final stage is redirected")
    _require_nomic_index_leaves_ordinary(path)
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise ValueError("Nomic final stage has a SQLite sidecar")
    info = path.stat()
    return (*_file_id(info), info.st_size, info.st_mtime_ns)


def _discard_unbound_stage(built: dict[str, Any] | None,
                           stamp: tuple[int, int, int, int] | None) -> bool:
    """Remove only our unchanged, unbound file. Retain unexpected replacements."""
    if not built or type(built.get("index_path")) is not str:
        return False
    path = Path(built["index_path"])
    try:
        if stamp is None or _closed_stage_stamp(path) != stamp:
            return True
        path.unlink()
    except FileNotFoundError:
        return False
    except (OSError, RuntimeError, ValueError):
        return True
    return False


def _file_id(info: os.stat_result) -> tuple[int, int]:
    if not info.st_ino:
        raise ValueError("Nomic staging file identity unavailable")
    return info.st_dev, info.st_ino


@dataclass(frozen=True)
class _StageReservation:
    path: Path
    file_id: tuple[int, int]

    def check(self) -> tuple[int, int, int, int]:
        stamp = _closed_stage_stamp(self.path)
        if stamp[:2] != self.file_id:
            raise ValueError("Nomic staging file replaced during build")
        return stamp

    def discard(self) -> bool:
        """Leave replacements and unresolved journals together for review."""
        try:
            self.check()
            self.path.unlink()
        except FileNotFoundError:
            try:
                _require_vacant_shadow_path(self.path)
            except (OSError, RuntimeError):
                return True
        except (OSError, RuntimeError, ValueError):
            return True
        return False


def _reserve_shadow_stage(directory: Path, filename: str) -> _StageReservation:
    """Capture identity from the handle that exclusively created the DB."""
    path = directory / filename
    _require_vacant_shadow_path(path)
    with path.open("xb") as stream:
        return _StageReservation(path, _file_id(os.fstat(stream.fileno())))


class _CandidateRAGStore(RAGStore):
    _supports_candidate_shadow_storage = True

    def __init__(self, config: dict[str, Any], services: Any):
        shadow = config["nomic_candidate_shadow"]
        identity = shadow["identity"]
        stage = Path(shadow["staging_db_path"])
        device = identity["device"]
        root = Path(config["server"]["state_dir"]).absolute()
        parent = root / "rag-nomic-shadow" / ("cpu" if device == "cpu" else "cuda0") / ".staging"
        if (shadow.get("candidate_only") is not True or shadow.get("production_authorized") is not False
                or device not in ("cpu", "cuda:0") or stage.parent != parent
                or re.fullmatch(r"(?:final-)?[0-9a-f]{32}\.sqlite3", stage.name) is None
                or stage.resolve(strict=True) != stage or stage.stat().st_size != 0):
            raise RuntimeError("Nomic staging path is not a fresh private candidate")
        _require_nomic_index_leaves_ordinary(stage)
        self._reserved_stage = stage
        super().__init__(config, services=services)

    @property
    def db_path(self) -> Path:
        return self._reserved_stage

    @db_path.setter
    def db_path(self, selected: Path) -> None:
        # The base constructor opens the selected DB before returning. Refuse
        # storage implementations that resolve to the retained index *before*
        # their first schema check, cache setup or SQLite write.
        if selected != self._reserved_stage:
            raise RuntimeError("Nomic storage did not select the reserved staging path")

    def _require_nomic_document_namespace(self) -> None:
        try:
            self._require_embedding_namespace()
        except RuntimeError as exc:
            raise ValueError("private candidate namespace mismatch") from exc
        services = self.services
        if (type(services) is not _CandidateServices
                or services.identity != self._nomic_candidate_shadow_identity
                or _owner_receipt_sha256(services.owner._receipt) != services._startup_sha):
            raise ValueError("private candidate owner identity mismatch")

    def _embedding_retrieval_route(self, operation: str, *, language: str | None = None) -> dict[str, Any] | None:
        if operation != "document" or not isinstance(language, str) or not language:
            return None
        return _route(self._nomic_candidate_shadow_identity, language)


@contextmanager
def _shadow_sql(con: sqlite3.Connection, should_stop: Any) -> Iterator[None]:
    """Interrupt long checks on a private connection, without masking other SQLite errors."""
    if should_stop is None:
        yield
        return
    _check_shadow_active(should_stop)
    stopped = False

    def progress() -> bool:
        nonlocal stopped
        stopped = bool(should_stop())
        return stopped

    con.set_progress_handler(progress, 8192)
    try:
        yield
    except sqlite3.OperationalError as exc:
        if stopped and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
            raise _ShadowStopped("Nomic staging SQL stopped") from exc
        raise
    finally:
        con.set_progress_handler(None, 0)


def _assert_db_identity(path: Path, identity: dict[str, Any], *, should_stop: Any = None) -> None:
    _require_nomic_index_leaves_ordinary(path)
    # Quote literal '#' and '%' before checkpointing or changing journal mode.
    with (closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as con,
          _shadow_sql(con, should_stop)):
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute("PRAGMA journal_mode=DELETE")
        integrity = con.execute("PRAGMA integrity_check").fetchone()
        if integrity != ("ok",):
            raise RuntimeError("Nomic shadow database integrity check failed")
        rows = con.execute("SELECT value FROM rag_meta WHERE key=?", (_IDENTITY_META_KEY,)).fetchall()
        if len(rows) != 1 or json.loads(rows[0][0]) != identity:
            raise RuntimeError("Nomic shadow database identity mismatch")
    for suffix in ("-wal", "-shm", "-journal"):
        if path.with_name(path.name + suffix).exists():
            raise RuntimeError("Nomic shadow SQLite sidecar remains after close")


def _write_source_map(path: Path, workspace: str, rows: list[dict[str, Any]]) -> None:
    expected_paths = [f"source-{index:05d}.txt" for index in range(len(rows))]
    with closing(sqlite3.connect(path)) as con:
        files = con.execute(
            "SELECT path,source_hash FROM files WHERE workspace=?", (workspace,),
        ).fetchall()
        by_path = {str(candidate_path): candidate_hash for candidate_path, candidate_hash in files}
        if len(files) != len(rows) or set(by_path) != set(expected_paths):
            raise RuntimeError("Nomic shadow indexed source rows do not match receipts")
        con.execute("""
            CREATE TABLE nomic_shadow_source_map (
                candidate_workspace TEXT NOT NULL,
                candidate_path TEXT NOT NULL,
                original_workspace TEXT NOT NULL,
                root_path_sha256 TEXT NOT NULL,
                source_id TEXT NOT NULL,
                generation INTEGER NOT NULL,
                raw_content_sha256 TEXT NOT NULL,
                indexed_input_sha256 TEXT NOT NULL,
                content_bytes INTEGER NOT NULL,
                updated_at_ns INTEGER NOT NULL,
                candidate_content_hash TEXT NOT NULL,
                PRIMARY KEY(candidate_workspace,candidate_path),
                UNIQUE(original_workspace,source_id)
            )
        """)
        for candidate_path, source in zip(expected_paths, rows, strict=True):
            receipt = source["receipt"]
            indexed_bytes = source["indexed_input"].encode("utf-8")
            candidate_hash = hashlib.sha256(indexed_bytes).hexdigest()
            rag_source_hash = hashlib.sha1(indexed_bytes, usedforsecurity=False).hexdigest()
            if (candidate_hash != receipt["indexed_input_sha256"]
                    or by_path[candidate_path] != rag_source_hash):
                raise RuntimeError("Nomic shadow candidate source hash mismatch")
            con.execute("""
                INSERT INTO nomic_shadow_source_map(
                    candidate_workspace,candidate_path,original_workspace,root_path_sha256,
                    source_id,generation,raw_content_sha256,indexed_input_sha256,
                    content_bytes,updated_at_ns,candidate_content_hash
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """, (workspace, candidate_path, receipt["workspace"],
                  receipt["root_path_sha256"], receipt["source_id"], receipt["generation"],
                  receipt["raw_content_sha256"], receipt["indexed_input_sha256"],
                  receipt["content_bytes"], receipt["updated_at_ns"], candidate_hash))
        con.commit()


class _ShadowStopped(RuntimeError):
    """The admitted owner's cancellation, expiry or route fence fired."""


def _check_shadow_active(should_stop: Any) -> None:
    if should_stop is not None and should_stop():
        raise _ShadowStopped("Nomic shadow build stopped")


@contextmanager
def _shadow_source_lock(source: Any, workspace: str, should_stop: Any) -> Iterator[None]:
    """Keep waiting for a retained workspace interruptible under the owner budget."""
    _check_shadow_active(should_stop)
    lock = source._get_workspace_lock(workspace)
    if should_stop is None or not callable(getattr(lock, "acquire", None)):
        with lock:
            _check_shadow_active(should_stop)
            yield
        return

    from .rag_index_wait import RAGIndexWait

    waits = RAGIndexWait(should_stop, getattr(source, "_index_wait_timeout_seconds", 0.0))
    with waits.workspace_lock(lock) as stopped:
        if stopped is not None:
            raise _ShadowStopped("Nomic source lock wait stopped")
        yield


def _stopped_before_session() -> dict[str, Any]:
    return {"success": False, "error_code": "nomic_shadow_cancelled", "cancelled": True,
            "candidate_only": True, "production_authorized": False, "activation_allowed": False,
            "terminal": True, "retryable": False}


def _scan_shadow_workspace(store: Any, root: Path, workspace: str, should_stop: Any) -> dict[str, Any]:
    """RAG may yield successfully without having completed a workspace."""
    _check_shadow_active(should_stop)
    options = {} if should_stop is None else {"should_yield": should_stop}
    result = store.index(str(root), workspace=workspace, **options)
    _check_shadow_active(should_stop)
    if (type(result) is not dict or result.get("success") is not True
            or result.get("workspace", workspace) != workspace
            or any(result.get(key, False) is not False for key in (
                "preempted", "skipped", "partial", "cancelled", "timed_out", "in_progress",
                "outcome_unknown", "cleanup_unconfirmed", "reindex_required"))
            or any(result.get(key, []) != [] for key in (
                "read_uncertain_paths", "remaining_changed_paths", "unqualified_paths",
                "language_reindex_required"))):
        raise ValueError("Nomic project scan incomplete")
    # An empty project has no document route. RAG reports lexical-only even
    # when the workspace will subsequently receive standalone submissions.
    empty = (result.get("retrieval_mode") == "lexical_only" and result.get("degraded") is True
             and result.get("fallback") == "embedding_route_unavailable"
             and all(type(result.get(key)) is int and result[key] == 0
                     for key in ("files", "chunks", "metadata_scanned_files")))
    if not empty and (result.get("degraded", False) is not False or result.get("fallback") is not None
                      or result.get("retrieval_mode", "semantic") != "semantic"):
        raise ValueError("Nomic project scan degraded")
    return result


def _read_original_sources(source_store: Any, receipts: list[dict[str, Any]], *,
                           allow_empty: bool = False, should_stop: Any = None) -> list[dict[str, Any]] | None:
    _check_shadow_active(should_stop)
    reader = getattr(source_store, "_read_original_document_source", None)
    if (not callable(reader) or type(receipts) is not list
            or (not receipts and not allow_empty) or len(receipts) > 10000):
        return None
    rows = []
    seen = set()
    total_bytes = 0
    for receipt in receipts:
        _check_shadow_active(should_stop)
        snapshot = reader(receipt)
        _check_shadow_active(should_stop)
        if (type(snapshot) is not dict or snapshot.get("receipt") != receipt
                or type(snapshot.get("raw_content")) is not str
                or type(snapshot.get("indexed_input")) is not str
                or type(snapshot.get("title")) is not str
                or type(snapshot.get("metadata_json")) is not str):
            return None
        raw = snapshot["raw_content"].encode("utf-8")
        indexed = snapshot["indexed_input"].encode("utf-8")
        if (hashlib.sha256(raw).hexdigest() != receipt.get("raw_content_sha256")
                or len(raw) != receipt.get("content_bytes")
                or hashlib.sha256(indexed).hexdigest() != receipt.get("indexed_input_sha256")
                or receipt.get("schema") != "hub-rag-original-document-source/1"
                or type(receipt.get("source_id")) is not str
                or re.fullmatch(r"ragdoc:[a-f0-9]{64}", receipt["source_id"]) is None
                or type(receipt.get("generation")) is not int or receipt["generation"] < 1
                or type(receipt.get("workspace")) is not str
                or type(receipt.get("path")) is not str or not receipt["path"]
                or receipt["path"] != receipt["path"].strip() or "\x00" in receipt["path"]
                or type(receipt.get("root_path_sha256")) is not str
                or re.fullmatch(r"[a-f0-9]{64}", receipt["root_path_sha256"]) is None
                or type(receipt.get("updated_at_ns")) is not int or receipt["updated_at_ns"] < 1):
            return None
        source_id = receipt["source_id"]
        if source_id in seen:
            return None
        seen.add(source_id)
        total_bytes += len(indexed)
        if len(indexed) > 2_000_000 or total_bytes > 100_000_000:
            return None
        rows.append({"receipt": dict(receipt), "path": receipt["path"],
                     "raw_content": snapshot["raw_content"], "title": snapshot["title"],
                     "metadata_json": snapshot["metadata_json"],
                     "indexed_input": snapshot["indexed_input"]})
    rows.sort(key=lambda row: row["receipt"]["source_id"])
    _check_shadow_active(should_stop)
    if rows and len({row["receipt"]["workspace"] for row in rows}) != 1:
        return None
    return rows


def _source_set_identity(rows: list[dict[str, Any]]) -> str:
    projection = [{key: row["receipt"][key] for key in (
        "workspace", "path", "root_path_sha256", "source_id", "generation",
        "raw_content_sha256", "indexed_input_sha256", "content_bytes", "updated_at_ns")}
        for row in rows]
    from .cache import stable_hash
    return stable_hash(projection)


def _native_process_pair(value: Any) -> TypeGuard[list[int] | tuple[int, int]]:
    return (type(value) in (tuple, list) and len(value) == 2
            and all(type(part) is int and part > 0 for part in value))


def _shadow_identity_from_startup(startup_receipt: dict[str, Any]) -> dict[str, Any]:
    """Build only candidate routing identity from one active owner snapshot."""
    if type(startup_receipt) is not dict:
        raise ValueError("Nomic shadow startup receipt unavailable")
    model = startup_receipt.get("model")
    digest = startup_receipt.get("model_digest")
    device = {"cpu": "cpu", "CUDA0": "cuda:0"}.get(startup_receipt.get("device", ""))
    runtime = startup_receipt.get("runtime_fingerprint")
    session_id = startup_receipt.get("candidate_shadow_session_id")
    process = startup_receipt.get("native_process_identity")
    if (model != NOMIC_V2_MOE_MODEL or digest != NOMIC_Q5_SHA256 or device is None
            or type(runtime) is not str or re.fullmatch(r"[a-f0-9]{64}", runtime) is None
            or type(session_id) is not str or re.fullmatch(r"[a-f0-9]{32}", session_id) is None
            or not _native_process_pair(process)):
        raise ValueError("Nomic shadow startup identity invalid")
    space = nomic_shadow_candidate_space_id(device, runtime)
    return {
        "schema": "hub-nomic-candidate-shadow-identity/1",
        "model": model, "model_sha256": digest, "backend": "llama_cpp",
        "device": device, "runtime_fingerprint": runtime, "dimension": 256,
        "normalized": True, "input_protocol": nomic_input_protocol_id(256),
        "owner_session_id": session_id,
        "owner_startup_receipt_sha256": _owner_receipt_sha256(startup_receipt),
        "native_process_identity": list(process),
        "embedding_space_id": space, "identity_sha256": space,
        "candidate_only": True, "production_authorized": False,
    }


def _finish_final_stage(owner: Any, startup: dict[str, Any] | None, built: dict[str, Any] | None,
                        stamp: tuple[int, int, int, int] | None) -> dict[str, Any]:
    """Bind the cleanup receipt to the DB observed before leaving the owner session."""
    from .nomic_shadow_finalizer import bind_verified_nomic_terminal_receipt

    method = getattr(owner, "candidate_shadow_terminal_receipt", None)
    terminal: Any = method() if callable(method) else None
    if hasattr(terminal, "__dataclass_fields__"):
        terminal = asdict(terminal)
    if not built or built.get("success") is not True:
        return built or {"success": False, "candidate_only": True, "production_authorized": False,
                         "activation_allowed": False, "error_code": "nomic_final_candidate_failed",
                         "terminal": True, "retryable": False}
    if type(terminal) is not dict or startup is None or stamp is None:
        raise RuntimeError("Nomic final candidate owner cleanup receipt unavailable")
    verified = nomic_shadow_candidate_identity(startup, terminal)
    binding = bind_verified_nomic_terminal_receipt(
        built["index_path"], terminal, verified, built=built, expected_stamp=stamp,
    )
    return {**built, "owner_terminal_receipt": terminal, "artifact_binding": binding,
            "owner_receipt_verified": True, "candidate_only": True, "production_authorized": False,
            "activation_allowed": False, "full_coverage_verified": False}


def produce_nomic_shadow_final_index(
    config: dict[str, Any], source_store: Any, source_receipts: list[dict[str, Any]], *,
    root: str, workspace: str, owner: Any, deadline: float, should_stop: Any = None,
    store_factory: Any = _CandidateRAGStore,
) -> dict[str, Any]:
    """Build one conventional-shape staging candidate under a registered owner session."""
    from .nomic_shadow_finalizer import build_final_nomic_candidate_index

    if type(config) is not dict or type(root) is not str or type(workspace) is not str or owner is None:
        return {"success": False, "error_code": "nomic_final_candidate_request_invalid",
                "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "terminal": True, "retryable": False}
    try:
        source_rows = _read_original_sources(source_store, source_receipts, allow_empty=True, should_stop=should_stop)
    except _ShadowStopped:
        return _stopped_before_session()
    if (source_rows is None or any(row["receipt"]["workspace"] != workspace for row in source_rows)):
        return {"success": False, "error_code": "nomic_final_candidate_source_unavailable",
                "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "terminal": True, "retryable": False}
    snapshots = []
    try:
        for row in source_rows:
            _check_shadow_active(should_stop)
            metadata = json.loads(row["metadata_json"])
            if type(metadata) is not dict:
                raise ValueError("Nomic original source metadata invalid")
            snapshots.append({
                "path": row["receipt"]["path"], "receipt": row["receipt"],
                "raw_content": row["raw_content"], "title": row["title"],
                "metadata": metadata, "metadata_json": row["metadata_json"],
                "indexed_input": row["indexed_input"],
            })
        _check_shadow_active(should_stop)
    except _ShadowStopped:
        return _stopped_before_session()
    except (KeyError, TypeError, ValueError):
        return {"success": False, "error_code": "nomic_final_candidate_source_invalid",
                "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "terminal": True, "retryable": False}
    session = getattr(owner, "candidate_shadow_session", None)
    if not callable(session):
        return {"success": False, "error_code": "nomic_final_candidate_owner_unavailable",
                "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "terminal": True, "retryable": False}

    startup_receipt: dict[str, Any] | None = None
    built: dict[str, Any] | None = None
    stamp: tuple[int, int, int, int] | None = None
    try:
        with session(deadline, should_stop):
            active = getattr(owner, "_receipt", None)
            if type(active) is not dict:
                raise RuntimeError("Nomic final candidate startup receipt unavailable")
            startup_receipt = json.loads(json.dumps(
                active, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False))
            owner_identity = _shadow_identity_from_startup(startup_receipt)
            services_factory = lambda identity: _CandidateServices(owner, identity, source_store, startup_receipt)
            built = build_final_nomic_candidate_index(
                config=config, root=root, workspace=workspace, source_store=source_store,
                source_snapshots=snapshots, owner_identity=owner_identity,
                services=services_factory, store_factory=store_factory, should_stop=should_stop,
            )
            if built.get("success") is True:
                stamp = _closed_stage_stamp(Path(built["index_path"]))
        return _finish_final_stage(owner, startup_receipt, built, stamp)
    except Exception as exc:
        retained = _discard_unbound_stage(built, stamp)
        return {"staging_retained": retained, "success": False, "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "error_code": "nomic_final_candidate_owner_rejected",
                "error": str(exc), "terminal": True, "retryable": False}


def produce_nomic_shadow_final_index_set(
    config: dict[str, Any], workspace_entries: list[dict[str, Any]], *,
    owner: Any, deadline: float, should_stop: Any = None,
    store_factory: Any = _CandidateRAGStore,
) -> dict[str, Any]:
    """Build one conventional staging candidate from complete workspace source sets."""
    from .nomic_shadow_finalizer import build_final_nomic_candidate_index_set

    rejected = {"success": False, "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "terminal": True, "retryable": False}
    if type(config) is not dict or type(workspace_entries) is not list or not workspace_entries or owner is None:
        return {**rejected, "error_code": "nomic_final_candidate_request_invalid"}
    entries = []
    seen_workspaces: set[str] = set()
    seen_roots: set[str] = set()
    total_bytes = 0
    try:
        for entry in workspace_entries:
            if type(entry) is not dict or set(entry) != {"workspace", "root", "source_store", "source_receipts"}:
                raise ValueError("Nomic final workspace entry invalid")
            workspace, root = entry["workspace"], entry["root"]
            if (type(workspace) is not str or not workspace or type(root) is not str
                    or workspace in seen_workspaces):
                raise ValueError("Nomic final workspace identity invalid")
            normalized_root = os.path.normcase(os.path.abspath(root))
            if normalized_root in seen_roots:
                raise ValueError("Nomic final workspace root duplicated")
            seen_workspaces.add(workspace); seen_roots.add(normalized_root)
            source_store = entry["source_store"]
            rows = _read_original_sources(source_store, entry["source_receipts"], allow_empty=True,
                                          should_stop=should_stop)
            if rows is None or any(row["receipt"]["workspace"] != workspace for row in rows):
                raise ValueError("Nomic final original source unavailable")
            snapshots = []
            for row in rows:
                _check_shadow_active(should_stop)
                metadata = json.loads(row["metadata_json"])
                if type(metadata) is not dict:
                    raise ValueError("Nomic final original source metadata invalid")
                total_bytes += len(row["indexed_input"].encode("utf-8"))
                snapshots.append({"path": row["path"], "receipt": row["receipt"],
                                  "raw_content": row["raw_content"], "title": row["title"],
                                  "metadata": metadata, "metadata_json": row["metadata_json"],
                                  "indexed_input": row["indexed_input"]})
            if total_bytes > 100_000_000:
                raise ValueError("Nomic final source set exceeds bounds")
            entries.append({"workspace": workspace, "root": root, "source_store": source_store,
                            "source_snapshots": snapshots})
        _check_shadow_active(should_stop)
    except _ShadowStopped:
        return _stopped_before_session()
    except (KeyError, OSError, TypeError, ValueError) as exc:
        return {**rejected, "error_code": "nomic_final_candidate_source_unavailable", "error": str(exc)}

    session = getattr(owner, "candidate_shadow_session", None)
    if not callable(session):
        return {**rejected, "error_code": "nomic_final_candidate_owner_unavailable"}
    startup_receipt: dict[str, Any] | None = None
    built: dict[str, Any] | None = None
    stamp: tuple[int, int, int, int] | None = None
    try:
        with session(deadline, should_stop):
            active = getattr(owner, "_receipt", None)
            if type(active) is not dict:
                raise RuntimeError("Nomic final candidate startup receipt unavailable")
            startup_receipt = json.loads(json.dumps(
                active, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False))
            owner_identity = _shadow_identity_from_startup(startup_receipt)
            services_factory = lambda identity: _CandidateServices(
                owner, identity, entries[0]["source_store"], startup_receipt)
            built = build_final_nomic_candidate_index_set(
                config=config, workspace_entries=entries, owner_identity=owner_identity,
                services=services_factory, store_factory=store_factory, should_stop=should_stop,
            )
            if built.get("success") is True:
                stamp = _closed_stage_stamp(Path(built["index_path"]))
        return _finish_final_stage(owner, startup_receipt, built, stamp)
    except Exception as exc:
        retained = _discard_unbound_stage(built, stamp)
        return {"staging_retained": retained, **rejected, "error_code": "nomic_final_candidate_owner_rejected", "error": str(exc)}


class _ShadowSourceCleanupError(RuntimeError):
    """The direct producer could not confirm cleanup of its private sources."""


@contextmanager
def _materialized_shadow_sources(directory: Path, rows: list[dict[str, Any]],
                                 should_stop: Any) -> Iterator[Path]:
    root = directory / f"source-{secrets.token_hex(16)}"
    root.mkdir()
    root_id = _file_id(root.lstat())
    created: dict[Path, tuple[int, int]] = {}
    try:
        for index, row in enumerate(rows):
            _check_shadow_active(should_stop)
            path = root / f"source-{index:05d}.txt"
            with path.open("xb") as stream:
                created[path] = _file_id(os.fstat(stream.fileno()))
                stream.write(row["indexed_input"].encode("utf-8"))
        yield root
    finally:
        # Never recursively remove a tree that may now contain foreign files.
        try:
            if root.resolve(strict=True) != root or _file_id(root.lstat()) != root_id:
                raise ValueError("Nomic temporary source directory replaced")
            for path, expected in created.items():
                try:
                    if _file_id(path.lstat()) == expected:
                        path.unlink()
                except FileNotFoundError:
                    continue
            root.rmdir()
        except (OSError, RuntimeError, ValueError) as exc:
            raise _ShadowSourceCleanupError("Nomic temporary source cleanup unconfirmed") from exc


def produce_nomic_shadow_index(config: dict[str, Any], source_store: Any,
                               source_receipts: list[dict[str, Any]], *, owner: Any,
                               deadline: float, should_stop: Any = None,
                               store_factory: Any = _CandidateRAGStore) -> dict[str, Any]:
    """Build shadow vectors only from current, authoritative original source receipts."""
    if type(config) is not dict or owner is None:
        return {"success": False, "error_code": "nomic_shadow_request_invalid",
                "candidate_only": True, "production_authorized": False}
    state_dir = Path(config["server"]["state_dir"]).absolute()
    try:
        source_rows = _read_original_sources(source_store, source_receipts, should_stop=should_stop)
    except _ShadowStopped:
        return _stopped_before_session()
    if source_rows is None:
        return {"success": False, "error_code": "nomic_shadow_original_source_unavailable",
                "candidate_only": True, "production_authorized": False}
    session = getattr(owner, "candidate_shadow_session", None)
    if not callable(session):
        return {"success": False, "error_code": "nomic_shadow_owner_session_unavailable",
                "candidate_only": True, "production_authorized": False}
    session_result = None
    reservation: _StageReservation | None = None
    startup_receipt: dict[str, Any] | None = None
    try:
        with session(deadline, should_stop):
            startup = getattr(owner, "_receipt", None)
            if type(startup) is not dict:
                raise RuntimeError("Nomic shadow startup receipt unavailable")
            # Keep a detached canonical snapshot: the real owner clears its
            # mutable field during close before exposing the terminal receipt.
            startup_receipt = json.loads(json.dumps(
                startup, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                allow_nan=False))
            terminal_before = getattr(owner, "candidate_shadow_terminal_receipt", None)
            if callable(terminal_before) and terminal_before() is not None:
                raise RuntimeError("Nomic shadow owner session was reused")
            # Device/runtime identity is available from the active owner receipt;
            # terminal session receipt is consumed after the context closes.
            device = "cpu" if getattr(owner, "cpu_selected", False) else "cuda:0"
            runtime = startup.get("runtime_fingerprint")
            if type(runtime) is not str or re.fullmatch(r"[a-f0-9]{64}", runtime) is None:
                raise RuntimeError("Nomic shadow runtime fingerprint unavailable")
            space_id = nomic_shadow_candidate_space_id(device, runtime)
            source_set_sha256 = _source_set_identity(source_rows)
            from .cache import stable_hash
            candidate_identity_sha256 = stable_hash({"space": space_id,
                                                      "source_set_sha256": source_set_sha256})
            identity_stub = {"schema": "hub-nomic-candidate-shadow-identity/1",
                             "device": device, "runtime_fingerprint": runtime,
                             "model": NOMIC_V2_MOE_MODEL, "model_sha256": NOMIC_Q5_SHA256,
                             "backend": "llama_cpp", "dimension": 256, "normalized": True,
                             "input_protocol": nomic_input_protocol_id(256),
                             "embedding_space_id": space_id,
                             "source_set_sha256": source_set_sha256,
                             "identity_sha256": candidate_identity_sha256,
                             "candidate_only": True, "production_authorized": False}
            shadow_config = json.loads(json.dumps(config))
            models = shadow_config.setdefault("models", {})
            models.update({"embedding": NOMIC_V2_MOE_MODEL, "embedding_backend": "llama_cpp",
                           "embedding_device": device, "embedding_digest": NOMIC_Q5_SHA256,
                           "embedding_dimension": 256, "embedding_normalized": True})
            shadow_config.setdefault("rag", {})
            shadow_config["server"]["state_dir"] = str(state_dir)
            device_dir = state_dir / "rag-nomic-shadow" / ("cpu" if device == "cpu" else "cuda0")
            staging_dir = device_dir / ".staging"
            staging_dir.mkdir(parents=True, exist_ok=True)
            final = device_dir / f"{candidate_identity_sha256}.sqlite3"
            _require_vacant_shadow_path(final)
            reservation = _reserve_shadow_stage(staging_dir, f"{secrets.token_hex(16)}.sqlite3")
            stage = reservation.path
            shadow_config["nomic_candidate_shadow"] = {
                "identity": identity_stub,
                "staging_db_path": str(stage), "candidate_only": True,
                "production_authorized": False}
            shadow_identity = shadow_config["nomic_candidate_shadow"]["identity"]
            service = _CandidateServices(owner, shadow_identity, source_store, startup_receipt)
            with _materialized_shadow_sources(staging_dir, source_rows, should_stop) as materialized_root:
                reservation.check()
                store = store_factory(shadow_config, services=service)
                reservation.check()
                candidate_workspace = store.workspace_id(str(materialized_root))
                session_result = _scan_shadow_workspace(store, materialized_root, candidate_workspace, should_stop)
            reservation.check()
            _write_source_map(stage, candidate_workspace, source_rows)
            built_stamp = reservation.check()
            _check_shadow_active(should_stop)
        terminal_method = getattr(owner, "candidate_shadow_terminal_receipt", None)
        terminal = terminal_method() if callable(terminal_method) else None
        if terminal is None or reservation is None or reservation.check() != built_stamp:
            raise RuntimeError("Nomic candidate shadow cleanup receipt unavailable")
        terminal_data = asdict(terminal) if hasattr(terminal, "__dataclass_fields__") else terminal
        if (startup_receipt is None
                or terminal_data.get("startup_receipt_sha256") != _owner_receipt_sha256(startup_receipt)):
            raise RuntimeError("Nomic shadow terminal receipt does not bind captured startup")
        identity = nomic_shadow_candidate_identity(startup_receipt, terminal_data)
        identity["source_set_sha256"] = source_set_sha256
        identity["identity_sha256"] = candidate_identity_sha256
        if identity["device"] != shadow_identity["device"] or identity["runtime_fingerprint"] != shadow_identity["runtime_fingerprint"]:
            raise RuntimeError("Nomic shadow owner identity drifted during indexing")
        source_workspace = source_rows[0]["receipt"]["workspace"]
        lock_getter = getattr(source_store, "_get_workspace_lock", None)
        if not callable(lock_getter):
            raise RuntimeError("Original RAG workspace serialization unavailable")
        with _shadow_source_lock(source_store, source_workspace, should_stop):
            current_rows = _read_original_sources(source_store, source_receipts, should_stop=should_stop)
            if current_rows is None or current_rows != source_rows:
                raise RuntimeError("Nomic original source changed during candidate staging")
            if reservation.check() != built_stamp:
                raise RuntimeError("Nomic shadow index changed during owner cleanup")
            with closing(sqlite3.connect(stage.as_uri() + "?mode=rw", uri=True, timeout=0)) as con:
                con.execute("CREATE TABLE IF NOT EXISTS rag_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                con.execute("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                            (_IDENTITY_META_KEY, json.dumps(identity, sort_keys=True, separators=(",", ":"))))
                con.commit()
            _assert_db_identity(stage, identity, should_stop=should_stop)
            # The scan may have taken minutes. Recheck all leaves inside the
            # source lock and keep the no-replace operation for the DB itself.
            _check_shadow_active(should_stop)
            _require_vacant_shadow_path(final)
            reservation.check()
            if os.name == "nt":
                os.rename(stage, final)
            else:
                os.link(stage, final)
                stage.unlink()
            _require_nomic_index_leaves_ordinary(final)
        return {"success": True, "candidate_only": True, "production_authorized": False,
                "device": identity["device"], "embedding_space_id": identity["embedding_space_id"],
                "source_set_sha256": identity["source_set_sha256"],
                "index_path": str(final), "owner_terminal_receipt": terminal_data,
                "index_result": session_result}
    except Exception as exc:
        return {"success": False, "candidate_only": True, "production_authorized": False,
                "activation_allowed": False, "error": str(exc),
                "error_code": ("nomic_shadow_cancelled" if isinstance(exc, _ShadowStopped)
                               else "nomic_shadow_production_failed"),
                **({"cancelled": True} if isinstance(exc, _ShadowStopped) else {}),
                "staging_retained": reservation.discard() if reservation is not None else False,
                **({"source_cleanup_unconfirmed": True} if isinstance(exc, _ShadowSourceCleanupError) else {}),
                "terminal": True, "retryable": False}
