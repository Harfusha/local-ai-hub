"""Atomic persistence for the Hub's process-wide operational mode."""

from __future__ import annotations

import json
import errno
import math
import os
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Literal


OperationalMode = Literal["active", "gaming", "maintenance", "preprocessing"]
_ALLOWED_MODES = frozenset({"active", "gaming", "maintenance", "preprocessing"})
_STATE_FILENAME = "operational_mode.json"
_LOCK_FILENAME = "operational_mode.lock"
_LOCK = threading.RLock()
_WRITER_LOCK_TIMEOUT_SECONDS = 5.0
_REPLACE_RETRY_SECONDS = 1.0
_IN_PROCESS_RELEASE_DEADLINE_SECONDS = 3.0


def _empty_torch_cuda_cache(timeout_seconds: float, **_kwargs: object) -> dict[str, object]:
    """Best-effort cleanup for an already-loaded torch CUDA runtime only."""
    try:
        valid_timeout = (
            isinstance(timeout_seconds, (int, float)) and not isinstance(timeout_seconds, bool)
            and math.isfinite(timeout_seconds)
        )
    except OverflowError:
        valid_timeout = False
    if not valid_timeout:
        return {"success": False, "state": "invalid_timeout", "verified": False}
    if timeout_seconds <= 0:
        return {"success": False, "state": "timed_out", "verified": False}
    torch = sys.modules.get("torch")
    cuda = getattr(torch, "cuda", None) if torch is not None else None
    is_available = getattr(cuda, "is_available", None)
    empty_cache = getattr(cuda, "empty_cache", None)
    if not callable(is_available) or not callable(empty_cache) or not is_available():
        return {"success": True, "state": "not_applicable", "verified": False}
    try:
        empty_cache()
    except Exception as exc:
        return {"success": False, "state": "failed", "verified": False, "error": type(exc).__name__}
    return {"success": True, "state": "requested", "verified": False}


@contextmanager
def _state_writer_lock(state_dir: str | Path) -> Iterator[None]:
    """Serialize state updates across Hub, MCP, and CLI processes."""
    lock_path = Path(state_dir) / _LOCK_FILENAME
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + _WRITER_LOCK_TIMEOUT_SECONDS
        if sys.platform == "win32":
            import msvcrt

            while True:
                try:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if getattr(exc, "winerror", None) not in {33, 36} and exc.errno not in {errno.EACCES, errno.EDEADLK, errno.EAGAIN}:
                        raise
                    if time.monotonic() >= deadline:
                        raise TimeoutError("timed out waiting for operational mode writer lock") from exc
                    time.sleep(0.02)
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as exc:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("timed out waiting for operational mode writer lock") from exc
                    time.sleep(0.02)
        try:
            yield
        finally:
            if sys.platform == "win32":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _replace_state_file(source: str, destination: Path) -> None:
    deadline = time.monotonic() + _REPLACE_RETRY_SECONDS
    while True:
        try:
            os.replace(source, destination)
            return
        except OSError as exc:
            windows_lock_conflict = getattr(exc, "winerror", None) in {32, 33}
            if not isinstance(exc, PermissionError) and not windows_lock_conflict:
                raise
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def is_valid_operational_mode(value: object) -> bool:
    if type(value) is not str:
        return False
    return value in _ALLOWED_MODES


@dataclass(frozen=True)
class OperationalModeSnapshot:
    mode: OperationalMode
    revision: int
    updated_at: str | None
    degraded: bool = False
    error: str = ""

    def is_active(self) -> bool:
        return self.mode == "active"

    def is_gaming(self) -> bool:
        return self.mode == "gaming"

    def is_maintenance(self) -> bool:
        return self.mode == "maintenance"

    def is_healthy(self) -> bool:
        return not self.degraded and not self.error

    def to_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "revision": self.revision,
            "updated_at": self.updated_at,
            "degraded": self.degraded,
            "error": self.error,
        }


def _state_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / _STATE_FILENAME


def _degraded_snapshot(error: str) -> OperationalModeSnapshot:
    return OperationalModeSnapshot(
        mode="maintenance", revision=0, updated_at=None, degraded=True, error=error
    )


def load_operational_mode(state_dir: str | Path) -> OperationalModeSnapshot:
    """Read the current snapshot; missing state defaults to active, bad state fails closed."""
    if not isinstance(state_dir, (str, Path)) or not str(state_dir).strip() or "\x00" in str(state_dir):
        return _degraded_snapshot("state_dir must be a nonempty path")
    path = _state_path(state_dir)
    with _LOCK:
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return OperationalModeSnapshot("active", 0, None)
        except OSError:
            return _degraded_snapshot("operational mode state is unreadable")
        except UnicodeError:
            return _degraded_snapshot("operational mode state is invalid")

        try:
            value = json.loads(raw)
        except (json.JSONDecodeError, UnicodeError):
            return _degraded_snapshot("operational mode state is invalid")
        if not isinstance(value, dict):
            return _degraded_snapshot("operational mode state is invalid")

        mode = value.get("mode")
        revision = value.get("revision")
        updated_at = value.get("updated_at")
        if (
            type(mode) is not str
            or mode not in _ALLOWED_MODES
            or isinstance(revision, bool)
            or not isinstance(revision, int)
            or revision < 1
            or not isinstance(updated_at, str)
            or not updated_at
        ):
            return _degraded_snapshot("operational mode state is invalid")
        return OperationalModeSnapshot(mode, revision, updated_at)  # type: ignore[arg-type]


def set_operational_mode(state_dir: str | Path, mode: str) -> OperationalModeSnapshot:
    """Persist a new mode by replacing a fully flushed file in the same directory."""
    if not isinstance(state_dir, (str, Path)) or not str(state_dir).strip() or "\x00" in str(state_dir):
        raise ValueError("state_dir must be a nonempty path")
    if type(mode) is not str or mode not in _ALLOWED_MODES:
        raise ValueError("mode must be active, gaming, maintenance, or preprocessing")

    path = _state_path(state_dir)
    with _LOCK, _state_writer_lock(state_dir):
        prior = load_operational_mode(state_dir)
        snapshot = OperationalModeSnapshot(
            mode=mode,  # type: ignore[arg-type]
            revision=prior.revision + 1,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        payload = json.dumps(snapshot.to_dict(), separators=(",", ":"), sort_keys=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(prefix=".operational_mode-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            _replace_state_file(temporary_name, path)
        except BaseException:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise
        return snapshot


def preprocessing_mode_ready(state_dir: str | Path, snapshot: OperationalModeSnapshot) -> bool:
    """Require a readiness receipt for the exact persisted preprocessing revision."""
    if not isinstance(snapshot, OperationalModeSnapshot) or snapshot.degraded or snapshot.mode != "preprocessing":
        return False
    try:
        value = json.loads((Path(state_dir) / "preprocessing-mode.ready.json").read_text(encoding="utf-8"))
        return (isinstance(value, dict) and set(value) == {"revision", "updated_at"}
                and type(value["revision"]) is int and value["revision"] == snapshot.revision
                and value["updated_at"] == snapshot.updated_at
                and load_operational_mode(state_dir) == snapshot)
    except (OSError, ValueError, TypeError, UnicodeError):
        return False


def publish_preprocessing_ready(state_dir: str | Path, snapshot: OperationalModeSnapshot) -> None:
    """Publish readiness only while the same mode revision still owns the state."""
    if not isinstance(snapshot, OperationalModeSnapshot) or snapshot.degraded or snapshot.mode != "preprocessing":
        raise ValueError("valid preprocessing mode snapshot required")
    path = Path(state_dir) / "preprocessing-mode.ready.json"
    with _LOCK, _state_writer_lock(state_dir):
        if load_operational_mode(state_dir) != snapshot:
            raise ValueError("preprocessing mode revision changed")
        payload = json.dumps({"revision": snapshot.revision, "updated_at": snapshot.updated_at}, separators=(",", ":"))
        fd, temporary_name = tempfile.mkstemp(prefix=".preprocessing-mode-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            _replace_state_file(temporary_name, path)
        except BaseException:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise


def preprocessing_generation_gate_error(
    state_dir: str | Path, snapshot: OperationalModeSnapshot | None,
) -> dict[str, object] | None:
    """Admit internal preprocessing only after the current revision drained foreground work."""
    if snapshot is not None and preprocessing_mode_ready(state_dir, snapshot):
        return None
    return operational_mode_gate_error(snapshot, "preprocess")


def scoped_plan_board_read(arguments: object) -> bool:
    """Recognize a bounded page or exact task lookup in one existing plan."""
    import re
    from .registered_project_snapshot import MAX_REGISTRY_OFFSET

    if not isinstance(arguments, dict):
        return False
    plan, query = arguments.get("plan_id"), arguments.get("query", "")
    limit, offset = arguments.get("limit", 50), arguments.get("offset", 0)
    return (isinstance(plan, str) and re.fullmatch(r"plan_[A-Za-z0-9][A-Za-z0-9_-]{0,79}", plan) is not None
            and isinstance(query, str) and (query == "" or re.fullmatch(r"task_[A-Za-z0-9][A-Za-z0-9_-]{0,79}", query) is not None)
            and arguments.get("worktree_id", "") == ""
            and type(limit) is int and 1 <= limit <= 100 and type(offset) is int
            and 0 <= offset and offset + limit <= MAX_REGISTRY_OFFSET + 1)


def scoped_plan_execution_read(arguments: object) -> bool:
    """Recognize a bounded, read-only execution preview of one plan."""
    import re

    if not isinstance(arguments, dict):
        return False
    plan = arguments.get("plan_id")
    offset, limit = arguments.get("task_offset", 0), arguments.get("task_limit", 64)
    return (isinstance(plan, str) and re.fullmatch(r"plan_[A-Za-z0-9][A-Za-z0-9_-]{0,79}", plan) is not None
            and arguments.get("include") == ["execution"] and type(offset) is int and offset >= 0
            and type(limit) is int and 1 <= limit <= 128 and offset + limit <= 4096)


def operational_mode_gate_error(
    snapshot: OperationalModeSnapshot | None,
    action: str = "",
    *,
    requires_heavy_work: bool = True,
) -> dict[str, object] | None:
    """Return a bounded, retryable pause response when work is temporarily gated."""
    if not isinstance(requires_heavy_work, bool):
        raise ValueError("requires_heavy_work must be a boolean")
    if snapshot is not None and snapshot.mode == "active" and not snapshot.degraded:
        return None
    mode = snapshot.mode if snapshot is not None else "maintenance"
    degraded = snapshot is None or snapshot.degraded
    clean_action = action if type(action) is str else ""
    # Bounded metadata-only inventories remain available without admitting work.
    if not requires_heavy_work and clean_action in {"plan_catalog", "operations_inventory"}:
        return None
    # Existing async jobs must remain inspectable and cancellable in every
    # mode, including when mode state is unavailable. These actions admit no work.
    if not requires_heavy_work and clean_action in {
        "async_job_status", "async_job_wait", "async_job_result", "async_job_cancel",
    }:
        return None
    safe_job_actions = {"status", "wait", "result", "cancel", "evaluation_report"}
    if not degraded and mode in {"gaming", "preprocessing"} and clean_action in safe_job_actions:
        return None
    if not degraded and mode in {"gaming", "preprocessing"} and not requires_heavy_work:
        return None
    return {
        "success": False,
        "mode": mode,
        "operational_mode": mode,
        "error_code": "operational_mode_blocked",
        "action": clean_action,
        "error": f"hub paused: {mode} mode active",
        "terminal": False,
        "retryable": True,
        "retry_after_seconds": 5,
    }
