"""One-time owner-scoped local Cursor/Antigravity bundle refresh during setup/update."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path, PurePosixPath
from typing import Callable

from local_ai_hub.file_locks import exclusive_file_update, replace_with_windows_retry
from tools.provider_generation_migration import _bounded_regular, _unique_json
from tools.update_transaction import _has_link_component
from tools.verify_agent_handshake import verified_plugin_generation

_LIMIT = 8 * 1024 * 1024
_MARKER = "capability-generation.json"


def _file(root: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if (not name or relative.is_absolute() or any(part in {"", ".", ".."} for part in name.split("/"))
            or "\\" in name or ":" in name or "\0" in name):
        raise ValueError("unsafe provider bundle path")
    path = root.joinpath(*relative.parts)
    if _has_link_component(path):
        raise ValueError("linked provider bundle path")
    return path


def _current(path: Path) -> bytes | None:
    if _has_link_component(path):
        raise ValueError("linked provider bundle path")
    if not path.exists():
        return None
    return _bounded_regular(path, _LIMIT)


def _encode_marker(generation: str, files: dict[str, bytes]) -> bytes:
    basis = {
        "schema_version": 1, "capability_generation": generation, "generator_contract": 2,
        "files": {name: hashlib.sha256(content).hexdigest() for name, content in sorted(files.items())},
    }
    content_id = hashlib.sha256(json.dumps(basis, ensure_ascii=False, sort_keys=True,
                                          separators=(",", ":")).encode("utf-8")).hexdigest()
    return (json.dumps({**basis, "content_id": content_id}, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _write(path: Path, before: bytes | None, after: bytes, mode: int = 0o644) -> None:
    """Replace only its exact preimage; absent paths use exclusive hard-link publication."""
    if _current(path) != before:
        raise ValueError("provider bundle path changed before publication")
    path.parent.mkdir(parents=True, exist_ok=True)
    if _has_link_component(path):
        raise ValueError("linked provider bundle path")
    descriptor, temporary = tempfile.mkstemp(prefix=".hub-provider-", dir=path.parent)
    stage = Path(temporary)
    try:
        try:
            if os.name != "nt":
                os.fchmod(descriptor, mode)
            with os.fdopen(descriptor, "wb") as stream:
                descriptor = -1
                stream.write(after)
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            if descriptor != -1:
                os.close(descriptor)
        if _current(path) != before:
            raise ValueError("provider bundle path changed before publication")
        if before is None:
            os.link(stage, path)
        else:
            replace_with_windows_retry(stage, path)
        if _current(path) != after:
            raise ValueError("provider bundle path changed after publication")
    finally:
        stage.unlink(missing_ok=True)


def _retire(path: Path, expected: bytes, staging: Path) -> None:
    """Detach one exact owned file, retaining conflict evidence until verified."""
    if _current(path) != expected or staging.exists():
        raise ValueError("provider bundle retirement preimage changed")
    os.rename(path, staging)
    try:
        if _current(staging) != expected:
            raise ValueError("provider bundle retirement moved unexpected bytes")
    except (OSError, ValueError):
        # A concurrent edit must not be discarded. Restore without overwriting
        # any replacement; if occupied, keep both for explicit reconciliation.
        if not path.exists() and not _has_link_component(path) and staging.is_file():
            os.link(staging, path)
            staging.unlink()
        raise


def _excluded_entries(target: Path, excluded: frozenset[str], owned: set[str]) -> None:
    """Never prune a directory containing unmarked user files or linked content."""
    seen = 0
    for name in excluded:
        directory = target / name
        if _has_link_component(directory):
            raise ValueError("linked excluded provider directory")
        if not directory.exists():
            continue
        if not directory.is_dir():
            raise ValueError("unrecognized excluded provider path")
        for parent, directories, files in os.walk(directory, followlinks=False):
            for leaf in [*directories, *files]:
                seen += 1
                if seen > 1024:
                    raise ValueError("excluded provider directory inspection bound exceeded")
                path = Path(parent) / leaf
                if _has_link_component(path):
                    raise ValueError("linked excluded provider entry")
                if not path.is_dir() and path.relative_to(target).as_posix() not in owned:
                    raise ValueError("unowned plugin skills/rules preserved; explicit review required")


def refresh_local_provider_bundle(
    source: Path, target: Path, *, manifest_name: str, excluded: frozenset[str],
    allow_install: bool, version_relation: Callable[[str | None, str | None], int | None],
    rewrite: Callable[[str, bytes], bytes] | None = None,
    backup_file: Callable[[Path], None] | None = None,
) -> tuple[bool, str]:
    """Refresh a selected local bundle only from verified source and owned preimages.

    The marker authorizes precisely its old listed bytes, never a directory tree.
    No unmarked differing file is overwritten; no unmarked child is removed.
    Activation is reported only after the new marker verifies all installed bytes.
    """
    source, target = source.absolute(), target.absolute()
    if source == target or _has_link_component(source) or _has_link_component(target):
        return False, "local plugin source/target is linked or not distinct"
    try:
        source_marker, error = verified_plugin_generation(source)
        if source_marker is None or manifest_name not in source_marker["files"]:
            return False, "selected local plugin generation is incomplete or unverified"
        source_marker_raw = _bounded_regular(_file(source, _MARKER), _LIMIT)
        if json.loads(source_marker_raw, object_pairs_hook=_unique_json) != source_marker:
            raise ValueError("selected local plugin generation marker changed")
        manifest = json.loads(_bounded_regular(_file(source, manifest_name), _LIMIT), object_pairs_hook=_unique_json)
        if not isinstance(manifest, dict) or manifest.get("name") != "local-ai-hub":
            return False, "selected local plugin manifest is unrecognized"
        source_version = manifest.get("version")
        if not isinstance(source_version, str) or version_relation(source_version, source_version) != 0:
            return False, "selected local plugin version is unverified"
        files: dict[str, bytes] = {}
        modes: dict[str, int] = {}
        for name, digest in source_marker["files"].items():
            if name.split("/", 1)[0] in excluded:
                continue
            path = _file(source, name)
            raw = _bounded_regular(path, _LIMIT)
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("selected local plugin bytes changed during planning")
            files[name] = rewrite(name, raw) if rewrite else raw
            modes[name] = stat.S_IMODE(path.stat().st_mode)
        # README is a known shipped informational file, not a runtime entry.
        # Keep previous setup's copy current without scanning arbitrary source files.
        readme = _file(source, "README.md")
        if "README.md" not in files and readme.is_file():
            files["README.md"] = _bounded_regular(readme, _LIMIT)
            modes["README.md"] = stat.S_IMODE(readme.stat().st_mode)
        marker_content = _encode_marker(source_marker["capability_generation"], files)
        files[_MARKER] = marker_content
        target.parent.mkdir(parents=True, exist_ok=True)
        if _has_link_component(target):
            raise ValueError("local plugin target changed")
        with exclusive_file_update(target.parent / f".{target.name}.hub-refresh.lock", timeout=10):
            exists = target.exists()
            if exists:
                previous, error = verified_plugin_generation(target)
                if previous is None or manifest_name not in previous["files"]:
                    return False, "existing plugin has no verified ownership marker; preserved"
                prior_manifest = json.loads(_bounded_regular(_file(target, manifest_name), _LIMIT), object_pairs_hook=_unique_json)
                if not isinstance(prior_manifest, dict) or prior_manifest.get("name") != "local-ai-hub":
                    return False, "existing plugin manifest is unrecognized; preserved"
                source_version, target_version = manifest.get("version"), prior_manifest.get("version")
                relation = version_relation(target_version if isinstance(target_version, str) else None,
                                            source_version if isinstance(source_version, str) else None)
                if relation is None or relation > 0:
                    return False, "newer or uncomparable local plugin preserved; current generation unverified"
                old = dict(previous["files"])
                old_marker = _bounded_regular(_file(target, _MARKER), _LIMIT)
                if json.loads(old_marker, object_pairs_hook=_unique_json) != previous:
                    raise ValueError("existing provider marker changed during planning")
            elif allow_install:
                old, old_marker = {}, None
            else:
                return False, "local plugin is absent; no new install performed"
            _excluded_entries(target, excluded, set(old))
            retired = set(old) - set(files)
            names = set(files) | retired
            before = {name: _current(_file(target, name)) for name in names}
            before_modes = {name: stat.S_IMODE(_file(target, name).stat().st_mode)
                            for name, raw in before.items() if raw is not None}
            if before[_MARKER] != old_marker:
                raise ValueError("existing provider marker changed before publication")
            for name in names - {_MARKER}:
                current = before[name]
                expected = files.get(name)
                if current is None or current == expected:
                    continue
                if old.get(name) != hashlib.sha256(current).hexdigest():
                    return False, f"unowned or edited provider file preserved: {name}"
            if all(before[name] == files.get(name) for name in names):
                return True, "selected local plugin payload verified on disk; running activation not observed"
            if _current(_file(source, _MARKER)) != source_marker_raw:
                raise ValueError("selected local plugin marker changed before publication")
            staging = Path(tempfile.mkdtemp(prefix=".hub-plugin-transaction-", dir=target.parent))
            changed: list[str] = []
            moved: dict[str, Path] = {}
            try:
                for name in sorted(set(files) - {_MARKER}):
                    path = _file(target, name)
                    if before[name] == files[name]:
                        continue
                    if before[name] is not None and backup_file is not None:
                        backup_file(path)
                    changed.append(name)
                    _write(path, before[name], files[name], before_modes.get(name, modes.get(name, 0o644)))
                for name in sorted(retired):
                    if before[name] is not None:
                        path = _file(target, name)
                        # Retired generated bytes stay in the private rollback
                        # stage until the new marker verifies; never leave old
                        # backup callbacks in the client-discovered directories.
                        held = staging / str(len(moved))
                        moved[name] = held
                        changed.append(name)
                        _retire(path, before[name], held)
                for name in names - {_MARKER}:
                    if _current(_file(target, name)) != files.get(name):
                        raise ValueError("provider bundle changed before marker publication")
                _excluded_entries(target, excluded, set())
                changed.append(_MARKER)
                _write(_file(target, _MARKER), old_marker, marker_content, before_modes.get(_MARKER, 0o644))
                actual, _ = verified_plugin_generation(target)
                if actual is None or actual != json.loads(marker_content):
                    raise ValueError("provider bundle publication marker failed readback")
            except (OSError, ValueError, RuntimeError) as rollback_error:
                conflicts = []
                for name in reversed(changed):
                    try:
                        path = _file(target, name)
                        actual_content = _current(path)
                        if actual_content == before[name]:
                            if name in moved and moved[name].exists():
                                if _current(moved[name]) != before[name]:
                                    raise ValueError("retired provider bytes changed")
                                moved[name].unlink()
                            continue
                        if actual_content != files.get(name):
                            raise ValueError("published afterimage changed")
                        if name in moved:
                            if _current(moved[name]) != before[name]:
                                raise ValueError("retired provider bytes changed")
                            os.link(moved[name], path)
                            moved[name].unlink()
                        elif before[name] is None:
                            held = staging / f"rollback-{len(changed)}-{len(conflicts)}"
                            _retire(path, files[name], held)
                            held.unlink()
                        else:
                            _write(path, files[name], before[name], before_modes[name])
                    except (OSError, ValueError):
                        conflicts.append(name)
                if conflicts or any(staging.iterdir()):
                    return False, "local plugin rollback requires review; conflicted files preserved"
                staging.rmdir()
                return False, f"local plugin refresh rolled back: {type(rollback_error).__name__}"
            # Only the exact private retired bytes may be discarded, never
            # their former containing directory or a concurrent replacement.
            for name, held in moved.items():
                if _current(held) != before[name]:
                    return False, "retired provider bytes changed in private staging; preserved"
                held.unlink()
            staging.rmdir()
            return True, "selected local plugin payload verified on disk; running activation not observed"
    except (OSError, ValueError, RuntimeError, TimeoutError) as outer_error:
        return False, f"local plugin refresh could not be verified: {type(outer_error).__name__}"
