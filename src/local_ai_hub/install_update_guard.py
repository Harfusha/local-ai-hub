"""Shared installation transaction lock and pending-recovery guard.

Setup and future narrowly authorized installed-runtime operations use this
same lock. Acquiring it is not proof of installation ownership or permission
to mutate configuration or assets.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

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


def _recovery_inventory(root: Path) -> tuple[list[dict[str, object]], str]:
    if _is_link(root) or not root.is_dir():
        raise RuntimeError("update recovery archive is linked or unavailable")
    entries: list[dict[str, object]] = []
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix().casefold()):
        if _is_link(path):
            raise RuntimeError(f"update recovery contains a linked path: {path.name}")
        relative = path.relative_to(root).as_posix()
        if path.is_dir():
            entries.append({"path": relative, "kind": "directory"})
        elif path.is_file():
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            entries.append({
                "path": relative,
                "kind": "file",
                "size": path.stat().st_size,
                "sha256": digest,
            })
        else:
            raise RuntimeError(f"update recovery contains an unsupported filesystem entry: {path.name}")
    encoded = json.dumps(entries, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return entries, hashlib.sha256(encoded).hexdigest()


def archive_incomplete_update_recovery(
    install_dir: Path, *, preflight: Callable[[], None],
) -> tuple[Path, str] | None:
    """Archive one incomplete venv recovery atomically after caller proves install and state."""
    recovery = update_recovery_path(install_dir)
    if not recovery.exists() and not _is_link(recovery):
        return None
    if _is_link(recovery) or not recovery.is_dir():
        raise RuntimeError(f"update recovery is not a regular directory: {recovery}")
    children = tuple(recovery.iterdir())
    if len(children) != 1 or children[0].name.casefold() != ".venv":
        raise RuntimeError("update recovery has unknown contents; automatic archival refused")
    venv = children[0]
    if _is_link(venv) or not venv.is_dir():
        raise RuntimeError("update recovery venv is linked or unavailable")
    site_packages = venv / "Lib" / "site-packages"
    package_metadata = (
        tuple(site_packages.glob("local_ai_hub-*.dist-info"))
        if site_packages.is_dir() and not _is_link(site_packages) else ()
    )
    recoverable_markers = (
        (venv / "pyvenv.cfg").is_file()
        and (venv / "Scripts" / "python.exe").is_file()
        and site_packages.is_dir()
        and bool(package_metadata)
    )
    if recoverable_markers:
        raise RuntimeError("update recovery contains a complete Hub venv; normal recovery is required")
    if not callable(preflight):
        raise ValueError("incomplete recovery archival requires a verified install and state preflight")
    preflight()
    _, digest = _recovery_inventory(recovery)
    archive = recovery.with_name(f"{recovery.name}.incomplete-{digest[:16]}")
    if archive.exists() or _is_link(archive):
        raise RuntimeError(f"verified update recovery archive already exists: {archive}")
    recovery.rename(archive)
    try:
        _, archived_digest = _recovery_inventory(archive)
        if archived_digest != digest:
            raise RuntimeError("update recovery archive content changed during atomic move")
    except BaseException as exc:
        if not recovery.exists() and archive.exists():
            try:
                archive.rename(recovery)
            except OSError as restore_error:
                raise RuntimeError(
                    f"archive verification failed; recovery preserved at {archive}; "
                    f"original path restore failed: {restore_error}"
                ) from exc
        raise
    return archive, digest


@contextmanager
def installation_update_lock(
    install_dir: Path, *, timeout: float = 2,
    archive_incomplete_recovery: bool = False,
    recovery_archive_preflight: Callable[[], None] | None = None,
):
    if install_dir == install_dir.parent or _has_link_component(install_dir):
        raise ValueError(f"invalid or linked install root: {install_dir}")
    install_dir.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_update(install_dir.with_name(f".{install_dir.name}.hub-install"), timeout=timeout):
        _check_pending_payload_transactions(install_dir)
        recovery = update_recovery_path(install_dir)
        archived = None
        if recovery.exists() or _is_link(recovery):
            if not archive_incomplete_recovery:
                raise RuntimeError(f"previous update requires recovery before another install: {recovery}")
            if recovery_archive_preflight is None:
                raise ValueError("update recovery archival requires a verified migration preflight")
            archived = archive_incomplete_update_recovery(
                install_dir, preflight=recovery_archive_preflight,
            )
        yield archived
