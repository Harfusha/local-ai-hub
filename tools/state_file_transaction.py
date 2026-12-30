"""Reconstruct a link-free publication tree after an independent offline migration.

The caller must hold the state lease until the atomic swap and rollback decision
are complete. No migration or other writes may run on the reconstructed tree:
unchanged files share their inode with the original state until the swap.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import uuid
from pathlib import Path
from typing import Any

from local_ai_hub.install_identity import STATE_GUARD_NAME, StateDirectoryLease
from tools.state_migrations import (
    _check_disk_space, _offline_sqlite_sidecars, _reject_link_components, _sha256_file, _state_entries,
    _verify_backup_manifest,
)

_SIDECARS = ("-wal", "-shm", "-journal")


def _inventory(root: Path, *, backup_root: bool = False,
               allow_sqlite_sidecars: bool = False) -> tuple[dict[str, str], set[str], dict[str, str]]:
    files: dict[str, str] = {}
    directories: set[str] = set()
    links: dict[str, str] = {}
    allowed_sidecars = ({path.as_posix() for paths in _offline_sqlite_sidecars(root).values() for path in paths}
                        if allow_sqlite_sidecars else set())
    for item, target in _state_entries(root, external_models=True):
        relative = item.relative_to(root).as_posix()
        if target is not None:
            links[relative] = str(target)
        elif item.name == STATE_GUARD_NAME or (backup_root and relative == "manifest.json"):
            continue
        elif item.name.endswith(_SIDECARS):
            if (relative not in allowed_sidecars or not item.name.endswith(("-wal", "-shm"))
                    or not stat.S_ISREG(item.lstat().st_mode)):
                raise ValueError(f"state staging refuses SQLite sidecar: {relative}")
            database = item.with_name(item.name[:-4])
            _reject_link_components(database)
            if not database.is_file() or not stat.S_ISREG(database.lstat().st_mode):
                raise ValueError(f"orphan SQLite sidecar: {relative}")
            with database.open("rb") as stream:
                if stream.read(16) != b"SQLite format 3\x00":
                    raise ValueError(f"non-SQLite sidecar: {relative}")
            # The shared-memory index contains volatile SQLite read marks.
            # Bind its presence and size; WAL and database bytes remain hashed.
            files[relative] = (hashlib.sha256(f"sqlite-shm-size:{item.stat().st_size}".encode()).hexdigest()
                               if item.name.endswith("-shm") else _sha256_file(item))
        elif item.is_dir():
            directories.add(relative)
        elif stat.S_ISREG(item.lstat().st_mode):
            files[relative] = _sha256_file(item)
        else:
            raise ValueError(f"unsupported state entry: {relative}")
    return files, directories, links


def _digest(inventory: tuple[dict[str, str], set[str], dict[str, str]]) -> str:
    files, directories, links = inventory
    data = [files, sorted(directories), links]
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def state_inventory_digest(state_dir: Path) -> str:
    """Hash local state and opaque link descriptors without following model stores."""
    root = Path(state_dir).absolute()
    _reject_link_components(root)
    return _digest(_inventory(root, allow_sqlite_sidecars=True))


def _verify_inherited_windows_acl(path: Path, *, directory: bool) -> None:
    """Compare new entries against a fresh sibling with default inheritance."""
    from tools.windows_state_acl import describe, read

    reference = path.with_name(f".state-acl-check-{uuid.uuid4().hex}")
    if directory:
        reference.mkdir()
    else:
        with reference.open("xb"):
            pass
    try:
        if describe(read(path)) != describe(read(reference)):
            raise RuntimeError(f"new state entry did not inherit expected ACL: {path}")
    finally:
        if directory:
            reference.rmdir()
        else:
            reference.unlink()


def build_linked_state_stage(
    state_dir: Path, staged_dir: Path, stage_work: Path, backup: Path, *,
    lease: StateDirectoryLease, expected_live_digest: str | None = None,
    restore_from_backup: bool = False,
) -> dict[str, Any]:
    """Build a swap candidate without copying unchanged files.

    Capture expected_live_digest before making the backup and independent
    staging copy while holding the same lease. SQLite backup snapshots can
    legitimately differ in header bytes. For rollback, explicitly set
    restore_from_backup and supply the observed failed-state digest.
    No links are created in the candidate. The caller restores approved model
    junctions after the swap and ACL restoration.
    """
    state, staged, work, backup = (Path(p).absolute() for p in (state_dir, staged_dir, stage_work, backup))
    if not isinstance(lease, StateDirectoryLease):
        raise TypeError("an active StateDirectoryLease is required")
    for path in (state, staged, work, backup):
        _reject_link_components(path)
    lease.require_active(state)
    if work.exists() or not work.parent.is_dir() or not state.is_dir() or not staged.is_dir():
        raise ValueError("state stage requires an absent work path and existing source directories")
    if (work.is_relative_to(state) or state.is_relative_to(work)
            or work.is_relative_to(staged) or staged.is_relative_to(work)
            or work.is_relative_to(backup) or backup.is_relative_to(work)
            or staged == state or staged.is_relative_to(state) or state.is_relative_to(staged)):
        raise ValueError("state staging paths overlap")
    if work.parent.stat().st_dev != state.stat().st_dev:
        raise ValueError("state stage must be on the live state volume")
    manifest = _verify_backup_manifest(backup)
    original = _inventory(state, allow_sqlite_sidecars=True)
    live_inventory, live_dirs, live_links = original
    baseline = _digest(original)
    sidecars = {name: digest for name, digest in live_inventory.items() if name.endswith(("-wal", "-shm"))}
    normalized = {name[:-4] for name in sidecars}
    live = {name: digest for name, digest in live_inventory.items() if name not in sidecars}
    originals = {name: metadata["sha256"] for name, metadata in manifest["files"].items()}
    if not normalized <= originals.keys():
        raise RuntimeError("verified backup lacks a SQLite sidecar database")
    if expected_live_digest is not None and baseline != expected_live_digest:
        raise RuntimeError("live state changed before staging")
    if restore_from_backup and expected_live_digest is None:
        raise ValueError("rollback staging requires the observed live digest")
    if live_links != manifest.get("external_model_links", {}):
        raise RuntimeError("live model links differ from verified backup")
    if not restore_from_backup:
        if live.keys() != originals.keys():
            raise RuntimeError("live inventory differs from verified backup")
        for name, digest in live.items():
            if digest == originals[name]:
                continue
            # SQLite backup may update its header counters. Only accept that
            # exception with a caller-bound baseline and two SQLite headers.
            if expected_live_digest is None:
                raise RuntimeError("live state differs from verified backup")
            for path in (state / name, backup / name):
                _reject_link_components(path)
                with path.open("rb") as stream:
                    if stream.read(16) != b"SQLite format 3\x00":
                        raise RuntimeError(f"non-SQLite backup differs from live state: {name}")
    candidate, candidate_dirs, candidate_links = _inventory(staged, backup_root=staged == backup)
    if any(candidate.get(name) != originals[name] for name in normalized):
        raise RuntimeError("staged SQLite sidecar database differs from verified backup")
    if candidate_links and candidate_links != live_links:
        raise RuntimeError("staged model links differ from live state")
    if (not restore_from_backup and not live_dirs <= candidate_dirs
            or restore_from_backup and not candidate_dirs <= live_dirs):
        raise RuntimeError("state stage refuses unsupported directory changes")
    if restore_from_backup:
        if candidate != originals:
            raise RuntimeError("rollback stage differs from verified backup")
        if live_links != manifest.get("external_model_links", {}):
            raise RuntimeError("rollback model links differ from verified backup")
    elif not live.keys() <= candidate.keys():
        raise RuntimeError("state stage refuses file deletions")
    changed = [name for name, digest in candidate.items() if live.get(name) != digest or name in normalized]
    copied_bytes = sum((staged / name).stat().st_size for name in changed)
    # Hard links and directory entries also consume filesystem metadata.
    metadata_bytes = 4096 * (len(candidate) + len(candidate_dirs) + 1)
    _check_disk_space(work.parent, max(10 * 1024 * 1024, int((copied_bytes + metadata_bytes) * 2.5)), strict=True)
    work.mkdir()
    try:
        if os.name == "nt":
            from tools.windows_state_acl import apply, read
            # Establish the original directory security before creating children.
            apply(work, read(state))
        for name in sorted(candidate_dirs, key=lambda value: (len(Path(value).parts), value)):
            directory = work / name
            directory.mkdir()
            if os.name == "nt":
                if name in live_dirs:
                    _reject_link_components(state / name)
                    apply(directory, read(state / name))
                else:
                    _verify_inherited_windows_acl(directory, directory=True)
        for name, digest in sorted(candidate.items()):
            lease.require_active(state)
            source, destination = staged / name, work / name
            _reject_link_components(source)
            _reject_link_components(destination)
            if name in live:
                _reject_link_components(state / name)
                if os.path.samefile(source, state / name):
                    raise ValueError(f"independent staged file aliases live state: {name}")
            if live.get(name) == digest and name not in normalized:
                os.link(state / name, destination)
            else:
                with source.open("rb") as src, destination.open("xb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                    dst.flush()
                    os.fsync(dst.fileno())
                shutil.copystat(source, destination, follow_symlinks=False)
                if os.name == "nt" and name not in live:
                    _verify_inherited_windows_acl(destination, directory=False)
            if _sha256_file(destination) != digest:
                raise RuntimeError(f"state stage verification failed: {name}")
        lease.require_active(state)
        if _digest(_inventory(state, allow_sqlite_sidecars=True)) != baseline:
            raise RuntimeError("live state changed while reconstructing stage")
        if _inventory(staged, backup_root=staged == backup) != (candidate, candidate_dirs, candidate_links):
            raise RuntimeError("independent state stage changed while reconstructing")
        if _inventory(work) != (candidate, candidate_dirs, {}):
            raise RuntimeError("reconstructed state stage differs from independent stage")
        return {"stage": str(work), "changed_files": len(changed), "copied_bytes": copied_bytes,
                "live_digest": baseline, "external_model_links": live_links}
    except BaseException:
        shutil.rmtree(work)
        raise
