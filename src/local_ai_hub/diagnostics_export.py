from __future__ import annotations

import importlib.metadata
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote_plus

from .sqlite_support import connect_sqlite


DEFAULT_MAX_ARCHIVE_BYTES = 8 * 1024 * 1024 * 1024
DEFAULT_MAX_SOURCE_BYTES = 64 * 1024 * 1024 * 1024
_COPY_CHUNK_SIZE = 64 * 1024
_CORE_DATABASES = {"telemetry.sqlite3", "endpoint_stats.sqlite3", "debug_traces.sqlite3"}
_DATABASE_SUFFIXES = {".sqlite", ".sqlite3", ".db"}
_STATE_TEXT_SUFFIXES = {".log", ".jsonl"}
_SOURCE_SUFFIXES = {
    ".py", ".md", ".toml", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".sql",
    ".html", ".js", ".ts", ".tsx", ".css", ".sh", ".ps1", ".lock", ".in",
}
_MODEL_SUFFIXES = {".bin", ".gguf", ".ggml", ".safetensors", ".onnx", ".pt", ".pth", ".tflite", ".mlx"}
_SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules", "dist", "build",
    "models", "model", "model-cache", "model_cache", "downloads", "hf_cache",
    "ollama-models", "llama-models", "openvino-cache", "diagnostic-exports",
}
_SECRET_KEY_PARTS = (
    "api_key", "apikey", "access_key", "accesstoken", "secret", "password", "passphrase",
    "credential", "token", "authorization", "bearer", "private_key", "session_key",
    "signature", "sig", "access_key_id", "accesskey", "accesskeyid", "privatekey", "sessionkey",
    "refreshtoken", "idtoken", "clientsecret",
)
_URL_CREDENTIALS = re.compile(r"(?i)(?<![a-z0-9+.-])([a-z][a-z0-9+.-]*://)[^/?#\s]*@")
_QUERY_PARAMETER_HEAD = re.compile(r"[?&#]([^=?&#\s]+)=")
_QUERY_PARAMETER_BOUNDARY = re.compile(r"[&#\s]")
_PRIVATE_KEY_HEADER = re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----(?:\r?\n|\\n)")
_PRIVATE_SOURCE_NAMES = re.compile(
    r"^(?:\.env|\.netrc|\.local-ai|config(?:\.[^.]+)*\.toml|credentials?|secrets?|private[_-]?key|"
    r"service[_-]?account|id_(?:rsa|dsa|ecdsa|ed25519))(?:\.|$)", re.IGNORECASE,
)


_LAYA_CANDIDATE_MEMBER = "laya/candidates.train.jsonl"


def _staged_laya_member(path: Path) -> bool:
    # A previous opt-in must not authorize inclusion in a later support archive.
    return "/".join(path.parts[-2:]).casefold() == _LAYA_CANDIDATE_MEMBER


def _private_training_path(path: Path) -> bool:
    parts = tuple(part.casefold() for part in path.parts)
    return (_staged_laya_member(path)
            or any(parts[i:i+2] == ("model-training", "data") for i in range(len(parts)-1))
            or parts[-1] in {"retrieval_triplets.jsonl", "laya_training_inbox.jsonl", "dpo_training_inbox.jsonl"}
            or parts[-1].startswith("retrieval-reviewed-"))


def _private_source_name(archive_name: str) -> bool:
    parts = Path(archive_name).parts
    return (any(part.casefold() in {".ssh", ".aws", "secrets", "credentials"} for part in parts[:-1])
            or bool(_PRIVATE_SOURCE_NAMES.match(parts[-1])))


def _opened_file_path(source: Any) -> Path:
    """Return the filesystem path of the open handle, not the current path entry."""
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        get_path = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        get_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        get_path.restype = wintypes.DWORD
        handle = msvcrt.get_osfhandle(source.fileno())
        size = get_path(handle, None, 0, 0)
        if not size:
            raise OSError(ctypes.get_last_error(), "cannot resolve diagnostics source handle")
        buffer = ctypes.create_unicode_buffer(size + 1)
        length = get_path(handle, buffer, len(buffer), 0)
        if not length or length >= len(buffer):
            raise OSError("cannot resolve diagnostics source handle")
        name = buffer.value
        if name.startswith("\\\\?\\UNC\\"):
            name = "\\\\" + name[8:]
        elif name.startswith("\\\\?\\"):
            name = name[4:]
        return Path(name)
    if os.path.isdir("/proc/self/fd"):
        return Path(os.readlink(f"/proc/self/fd/{source.fileno()}"))
    if sys.platform == "darwin":
        import fcntl

        return Path(os.fsdecode(fcntl.fcntl(source.fileno(), fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]))
    raise OSError("diagnostics source handle resolution unavailable")


def _open_approved_source(path: Path, root: Path) -> Any:
    source = path.open("rb")
    try:
        actual = _opened_file_path(source)
        if not actual.is_absolute() or actual != path or not _inside(root, actual):
            raise ValueError("opened diagnostics source escapes approved root")
        return source
    except BaseException:
        source.close()
        raise


def _source_contains_private_key(path: Path, *, root: Path, max_bytes: int, cancelled: Callable[[], bool] | None) -> bool:
    """Inspect bounded chunks, including headers split across chunk boundaries."""
    total = 0
    tail = b""
    with _open_approved_source(path, root) as source:
        while chunk := source.read(_COPY_CHUNK_SIZE):
            _cancelled(cancelled)
            total += len(chunk)
            _check_limits(total, max_source_bytes=max_bytes, category="source data")
            window = tail + chunk
            if _PRIVATE_KEY_HEADER.search(window):
                return True
            tail = window[-256:]
    return False


def _archive_identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def open_diagnostic_download(export: Any) -> Any:
    """Open the exact completed archive before sending its password."""
    path = export.path.absolute()
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    source = os.fdopen(descriptor, "rb")
    try:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or _opened_file_path(source) != path
                or _archive_identity(info) != export.file_identity or info.st_size != export.size):
            raise OSError("diagnostic archive changed before download")
        return source
    except BaseException:
        source.close()
        raise


class DiagnosticArchive:
    """Temporary encrypted archive. Caller must close after sending it."""

    def __init__(self, temp: tempfile.TemporaryDirectory[str], path: Path, password: str, manifest: dict[str, Any]):
        self._temp = temp
        self.path = path.resolve(strict=True)
        self.password = password
        self.manifest = manifest
        info = self.path.stat()
        self.file_identity = _archive_identity(info)
        self.size = info.st_size
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._temp.cleanup()
        self._closed = True

    def __enter__(self) -> DiagnosticArchive:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()


def _cancelled(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise RuntimeError("diagnostic export cancelled")


def _is_secret_key(key: str) -> bool:
    normalized = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", key)
    normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", normalized)
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized.lower()).strip("_")
    # Match complete normalized components anywhere in a compound key.
    # This also covers URL query parameters such as service_secret_value.
    return any(f"_{part}_" in f"_{normalized}_" for part in _SECRET_KEY_PARTS)


def _redact_config(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): ({"count": len(item) if isinstance(item, (list, tuple)) else 0}
                       if key in {"personal_roots", "personal_code_roots"}
                       else "[REDACTED]" if _is_secret_key(str(key)) else _redact_config(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_config(item) for item in value]
    if isinstance(value, str):
        value = _URL_CREDENTIALS.sub(r"\1[REDACTED]@", value)
        parts: list[str] = []
        copied_through = 0
        for match in _QUERY_PARAMETER_HEAD.finditer(value):
            if match.start() < copied_through or not _is_secret_key(unquote_plus(match.group(1))):
                continue
            parts.append(value[copied_through:match.end()])
            parts.append("[REDACTED]")
            boundary = _QUERY_PARAMETER_BOUNDARY.search(value, match.end())
            copied_through = boundary.start() if boundary else len(value)
        parts.append(value[copied_through:])
        return "".join(parts)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


def _inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def _repository_root(module_path: Path) -> Path | None:
    for parent in module_path.resolve().parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "local_ai_hub").is_dir():
            return parent
    return None


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _has_reparse_component(root: Path, path: Path) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return True
    current = root
    for part in parts:
        current = current / part
        if _is_reparse_point(current):
            return True
    return False


def _source_files(source_root: Path | str | None) -> tuple[Path, list[tuple[Path, str]]]:
    module_path = Path(__file__).resolve()
    root = Path(source_root).expanduser().resolve() if source_root is not None else _repository_root(module_path)
    if root is not None and not root.is_dir():
        return root, []
    if root is not None and (root / "src" / "local_ai_hub").is_dir():
        allowed_roots = [
            root / item for item in (
                ".github", ".local-ai-hub-superpowers", "benchmarks", "browser_bridge", "data",
                "docs", "experiments", "generated", "skills", "src/local_ai_hub", "tests", "tools",
            )
        ]
        candidates: list[tuple[Path, str]] = []
        root_files = [
            path for path in root.iterdir()
            if path.is_file()
            and not _is_reparse_point(path)
            and path.name not in {".local-ai.toml", "config.toml"}
            and not _private_training_path(path)
            and (path.suffix.lower() in _SOURCE_SUFFIXES or path.name == "config.toml.example")
        ]
        root_files.extend(root.glob("requirements*.txt"))
        root_files.extend(root.glob("*.lock"))
        for path in root_files:
            if path.is_file() and not _is_reparse_point(path):
                candidates.append((path, "hub/" + path.relative_to(root).as_posix()))
        for allowed in allowed_roots:
            if _has_reparse_component(root, allowed) or not allowed.is_dir():
                continue
            for directory, dirs, names in os.walk(allowed, followlinks=False):
                base = Path(directory)
                dirs[:] = [name for name in dirs if name not in _SKIP_DIRS and not _is_reparse_point(base / name) and not _private_training_path(base / name)]
                if base == root / "docs" / "agent-evaluation":
                    dirs[:] = [name for name in dirs if name != "fixtures"]
                for name in names:
                    path = base / name
                    if _is_reparse_point(path) or path.suffix.lower() not in _SOURCE_SUFFIXES or _private_training_path(path):
                        continue
                    relative = path.relative_to(root).as_posix()
                    if any(part in _SKIP_DIRS for part in Path(relative).parts):
                        continue
                    candidates.append((path, "hub/" + relative))
        unique = {archive_name: (path, archive_name) for path, archive_name in candidates}
        return root, sorted(unique.values(), key=lambda entry: entry[1])

    package_root = module_path.parent
    candidates = []
    for directory, dirs, names in os.walk(package_root, followlinks=False):
        base = Path(directory)
        dirs[:] = [name for name in dirs if name not in _SKIP_DIRS and not _is_reparse_point(base / name)]
        for name in names:
            path = base / name
            if (_is_reparse_point(path) or not path.is_file()
                    or path.suffix.lower() not in _SOURCE_SUFFIXES or _staged_laya_member(path)):
                continue
            candidates.append((path, "hub/package/" + path.relative_to(package_root).as_posix()))
    return root if root is not None else package_root, sorted(candidates, key=lambda entry: entry[1])


def _state_inventory(state_dir: Path) -> tuple[list[Path], list[Path]]:
    databases: list[Path] = []
    text_files: list[Path] = []
    for directory, dirs, names in os.walk(state_dir, followlinks=False):
        base = Path(directory)
        dirs[:] = [name for name in dirs if name not in _SKIP_DIRS and not _is_reparse_point(base / name) and not _private_training_path(base / name)]
        for name in names:
            path = base / name
            if _is_reparse_point(path) or not path.is_file() or _private_training_path(path):
                continue
            suffix = path.suffix.lower()
            if suffix in _DATABASE_SUFFIXES:
                databases.append(path)
            elif suffix in _STATE_TEXT_SUFFIXES or ".log." in name:
                text_files.append(path)
    return sorted(databases), sorted(text_files)


def _runtime_manifest(config: dict[str, Any] | None) -> dict[str, Any]:
    versions: dict[str, str] = {}
    for distribution in ("local-ai-hub", "pyzipper", "cryptography", "pydantic", "fastapi"):
        try:
            versions[distribution] = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            continue
    return {
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "sqlite_version": sqlite3.sqlite_version,
        "packages": versions,
        "configured_model_routes": _redact_config((config or {}).get("models", {})),
    }


def _check_limits(size: int, *, max_source_bytes: int, category: str) -> None:
    if size < 0 or size > max_source_bytes:
        raise ValueError(f"diagnostic {category} exceeds configured source limit ({max_source_bytes} bytes)")


def _sqlite_source_metadata(path: Path, root: Path) -> os.stat_result:
    if _has_reparse_component(root, path) or path.resolve(strict=True) != path or not _inside(root, path):
        raise ValueError("SQLite diagnostics source escapes approved root")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("SQLite diagnostics source must be a regular file")
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = path.with_name(path.name + suffix)
        try:
            side_info = sidecar.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(side_info.st_mode) or getattr(side_info, "st_file_attributes", 0) & 0x400:
            raise ValueError("SQLite diagnostics sidecar must be a regular file")
    return info


def _snapshot_database(path: Path, destination: Path, *, cancelled: Callable[[], bool] | None,
                       approved_root: Path | None = None) -> None:
    # SQLite owns its file handles and WAL locks. Do not open/close a raw
    # descriptor to the database here. On POSIX that can release SQLite locks
    # held by other connections in this process.
    root = approved_root or path.parent
    started = time.monotonic()

    def progress(status: int, remaining: int, total: int) -> None:
        _cancelled(cancelled)
        if time.monotonic() - started > 300.0:
            raise TimeoutError(f"SQLite snapshot timed out: {path.name}")

    expected = _sqlite_source_metadata(path, root)
    with closing(connect_sqlite(path, timeout_seconds=1.0, read_only=True, foreign_keys=False)) as source:
        databases = source.execute("PRAGMA database_list").fetchall()
        main = next((row[2] for row in databases if row[1] == "main"), None)
        current = _sqlite_source_metadata(path, root)
        if (not main or os.path.normcase(os.path.abspath(main)) != os.path.normcase(os.path.abspath(path))
                or not os.path.samestat(expected, current)):
            raise ValueError("SQLite diagnostics source changed before snapshot")
        with closing(connect_sqlite(destination, timeout_seconds=5.0, isolation_level="DEFERRED",
                                    foreign_keys=False, wal=False)) as snapshot:
            source.backup(snapshot, pages=256, progress=progress, sleep=0.01)
            snapshot.execute("PRAGMA journal_mode=DELETE")
            snapshot.commit()


_LAYA_PRIVATE_TABLES = {
    "laya_candidates", "laya_candidate_events", "laya_dataset_snapshots", "laya_dataset_assignments",
    "retrieval_candidates", "retrieval_candidate_exports",
}


def _contains_laya_capture(value: Any) -> bool:
    if isinstance(value, dict):
        operation = value.get("laya_operation")
        if isinstance(operation, dict) and operation.get("action") in {"capture", "capture_batch"}:
            return True
        return any(_contains_laya_capture(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_laya_capture(item) for item in value)
    if isinstance(value, str):
        value = value.lstrip()
        if value[:1] not in "[{\"":
            return False
        try:
            return _contains_laya_capture(json.loads(value))
        except (TypeError, ValueError):
            # Trace previews may cut through a JSON payload. If both markers
            # survive the truncation, remove the trace rather than risk export.
            return '"laya_operation"' in value and (
                '"capture"' in value or '"capture_batch"' in value
            )
    return False


def _sanitize_laya_snapshot(
    database: Path, *, redact_candidates: bool, redact_traces: bool
) -> dict[str, int]:
    """Remove candidate payloads from a disposable support-archive DB snapshot."""
    connection = connect_sqlite(database, timeout_seconds=2.0, foreign_keys=False, wal=False)
    connection.row_factory = sqlite3.Row
    removed = {"candidate_rows": 0, "retrieval_candidate_rows": 0, "candidate_tables": 0, "trace_records": 0}
    try:
        connection.execute("PRAGMA secure_delete=ON")
        tables = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if redact_candidates:
            private_tables = _LAYA_PRIVATE_TABLES & tables
            private_tables.update(
                table for table in tables
                if table.startswith(("laya_candidate_", "laya_dataset_", "retrieval_candidate_"))
            )
            for table in sorted(private_tables):
                if table == "laya_candidates":
                    removed["candidate_rows"] = int(connection.execute(
                        "SELECT COUNT(*) FROM laya_candidates"
                    ).fetchone()[0])
                elif table == "retrieval_candidates":
                    removed["retrieval_candidate_rows"] = int(connection.execute(
                        "SELECT COUNT(*) FROM retrieval_candidates"
                    ).fetchone()[0])
                connection.execute(f'DROP TABLE "{table}"')
                removed["candidate_tables"] += 1
        if redact_traces and "traces" in tables:
            columns = [row["name"] for row in connection.execute('PRAGMA table_info("traces")')]
            if "trace_id" in columns:
                json_columns = [name for name in columns if name.endswith("_json") or name.endswith("_text")]
                matching: set[str] = set()
                for row in connection.execute('SELECT * FROM "traces"'):
                    if any(_contains_laya_capture(row[name]) for name in json_columns if row[name] is not None):
                        matching.add(str(row["trace_id"]))
                if "trace_events" in tables:
                    event_columns = {
                        row["name"] for row in connection.execute('PRAGMA table_info("trace_events")')
                    }
                    if {"trace_id", "payload_json"} <= event_columns:
                        for row in connection.execute(
                            'SELECT trace_id,payload_json FROM "trace_events"'
                        ):
                            if _contains_laya_capture(row["payload_json"]):
                                matching.add(str(row["trace_id"]))
                if "trace_content_chunks" in tables:
                    chunk_columns = {
                        row["name"] for row in connection.execute(
                            'PRAGMA table_info("trace_content_chunks")'
                        )
                    }
                    if {"trace_id", "chunk_text"} <= chunk_columns:
                        if {"content_field", "event_seq", "chunk_index"} <= chunk_columns:
                            query = (
                                'SELECT trace_id,content_field,event_seq,chunk_index,chunk_text '
                                'FROM "trace_content_chunks" '
                                'ORDER BY trace_id,content_field,event_seq,chunk_index'
                            )
                            current_key: tuple[str, str, int] | None = None
                            current_chunks: list[str] = []
                            for row in connection.execute(query):
                                key = (str(row["trace_id"]), str(row["content_field"]), int(row["event_seq"]))
                                if current_key is not None and key != current_key:
                                    if _contains_laya_capture("".join(current_chunks)):
                                        matching.add(current_key[0])
                                    current_chunks = []
                                current_key = key
                                current_chunks.append(str(row["chunk_text"] or ""))
                            if current_key is not None and _contains_laya_capture("".join(current_chunks)):
                                matching.add(current_key[0])
                        else:
                            for row in connection.execute(
                                'SELECT trace_id,chunk_text FROM "trace_content_chunks"'
                            ):
                                if _contains_laya_capture(row["chunk_text"]):
                                    matching.add(str(row["trace_id"]))
                if matching:
                    trace_ids = sorted(matching)
                    batch_size = min(400, connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER))
                    if batch_size < 1:
                        raise ValueError("SQLite variable limit cannot support trace redaction")
                    for offset in range(0, len(trace_ids), batch_size):
                        batch = trace_ids[offset:offset + batch_size]
                        placeholders = ",".join("?" for _ in batch)
                        for child_table in ("trace_events", "trace_content_meta", "trace_content_chunks"):
                            if child_table not in tables:
                                continue
                            child_columns = [row["name"] for row in connection.execute(f'PRAGMA table_info("{child_table}")')]
                            if "trace_id" in child_columns:
                                connection.execute(
                                    f'DELETE FROM "{child_table}" WHERE trace_id IN ({placeholders})', batch
                                )
                        connection.execute(f'DELETE FROM "traces" WHERE trace_id IN ({placeholders})', batch)
                    removed["trace_records"] = len(matching)
        connection.commit()
        if any(removed.values()):
            connection.execute("VACUUM")
        return removed
    finally:
        connection.close()


def _support_laya_telemetry(value: Any) -> dict[str, Any]:
    """Keep only recognized aggregate fields and bounded scalar values."""
    from .telemetry import _LAYA_DECISION_OPTIONS, _LAYA_DECISION_STATUSES, _LAYA_REASON_CODES

    fields = {
        "generated_at", "window_days", "decisions", "runtime", "available", "scope",
        "records", "counts_by_mode", "counts_by_category", "counts_by_status", "by_mode",
        "invalid_records", "truncated", "uncalibrated_estimates", "counts_by_category_status",
        "counts_by_category_scope", "eligible_by_category", "baseline_comparison",
        "baseline_by_category", "counts_by_reason_code", "abstentions", "errors", "skips",
        "eligible_decisions", "recorded_decisions", "matched", "diverged", "not_comparable",
        "comparable", "agreement_rate", "coverage", "rate", "latency_ms", "samples", "mean",
        "max", "inference_samples", "inference_mean", "queue_wait_samples", "queue_wait_mean",
        "fallbacks", "used", "not_used", "unknown", "reasons", "backend", "reason", "status",
        "provider_close_configured", "idle_unload_seconds", "inflight", "loading", "closing",
        "shutdown", "unload_count", "runtime_verification",
        "advisory", "request", "task", "success", "abstain", "skipped", "error",
        *_LAYA_DECISION_OPTIONS, *_LAYA_DECISION_STATUSES, *_LAYA_REASON_CODES,
    }
    literals = {
        "window", "process", "installation", "advisory", "NOT_VERIFIED", "unavailable",
        "process_identity_not_recorded", "eligible_decision_count_not_recorded",
        "runtime_latency_not_recorded", "runtime_backend_not_recorded",
        "fallback_outcome_not_recorded", "laya_window_truncated", "eligible_count_incomplete",
    }

    def project(item: Any, depth: int) -> Any:
        if depth > 8:
            return None
        if isinstance(item, dict):
            return {key: project(val, depth + 1) for key, val in item.items()
                    if isinstance(key, str) and key in fields}
        if item is None or type(item) in (bool, int):
            return item
        if type(item) is float:
            return item if math.isfinite(item) else None
        if isinstance(item, str) and item in literals:
            return item
        return None

    projected = project(value, 0) if isinstance(value, dict) else {}
    timestamp = value.get("generated_at") if isinstance(value, dict) else None
    if "generated_at" in projected and type(timestamp) not in (int, float):
        projected["generated_at"] = None
    if isinstance(timestamp, str) and len(timestamp) <= 40:
        try:
            parsed = datetime.fromisoformat(timestamp)
            if parsed.tzinfo is not None:
                projected["generated_at"] = parsed.isoformat()
        except ValueError:
            pass
    for field in ("decisions", "runtime"):
        if field in projected and not isinstance(projected[field], dict):
            del projected[field]
    return projected


def _laya_candidate_metadata(database: Path) -> dict[str, Any]:
    """Return aggregate-only candidate status/category/language counts."""
    from .laya_decisions import DecisionCategory

    categories = {item.value for item in DecisionCategory}
    statuses = {"captured", "pending", "reviewed", "verified", "rejected", "ambiguous", "exported"}
    connection = connect_sqlite(database, timeout_seconds=1.0, read_only=True, foreign_keys=False)
    result: dict[str, Any] = {
        "schema_version": 1,
        "candidate_status_counts": {},
        "category_counts": {},
        "language_counts": {},
        "evaluation_status": "INSUFFICIENT DATA",
    }
    try:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='laya_candidates'"
        ).fetchone()
        if not exists:
            result["candidate_data_status"] = "unavailable"
            return result
        result["candidate_data_status"] = "available"
        result["candidate_total_count"] = int(connection.execute(
            "SELECT COUNT(*) FROM laya_candidates"
        ).fetchone()[0])
        columns = {row[1] for row in connection.execute('PRAGMA table_info("laya_candidates")')}
        if "status" in columns:
            for status, count in connection.execute(
                "SELECT status,COUNT(*) FROM laya_candidates GROUP BY status"
            ):
                label = status if status in statuses else "unknown"
                counts = result["candidate_status_counts"]
                counts[label] = counts.get(label, 0) + int(count)
        if "candidate_json" not in columns:
            return result
        for (payload,) in connection.execute("SELECT candidate_json FROM laya_candidates"):
            try:
                candidate = json.loads(payload)
            except (TypeError, ValueError):
                continue
            if not isinstance(candidate, dict):
                continue
            for key, field in (("category_counts", "category"), ("language_counts", "language")):
                value = candidate.get(field)
                if isinstance(value, str):
                    # Corrupt or attacker-controlled labels must never become
                    # arbitrary text in an aggregate-only support report.
                    if field == "category":
                        value = value if value in categories else "unknown"
                    elif not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,2}", value):
                        value = "unknown"
                    counts = result[key]
                    counts[value] = counts.get(value, 0) + 1
        return result
    finally:
        connection.close()


def _write_member(
    archive: Any,
    archive_path: Path,
    name: str,
    source_path: Path | None,
    data: bytes | None,
    *,
    max_archive_bytes: int,
    cancelled: Callable[[], bool] | None,
    source_bytes_written: int = 0,
    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
    reject_private_keys: bool = False,
    approved_root: Path | None = None,
) -> int:
    written = 0
    tail = b""
    with archive.open(name, "w", force_zip64=True) as output:
        if data is not None:
            output.write(data)
            written = len(data)
        elif source_path is not None:
            with (_open_approved_source(source_path, approved_root) if approved_root is not None
                  else source_path.open("rb")) as source:
                while True:
                    _cancelled(cancelled)
                    chunk = source.read(_COPY_CHUNK_SIZE)
                    if not chunk:
                        break
                    if reject_private_keys:
                        window = tail + chunk
                        if _PRIVATE_KEY_HEADER.search(window):
                            raise ValueError("private key appeared during diagnostics source export")
                        tail = window[-256:]
                    written += len(chunk)
                    _check_limits(source_bytes_written + written, max_source_bytes=max_source_bytes, category="source data")
                    output.write(chunk)
                    if archive_path.stat().st_size > max_archive_bytes:
                        raise ValueError(f"diagnostics archive exceeds configured limit ({max_archive_bytes} bytes)")
    if archive_path.stat().st_size > max_archive_bytes:
        raise ValueError(f"diagnostics archive exceeds configured limit ({max_archive_bytes} bytes)")
    return written


def create_diagnostics_archive(
    state_dir: Path | str,
    *,
    config: dict[str, Any] | None = None,
    source_root: Path | str | None = None,
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
    max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
    telemetry_flush_complete: bool = True,
    laya_candidate_payload: bytes | None = None,
    laya_telemetry: dict[str, Any] | None = None,
    temp_dir: Path | str | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> DiagnosticArchive:
    """Build an installation-wide, encrypted, streamed support ZIP in temporary storage."""
    import pyzipper

    root = Path(state_dir).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("diagnostic state directory is unavailable")
    if isinstance(max_archive_bytes, bool) or not isinstance(max_archive_bytes, int) or max_archive_bytes < 1024:
        raise ValueError("diagnostics archive limit must be at least 1024 bytes")
    if isinstance(max_source_bytes, bool) or not isinstance(max_source_bytes, int) or max_source_bytes < 1:
        raise ValueError("diagnostics source limit must be positive")

    databases, state_files = _state_inventory(root)
    source_base, source_files = _source_files(source_root)
    for approved_root, paths in ((root, (*databases, *state_files)), (source_base, (path for path, _ in source_files))):
        for path in paths:
            if not _inside(approved_root, path.resolve(strict=True)):
                raise ValueError(f"diagnostic input escapes approved root: {path.name}")

    database_source_bytes = sum(
        path.stat().st_size
        + (path.with_name(path.name + "-wal").stat().st_size if path.with_name(path.name + "-wal").is_file() else 0)
        for path in databases
    )
    state_source_bytes = sum(path.stat().st_size for path in state_files)
    hub_source_bytes = sum(path.stat().st_size for path, _ in source_files)
    estimated_source_bytes = database_source_bytes + state_source_bytes + hub_source_bytes
    _check_limits(estimated_source_bytes, max_source_bytes=max_source_bytes, category="source data")

    temp = tempfile.TemporaryDirectory(prefix="local-ai-hub-export-", dir=str(temp_dir) if temp_dir else None)
    temp_root = Path(temp.name)
    archive_path = temp_root / "local-ai-hub-support.zip"
    try:
        free = shutil.disk_usage(temp_root).free
        snapshot_reserve = database_source_bytes
        archive_reserve = min(max_archive_bytes, estimated_source_bytes + 64 * 1024 * 1024)
        if free < snapshot_reserve + archive_reserve + 16 * 1024 * 1024:
            raise OSError("insufficient temporary disk space for complete diagnostics archive")

        password = __import__("secrets").token_urlsafe(32)
        entries: list[dict[str, Any]] = []
        candidate_status_counts: dict[str, int] = {}
        candidate_total_count = 0
        retrieval_candidate_rows_excluded = 0
        laya_telemetry = _support_laya_telemetry(laya_telemetry)
        laya_aggregate: dict[str, Any] = {
            "schema_version": 1,
            "exported_at": time.time(),
            "period": {
                "scope": "window",
                "generated_at": (laya_telemetry or {}).get("generated_at"),
                "window_days": (laya_telemetry or {}).get("window_days"),
            },
            "candidate_data_status": "unavailable",
            "candidate_status_counts": candidate_status_counts,
            "category_counts": {},
            "language_counts": {},
            "runtime": (laya_telemetry or {}).get("runtime", {"status": "unavailable"}),
            "decision_telemetry": laya_telemetry or {"status": "unavailable"},
            "evaluation_status": "INSUFFICIENT DATA",
            "missing_data": {
                "candidate_database": 1,
                "decision_telemetry": 1 if not (laya_telemetry or {}).get("decisions", {}).get("available", False) else 0,
                "evaluation_report": 1,
                "backend_provenance": 1,
            },
        }
        export_candidate_count = 0 if laya_candidate_payload is None else len([line for line in laya_candidate_payload.splitlines() if line])
        source_total = 0
        with pyzipper.AESZipFile(
            archive_path,
            mode="w",
            compression=pyzipper.ZIP_BZIP2,
            compresslevel=9,
            allowZip64=True,
        ) as archive:
            archive.setpassword(password.encode("ascii"))
            archive.setencryption(pyzipper.WZ_AES, nbits=256)

            seen_core = set()
            for index, path in enumerate(databases):
                _cancelled(cancelled)
                relative = path.relative_to(root).as_posix()
                snapshot = temp_root / f"snapshot-{index}.sqlite3"
                _snapshot_database(path, snapshot, cancelled=cancelled, approved_root=root)
                if path.name == "agent_state.sqlite":
                    aggregate = _laya_candidate_metadata(snapshot)
                    laya_aggregate["candidate_data_status"] = aggregate["candidate_data_status"]
                    laya_aggregate["missing_data"]["candidate_database"] = int(
                        aggregate["candidate_data_status"] == "unavailable"
                    )
                    for key in ("category_counts", "language_counts"):
                        target = laya_aggregate[key]
                        for label, count in aggregate[key].items():
                            target[label] = target.get(label, 0) + count
                    for status, count in aggregate["candidate_status_counts"].items():
                        candidate_status_counts[status] = candidate_status_counts.get(status, 0) + count
                sanitization = _sanitize_laya_snapshot(
                    snapshot,
                    redact_candidates=True,
                    redact_traces=path.name == "debug_traces.sqlite3",
                )
                candidate_total_count += sanitization["candidate_rows"]
                retrieval_candidate_rows_excluded += sanitization["retrieval_candidate_rows"]
                if any(sanitization.values()):
                    entries.append({
                        "name": "state/" + relative,
                        "category": "laya_private_data_redaction",
                        "status": "redacted",
                        "counts": sanitization,
                    })
                archive_name = "state/" + relative
                member_bytes = _write_member(
                    archive, archive_path, archive_name, snapshot, None,
                    max_archive_bytes=max_archive_bytes, cancelled=cancelled,
                    source_bytes_written=source_total, max_source_bytes=max_source_bytes,
                )
                source_total += member_bytes
                entries.append({"name": archive_name, "category": "state_database", "status": "included", "bytes": member_bytes})
                snapshot.unlink(missing_ok=True)
                if path.name in _CORE_DATABASES:
                    seen_core.add(path.name)
            for filename in sorted(_CORE_DATABASES - seen_core):
                entries.append({"name": "state/" + filename, "category": "state_database", "status": "unavailable"})

            laya_aggregate["candidate_text_export"] = {
                "status": "included" if laya_candidate_payload is not None else "omitted",
                "included_rows": export_candidate_count,
                "skipped_rows": max(0, candidate_total_count - export_candidate_count),
                "skipped_by_status": {
                    "pending": candidate_status_counts.get("pending", 0),
                    "rejected": candidate_status_counts.get("rejected", 0),
                    "ambiguous": candidate_status_counts.get("ambiguous", 0),
                },
                "reason": "explicit_opt_in_required" if laya_candidate_payload is None else None,
            }
            # Only the bounded snapshot-derived aggregate may enter this report.
            laya_report = dict(laya_aggregate)
            laya_report["candidate_text_export"] = laya_aggregate["candidate_text_export"]
            laya_report_bytes = json.dumps(laya_report, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
            source_total += len(laya_report_bytes)
            _check_limits(source_total, max_source_bytes=max_source_bytes, category="source data")
            laya_report_name = "laya/report.json"
            _write_member(archive, archive_path, laya_report_name, None, laya_report_bytes,
                          max_archive_bytes=max_archive_bytes, cancelled=cancelled)
            entries.append({"name": laya_report_name, "category": "laya_metadata_report", "status": "included", "bytes": len(laya_report_bytes)})
            if laya_candidate_payload is not None:
                candidate_bytes = laya_candidate_payload
                if not candidate_bytes or len(candidate_bytes) > 16 * 1024 * 1024:
                    raise ValueError("explicit Laya training export is empty or exceeds byte limit")
                source_total += len(candidate_bytes)
                _check_limits(source_total, max_source_bytes=max_source_bytes, category="source data")
                candidate_name = _LAYA_CANDIDATE_MEMBER
                _write_member(archive, archive_path, candidate_name, None, candidate_bytes,
                              max_archive_bytes=max_archive_bytes, cancelled=cancelled)
                entries.append({"name": candidate_name, "category": "explicit_laya_training_candidates", "status": "included", "bytes": len(candidate_bytes)})

            for path in state_files:
                _cancelled(cancelled)
                resolved = path.resolve(strict=True)
                if not _inside(root, resolved):
                    continue
                archive_name = "state/" + resolved.relative_to(root).as_posix()
                member_bytes = _write_member(
                    archive, archive_path, archive_name, resolved, None,
                    max_archive_bytes=max_archive_bytes, cancelled=cancelled,
                    source_bytes_written=source_total, max_source_bytes=max_source_bytes,
                    approved_root=root,
                )
                source_total += member_bytes
                entries.append({"name": archive_name, "category": "state_log_or_manifest", "status": "included", "bytes": member_bytes})

            config_bytes = json.dumps(_redact_config(config or {}), ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
            source_total += len(config_bytes)
            _check_limits(source_total, max_source_bytes=max_source_bytes, category="source data")
            config_name = "config/effective_config.redacted.json"
            _write_member(archive, archive_path, config_name, None, config_bytes,
                          max_archive_bytes=max_archive_bytes, cancelled=cancelled)
            entries.append({"name": config_name, "category": "redacted_effective_config", "status": "included", "bytes": len(config_bytes)})

            private_source_excluded = 0
            for path, archive_name in source_files:
                _cancelled(cancelled)
                resolved = path.resolve(strict=True)
                if not _inside(source_base, resolved):
                    continue
                if _private_source_name(archive_name):
                    private_source_excluded += 1
                    continue
                remaining = max_source_bytes - source_total
                _check_limits(resolved.stat().st_size, max_source_bytes=remaining, category="source data")
                if _source_contains_private_key(resolved, root=source_base, max_bytes=remaining, cancelled=cancelled):
                    private_source_excluded += 1
                    continue
                member_bytes = _write_member(
                    archive, archive_path, archive_name, resolved, None,
                    max_archive_bytes=max_archive_bytes, cancelled=cancelled,
                    source_bytes_written=source_total, max_source_bytes=max_source_bytes,
                    reject_private_keys=True, approved_root=source_base,
                )
                source_total += member_bytes
                entries.append({"name": archive_name, "category": "hub_source", "status": "included", "bytes": member_bytes})

            manifest = {
                "format": "local-ai-hub-support",
                "version": 2,
                "exported_at": time.time(),
                "scope": "installation_all_projects",
                "compression": "BZIP2 level 9",
                "encryption": "WinZip AES-256",
                "zip64": True,
                "telemetry_flush_complete": bool(telemetry_flush_complete),
                "runtime": _runtime_manifest(config),
                "redacted_config": True,
                "included_files": len(entries),
                "source_files": sum(item["category"] == "hub_source" for item in entries),
                "private_source_files_excluded": private_source_excluded,
                "source_bytes": source_total,
                "files": entries,
                "excluded_categories": ["environment secrets", "model weights", "other project source"],
                "debug_trace_note": "Request and response content is present only when detailed trace capture was enabled and retained; traces may contain private content.",
                "retrieval_training": {"candidate_rows_excluded": retrieval_candidate_rows_excluded,
                                       "content_exported": False},
                "laya": {
                    "candidate_text": {
                        **laya_aggregate["candidate_text_export"],
                        **((laya_report.get("candidate_text_export") or {}) if isinstance(laya_report, dict) else {}),
                    },
                    "candidate_status_counts": candidate_status_counts,
                    "missing_data": laya_aggregate["missing_data"],
                },
            }
            readme = (
                "Sensitive Local AI Hub support archive.\n"
                "Contains operational state and may include private request, response, path, task, or memory data.\n"
                "Configuration secrets are redacted. Model weights and other project source are excluded.\n"
                "Use a ZIP64 and WinZip AES compatible extractor such as 7-Zip.\n"
            ).encode("utf-8")
            manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            for name, data in (("README.txt", readme), ("manifest.json", manifest_bytes)):
                _write_member(archive, archive_path, name, None, data,
                              max_archive_bytes=max_archive_bytes, cancelled=cancelled)
        _cancelled(cancelled)
        if archive_path.stat().st_size > max_archive_bytes:
            raise ValueError(f"diagnostics archive exceeds configured limit ({max_archive_bytes} bytes)")
        return DiagnosticArchive(temp, archive_path, password, manifest)
    except BaseException:
        temp.cleanup()
        raise
