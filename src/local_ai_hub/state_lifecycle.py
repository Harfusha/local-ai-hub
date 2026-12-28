"""State version checks for Local AI Hub.

Runtime startup never deletes, migrates, or downgrades existing state. Verified
state migrations run through the supported setup/update workflow.
"""
from __future__ import annotations

import json
import os
import time
import errno
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

CURRENT_STATE_VERSION = 24
STATE_VERSION_FILE = "state_version.json"
AGENT_STATE_FILENAME_RECEIPT = "_hub_agent_state_filename_migration"
AGENT_STATE_FILENAME_MIGRATION_ID = "agent_state.sqlite3_to_agent_state.sqlite:v1"
AGENT_STATE_FILENAME_RECEIPT_SQL = (
    f'CREATE TABLE "{AGENT_STATE_FILENAME_RECEIPT}" '
    "(migration_id TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL)"
)
BOOTSTRAP_STATE_ENTRIES = {
    STATE_VERSION_FILE,
    "supervisor.log",
    "supervisor.pid",
    "supervisor.owner.json",
    "supervisor.status.json",
    "supervisor.lock",
    "supervisor.lock.guard",
    "service.disabled",
    "service.managed",
    "logs",
    "hub.pid",
    "hub.owner.json",
    "hub.start.lock",
    "hub.start.lock.guard",
    "state_version.lock",
    ".gitignore",
}


def _acquire_state_lock(try_lock: Any, *, timeout: float = 30.0) -> None:
    """Bound contention on both platforms without hiding filesystem errors."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            try_lock()
            return
        except OSError as exc:
            if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out acquiring state activation lock") from exc
            time.sleep(min(0.05, remaining))


@contextmanager
def state_activation_lock(root: Path) -> Iterator[None]:
    """Serialize startup and offline activation using a stable sibling lock."""
    root = root.resolve()
    root.parent.mkdir(parents=True, exist_ok=True)
    path = root.with_name(f".{root.name}.activation.lock")
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            def lock_windows() -> None:
                handle.seek(0)
                getattr(msvcrt, "locking")(handle.fileno(), getattr(msvcrt, "LK_NBLCK"), 1)
            _acquire_state_lock(lock_windows)
        else:
            import fcntl

            _acquire_state_lock(lambda: getattr(fcntl, "flock")(handle.fileno(), getattr(fcntl, "LOCK_EX") | getattr(fcntl, "LOCK_NB")))
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                getattr(msvcrt, "locking")(handle.fileno(), getattr(msvcrt, "LK_UNLCK"), 1)
            else:
                getattr(fcntl, "flock")(handle.fileno(), getattr(fcntl, "LOCK_UN"))

def read_state_version(state_dir: Path | str) -> int | None:
    """Read the current state version from state_dir, or None if absent/invalid."""
    path = Path(state_dir) / STATE_VERSION_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            val = data.get("version")
            if type(val) is int and val > 0:
                return val
    except (OSError, ValueError, TypeError):
        pass
    return None


def write_state_version(
    state_dir: Path | str,
    version: int = CURRENT_STATE_VERSION,
    *,
    migrated_from: int | None = None,
) -> Path:
    """Write state_version.json record to state_dir."""
    root = Path(state_dir)
    root.mkdir(parents=True, exist_ok=True)
    target = root / STATE_VERSION_FILE
    payload = {
        "version": version,
        "updated_at": time.time(),
        "migrated_from": migrated_from,
        "clean_slate_wiped": False,
    }
    tmp = target.with_name(f"{STATE_VERSION_FILE}.tmp.{os.getpid()}")
    try:
        tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    return target


def ensure_state_version(
    state_dir: Path | str,
    target_version: int = CURRENT_STATE_VERSION,
) -> dict[str, Any]:
    """Verify or initialize the marker without deleting or migrating state.

    Existing data under another or unknown version stops startup unchanged.
    Supported setup/update migrations run outside runtime startup.
    """
    root = Path(state_dir)
    if type(target_version) is not int or target_version < 1:
        raise ValueError("target_version must be a positive integer")
    with state_activation_lock(root):
        root.mkdir(parents=True, exist_ok=True)
        current_ver = read_state_version(root)
        if current_ver is None and any(root.parent.glob(f".{root.name}.pre-migration-*")):
            raise RuntimeError(
                "Interrupted state activation detected; refusing empty startup. "
                "Complete offline state recovery before startup."
            )
        if current_ver == target_version:
            return {"status": "current", "version": target_version, "wiped": False}

        if current_ver is not None and current_ver > target_version:
            raise RuntimeError(
                f"State version {current_ver} is newer than supported version {target_version}; "
                "refusing startup to preserve state; downgrade is not supported. "
                "Use a Hub version that supports this state version."
            )

        unexpected = sorted(item.name for item in root.iterdir() if item.name not in BOOTSTRAP_STATE_ENTRIES)
        if unexpected:
            raise RuntimeError(
                f"State version mismatch (found={current_ver}, target={target_version}, "
                f"unexpected_count={len(unexpected)}, unexpected_sample={unexpected[:8]}); "
                "refusing startup without changing state. Runtime startup does not migrate state; "
                "use the supported setup/update workflow if it provides a verified migration, "
                "otherwise see docs/INSTALLER_RECOVERY.md."
            )

        # Publish the marker only after its required durable schema exists.
        # Keep this under the same lock so a second starter cannot observe a
        # current marker while the first process is still provisioning it.
        if target_version >= 12:
            from .change_snapshot_sessions import (
                DATABASE_NAME, _create_schema_v2, create_schema, migrate_v2_sessions_for_update,
            )

            database = root / DATABASE_NAME
            if target_version >= 15:
                create_schema(database)
            else:
                _create_schema_v2(database)
                if target_version >= 13:
                    migrate_v2_sessions_for_update(database)

        write_state_version(root, version=target_version, migrated_from=current_ver)

        return {
            "status": "initialized",
            "version": target_version,
            "previous_version": current_ver,
            "wiped": False,
        }
