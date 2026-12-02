"""Publish one validated managed instruction generation with rollback.

External provider activation is a separate, observed operation. Publishing these
files never claims that an already running client has reloaded its instructions.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

from .file_locks import exclusive_file_update, replace_with_windows_retry

GENERATOR_CONTRACT_VERSION = 2
GENERATION_MANIFEST = "generated/capability-generation.json"


def _encoded(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _regular_target(root: Path, relative: str) -> Path:
    part = Path(relative)
    if part.is_absolute() or ".." in part.parts or not part.parts:
        raise ValueError("generated asset must stay inside the managed installation")
    target = root / part
    for path in (target, *target.parents):
        if path == root.parent:
            break
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError(f"generated asset contains a symbolic link: {relative}")
    if target.exists() and not target.is_file():
        raise ValueError(f"generated asset is not a regular file: {relative}")
    return target


def _replace_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".hub-generation-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        replace_with_windows_retry(Path(temporary), path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def read_generation(root: Path) -> dict[str, Any]:
    try:
        value = json.loads((root / GENERATION_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) and value.get("schema_version") == 1 else {}


def generation_matches(root: Path, generation_id: str) -> bool:
    """Verify actual managed bytes, not just an equal package version."""
    manifest = read_generation(root)
    if not generation_id or manifest.get("generation_id") != generation_id:
        return False
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        return False
    try:
        return all(
            isinstance(name, str) and isinstance(digest, str)
            and hashlib.sha256(_regular_target(root, name).read_bytes()).hexdigest() == digest
            for name, digest in files.items()
        )
    except (OSError, ValueError):
        return False


def publish_generation(
    root: Path, assets: Mapping[str, bytes], *, capability_generation: str,
) -> dict[str, Any]:
    """Validate everything first, replace managed files, activate manifest last.

    The ownership list covers only generated assets. Unrelated files and custom
    settings are untouched. A failed replacement restores the prior complete
    generation; an incomplete rollback is an explicit error, never success.
    """
    root = Path(root).absolute()
    if root.is_symlink():
        raise ValueError("managed generation root cannot be a symbolic link")
    prepared = dict(assets)
    if GENERATION_MANIFEST in prepared:
        raise ValueError("generation manifest is owned by the publisher")
    for name, content in prepared.items():
        _regular_target(root, name)
        if not isinstance(content, bytes):
            raise TypeError("generated asset content must be bytes")
        if name.endswith(".json"):
            json.loads(content)
        elif name.endswith((".md", ".yaml", ".toml")):
            content.decode("utf-8")
    digests = {name: hashlib.sha256(content).hexdigest() for name, content in sorted(prepared.items())}
    identity = {"generator_contract": GENERATOR_CONTRACT_VERSION,
                "capability_generation": capability_generation, "files": digests}
    generation_id = hashlib.sha256(_encoded(identity)).hexdigest()
    manifest = {"schema_version": 1, **identity, "generation_id": generation_id,
                "activation": "published_pending_provider_reload"}
    root.mkdir(parents=True, exist_ok=True)
    (root / "generated").mkdir(parents=True, exist_ok=True)
    with exclusive_file_update(root / "generated" / "capability-generation", timeout=10):
        previous = read_generation(root)
        previous_files = previous.get("files", {})
        if not isinstance(previous_files, dict):
            previous_files = {}
        for name in previous_files.keys() & prepared.keys():
            path = _regular_target(root, name)
            if (path.exists() and path.read_bytes() != prepared[name]
                    and hashlib.sha256(path.read_bytes()).hexdigest() != previous_files[name]):
                raise ValueError(f"managed generation conflict: {name}")
        retired = [name for name in previous_files if name not in prepared]
        # A modified old managed file has become a conflict, not permission to
        # delete operator data. Preserve it and report the publication failure.
        for name in retired:
            path = _regular_target(root, name)
            if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() != previous_files[name]:
                raise ValueError(f"managed generation conflict: {name}")
        prepared[GENERATION_MANIFEST] = _encoded(manifest)
        targets = {name: _regular_target(root, name) for name in (*prepared, *retired)}
        before = {name: path.read_bytes() if path.exists() else None for name, path in targets.items()}
        changed: list[str] = []
        try:
            for name in sorted(prepared):
                if name == GENERATION_MANIFEST:
                    continue
                if before[name] != prepared[name]:
                    _replace_bytes(targets[name], prepared[name])
                    changed.append(name)
            for name in retired:
                if targets[name].exists():
                    targets[name].unlink()
                    changed.append(name)
            _replace_bytes(targets[GENERATION_MANIFEST], prepared[GENERATION_MANIFEST])
            changed.append(GENERATION_MANIFEST)
        except BaseException as error:
            rollback_errors: list[str] = []
            for name in reversed(changed):
                try:
                    if before[name] is None:
                        targets[name].unlink(missing_ok=True)
                    else:
                        _replace_bytes(targets[name], before[name])
                except OSError:
                    rollback_errors.append(name)
            if rollback_errors:
                raise RuntimeError("generation rollback requires recovery: " + ", ".join(rollback_errors)) from error
            raise
    return manifest
