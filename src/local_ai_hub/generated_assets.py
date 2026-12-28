"""Publish one validated managed instruction generation with rollback.

External provider activation is a separate, observed operation. Publishing these
files never claims that an already running client has reloaded its instructions.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from .file_locks import exclusive_file_update, replace_with_windows_retry

GENERATOR_CONTRACT_VERSION = 2
GENERATION_MANIFEST = "generated/capability-generation.json"

PORTABLE_PROVIDER_MANIFESTS = {
    "antigravity": "plugin.json",
    "claude": ".claude-plugin/plugin.json",
    "codex": "plugin.json",
    "copilot": "plugin.json",
    "cursor": ".cursor-plugin/plugin.json",
    "devin": "plugin.json",
    "gemini": "gemini-extension.json",
}
PORTABLE_PROVIDER_SOURCE_COPIES = (
    "skills/local-ai-orchestrator/agents/openai.yaml",
    "skills/plan-led-work/SKILL.md",
)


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


def validate_payload_replacement(root: Path, incoming_root: Path,
                                 replaced_roots: set[str] | frozenset[str] | tuple[str, ...], *,
                                 incoming_verified: bool = False,
                                 legacy_preimages: Mapping[str, bytes] | None = None) -> None:
    """Refuse payload swaps that would overwrite edited generated assets.

    Existing bytes must still match their recorded generation. A different
    incoming snapshot may replace them only when its release source was verified.
    """
    root = Path(root).absolute()
    incoming_root = Path(incoming_root).absolute()
    legacy_preimages = dict(legacy_preimages or {})
    if root.resolve() == incoming_root.resolve():
        if legacy_preimages:
            raise ValueError("One-time Codex transport migration requires a distinct incoming payload")
        return
    manifest_path = _regular_target(root, GENERATION_MANIFEST)
    if not manifest_path.exists():
        if legacy_preimages:
            raise ValueError("One-time Codex transport migration requires an owned generation")
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise ValueError("managed generation manifest is unreadable; payload update refused") from exc
    files = manifest.get("files") if isinstance(manifest, dict) else None
    identity = {
        "generator_contract": manifest.get("generator_contract") if isinstance(manifest, dict) else None,
        "capability_generation": manifest.get("capability_generation") if isinstance(manifest, dict) else None,
        "files": files,
    }
    expected_id = hashlib.sha256(_encoded(identity)).hexdigest()
    if (not isinstance(manifest, dict) or manifest.get("schema_version") != 1
            or not isinstance(files, dict)
            or manifest.get("generation_id") != expected_id):
        raise ValueError("managed generation manifest is invalid; payload update refused")

    roots = set(replaced_roots)
    if legacy_preimages:
        legacy_manifest = "plugins/codex/local-ai-hub/mcp.json"
        legacy_marker = "plugins/codex/local-ai-hub/capability-generation.json"
        if (not incoming_verified or "plugins" not in roots
                or set(legacy_preimages) != {legacy_manifest, legacy_marker}
                or legacy_marker not in files or legacy_manifest in files
                or any(not isinstance(content, bytes) for content in legacy_preimages.values())):
            raise ValueError("Invalid one-time Codex transport migration proof")
        # Setup's migration verifies the prior marker identity and both old contents.
        # Recheck their exact preimages before EACH payload swap, not only the old
        # globally-owned marker. This cannot authorize any other conflicting file.
        for name, expected_content in legacy_preimages.items():
            target = _regular_target(root, name)
            shipped = _regular_target(incoming_root, name)
            if not target.is_file() or not shipped.is_file() or target.read_bytes() != expected_content:
                raise ValueError(f"Codex transport migration preimage changed: {name}")
    for name, digest in files.items():
        relative = PurePosixPath(name) if isinstance(name, str) else PurePosixPath(".")
        if (not isinstance(name, str) or not name or "\\" in name
                or relative.is_absolute() or ".." in relative.parts or not relative.parts
                or not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)):
            raise ValueError("managed generation manifest is invalid; payload update refused")
        if relative.parts[0] not in roots:
            continue
        target = _regular_target(root, name)
        shipped = _regular_target(incoming_root, name)
        current_bytes = target.read_bytes() if target.is_file() else None
        shipped_bytes = shipped.read_bytes() if shipped.is_file() else None
        if current_bytes is None and shipped_bytes is None:
            continue
        if (incoming_verified and current_bytes is not None
                and shipped_bytes is not None and current_bytes == shipped_bytes):
            continue
        if (incoming_verified and current_bytes is not None
                and hashlib.sha256(current_bytes).hexdigest() == digest):
            continue
        if name in legacy_preimages and current_bytes == legacy_preimages[name]:
            continue
        raise ValueError(f"managed generation conflict: {name}")


def publish_generation(
    root: Path, assets: Mapping[str, bytes], *, capability_generation: str,
    portable_root: Path | None = None,
    portable_assets: Mapping[str, bytes] | None = None,
    recover_owned_generated_conflicts: bool = False,
    portable_source_updates: Mapping[str, tuple[bytes | None, bytes]] | None = None,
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
    # Portable source copies and release manifest versions are written in
    # the same rollback transaction, but are not generated ownership. A
    # subsequent installed profile must never retire these static files.
    source_mode = portable_source_updates is not None
    source_updates = dict(portable_source_updates or {})
    allowed_copies = {
        f"plugins/{provider}/local-ai-hub/{name}"
        for provider in PORTABLE_PROVIDER_MANIFESTS for name in PORTABLE_PROVIDER_SOURCE_COPIES
    }
    allowed_manifests = {
        f"plugins/{provider}/local-ai-hub/{name}"
        for provider, name in PORTABLE_PROVIDER_MANIFESTS.items()
    }
    for name, pair in source_updates.items():
        if (name in prepared or name not in allowed_copies | allowed_manifests
                or not isinstance(pair, tuple) or len(pair) != 2
                or (pair[0] is not None and not isinstance(pair[0], bytes))
                or (pair[0] is None and name in allowed_manifests)
                or not isinstance(pair[1], bytes) or len(pair[1]) > 1024 * 1024
                or (pair[0] is not None and len(pair[0]) > 1024 * 1024)):
            raise ValueError(f"invalid portable source update: {name}")
        _regular_target(root, name)
        if name in allowed_manifests:
            json.loads(pair[1])
    if GENERATION_MANIFEST in prepared:
        raise ValueError("generation manifest is owned by the publisher")
    portable_root = Path(portable_root).absolute() if portable_root is not None else None
    portable_assets = dict(portable_assets or {})
    if portable_root is not None and portable_root.resolve() == root.resolve():
        portable_root = None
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
    recovery: Path | None = None
    with exclusive_file_update(root / "generated" / "capability-generation", timeout=10):
        previous = read_generation(root)
        previous_files = previous.get("files", {})
        if not isinstance(previous_files, dict):
            previous_files = {}
        recovered: dict[str, bytes] = {}

        def recoverable(name: str) -> bool:
            parts = PurePosixPath(name).parts
            owned_generated = (parts[0] == "generated" or name == "skills/local-ai-orchestrator/SKILL.md"
                               or name.startswith("skills/local-ai-orchestrator/references/"))
            identity = {key: previous.get(key) for key in ("generator_contract", "capability_generation", "files")}
            return (recover_owned_generated_conflicts and owned_generated
                    and previous.get("generation_id") == hashlib.sha256(_encoded(identity)).hexdigest())

        def matches_expected_or_portable(name: str, current: bytes, expected: bytes | None,
                                         previous_digest: Any) -> bool:
            if expected is not None and current == expected:
                return True
            if (isinstance(previous_digest, str)
                    and hashlib.sha256(current).hexdigest() == previous_digest):
                return True
            parts = PurePosixPath(name).parts
            if parts and parts[0] in {"skills", "plugins"} and portable_assets.get(name) == current:
                return True
            if portable_root is None or not parts or parts[0] not in {"skills", "plugins"}:
                return False
            shipped = _regular_target(portable_root, name)
            return shipped.is_file() and current == shipped.read_bytes()

        for name in previous_files.keys() & prepared.keys():
            path = _regular_target(root, name)
            if (path.exists() and not matches_expected_or_portable(
                    name, path.read_bytes(), prepared[name], previous_files[name])):
                if not recoverable(name):
                    raise ValueError(f"managed generation conflict: {name}")
                recovered[name] = path.read_bytes()
        for name in prepared.keys() - previous_files.keys():
            parts = PurePosixPath(name).parts
            # Plugin payloads may be copied before their first managed generation.
            # Their portable ownership checks require the supplied baseline.
            if parts[0] != "generated" and not (portable_assets and parts[0] in {"skills", "plugins"}):
                continue
            path = _regular_target(root, name)
            if (path.exists() and not matches_expected_or_portable(
                    name, path.read_bytes(), prepared[name], None)):
                raise ValueError(f"managed generation conflict: {name}")
        retired = [name for name in previous_files if name not in prepared]
        # A modified old managed file has become a conflict, not permission to
        # delete operator data. Preserve it and report the publication failure.
        for name in retired:
            path = _regular_target(root, name)
            if (path.exists() and not matches_expected_or_portable(
                    name, path.read_bytes(), None, previous_files[name])):
                raise ValueError(f"managed generation conflict: {name}")
        if source_updates.keys() & previous_files.keys():
            raise ValueError("portable source updates cannot replace previously owned generated files")
        prepared[GENERATION_MANIFEST] = _encoded(manifest)
        targets = {name: _regular_target(root, name) for name in (*prepared, *retired, *source_updates)}
        before = {name: targets[name].read_bytes() if targets[name].exists() else None
                  for name in (*prepared, *retired)}
        for name, (preimage, _) in source_updates.items():
            path = _regular_target(root, name)
            if preimage is None:
                if path.exists():
                    raise ValueError(f"portable source update preimage changed: {name}")
                before[name] = None
                continue
            if not path.is_file() or path.stat().st_size != len(preimage):
                raise ValueError(f"portable source update preimage changed: {name}")
            with path.open("rb") as stream:
                current = stream.read(len(preimage) + 1)
            if current != preimage:
                raise ValueError(f"portable source update preimage changed: {name}")
            _regular_target(root, name)
            before[name] = current
        if recovered:
            # Only exact conflicting files from the prior owned generation are
            # retained. A fresh directory avoids replacing any recovery evidence.
            recovery_parent = root / "generated" / "recovery"
            if recovery_parent.is_symlink() or getattr(recovery_parent, "is_junction", lambda: False)():
                raise ValueError("managed generation recovery directory is linked")
            recovery_parent.mkdir(exist_ok=True)
            recovery = Path(tempfile.mkdtemp(prefix="in-place-", dir=recovery_parent))
            for name, content in recovered.items():
                if before[name] != content:
                    raise ValueError(f"managed generation conflict changed during recovery: {name}")
                _replace_bytes(_regular_target(recovery, name), content)
            _replace_bytes(recovery / "previous-generation.json", before[GENERATION_MANIFEST] or b"{}")
        changed: list[str] = []
        try:
            for name, (_, content) in sorted(source_updates.items()):
                if before[name] != content:
                    _replace_bytes(_regular_target(root, name), content)
                    changed.append(name)
            order = (sorted(prepared, key=lambda name: (name.startswith("plugins/") and
                     name.endswith("/capability-generation.json"), name)) if source_mode else sorted(prepared))
            for name in order:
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
    return {**manifest, **({"recovery_path": str(recovery)} if recovery is not None else {})}
