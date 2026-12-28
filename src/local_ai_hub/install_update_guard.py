"""Shared installation transaction lock and pending-recovery guard.

Setup and future narrowly authorized installed-runtime operations use this
same lock. Acquiring it is not proof of installation ownership or permission
to mutate configuration or assets.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path

from .file_locks import exclusive_file_update
from .install_identity import _is_reparse_point as _is_link


def _has_link_component(path: Path) -> bool:
    """Check the lexical path and every existing ancestor without resolving it."""
    absolute = Path(os.path.abspath(os.fspath(path)))
    return any(_is_link(component) for component in (absolute, *absolute.parents))


def update_recovery_path(install_dir: Path) -> Path:
    return install_dir.with_name(f".{install_dir.name}.auto-update-recovery")


def _check_pending_payload_transactions(install_dir: Path) -> None:
    prefix = f".{install_dir.name}.update-stage-"
    for stage in install_dir.parent.iterdir():
        if not stage.name.startswith(prefix):
            continue
        if _is_link(stage):
            raise RuntimeError(f"previous install transaction requires recovery: {stage}")
        if not stage.is_dir():
            continue
        journal = stage / "transaction.json"
        backup = stage / "backup"
        try:
            if _is_link(journal):
                raise ValueError("linked transaction journal")
            try:
                record = json.loads(journal.read_text(encoding="utf-8"))
            except FileNotFoundError:
                # Without a journal, an existing empty backup is required.
                allow_missing_backup = False
            else:
                if not isinstance(record, dict) or record.get("install") != str(install_dir.absolute()):
                    raise ValueError("invalid transaction journal")
                status = record.get("status")
                if status == "committed":
                    continue
                if status not in ("staging", "rolled_back"):
                    raise ValueError("incomplete transaction")
                allow_missing_backup = True

            if not _is_link(backup):
                try:
                    if not any(backup.iterdir()):
                        continue
                except FileNotFoundError:
                    if allow_missing_backup:
                        continue
        except (OSError, UnicodeError, ValueError):
            pass
        raise RuntimeError(f"previous install transaction requires recovery: {stage}")


@contextmanager
def installation_update_lock(install_dir: Path, *, timeout: float = 2):
    if install_dir == install_dir.parent or _has_link_component(install_dir):
        raise ValueError(f"invalid or linked install root: {install_dir}")
    install_dir.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_update(install_dir.with_name(f".{install_dir.name}.hub-install"), timeout=timeout):
        recovery = update_recovery_path(install_dir)
        if recovery.exists() or _is_link(recovery):
            raise RuntimeError(f"previous update requires recovery before another install: {recovery}")
        _check_pending_payload_transactions(install_dir)
        yield

