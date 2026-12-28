"""Publish one validated managed instruction generation with rollback.

External provider activation is a separate, observed operation. Publishing these
files never claims that an already running client has reloaded its instructions.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping, TYPE_CHECKING

from .file_locks import exclusive_file_update, replace_with_windows_retry

if TYPE_CHECKING:
    from .generation_refresh_receipt import GenerationRefreshBasis

GENERATOR_CONTRACT_VERSION = 2
GENERATION_MANIFEST = "generated/capability-generation.json"
GENERATION_REFRESH_RECEIPT_ROOT = "generated/refresh-receipts"
GENERATION_REFRESH_RECEIPT_LIMIT = 64 * 1024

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


@contextmanager
def _create_refresh_bytes(path: Path, content: bytes):
    """Publish a new ordinary member atomically; never replace a raced-in file.

    A same-directory hardlink performs no-clobber publication of fsynced bytes.
    Unsupported filesystems fail closed. Yield after successful publication so
    the caller records the new member even if temporary cleanup then fails.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".hub-generation-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
        yield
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
        if not all(
            isinstance(name, str) and isinstance(digest, str)
            and hashlib.sha256(_regular_target(root, name).read_bytes()).hexdigest() == digest
            for name, digest in files.items()
        ):
            return False
        if "refresh_receipt" in manifest:
            _committed_refresh_receipt(Path(root).absolute(), manifest["refresh_receipt"])
        return True
    except (OSError, ValueError):
        return False


class GenerationRefreshError(ValueError):
    """Typed refusal of an exact installed-generation refresh."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


_REFRESH_MANIFEST_LIMIT = 1024 * 1024
_REFRESH_FILE_LIMIT = 4 * 1024 * 1024
_REFRESH_TOTAL_LIMIT = 32 * 1024 * 1024
_REFRESH_FILE_COUNT = 1024


def _refresh_digest(value: Any) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(char in "0123456789abcdef" for char in value))


def _reserved_refresh_receipt_name(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    # Reserve the metadata path across POSIX/Windows aliases, including
    # trailing dot/space and alternate-stream spellings on Windows.
    parts = PurePosixPath(name.replace("\\", "/")).parts
    normalized = tuple(part.split(":", 1)[0].rstrip(". ").casefold() for part in parts[:2])
    return normalized == tuple(GENERATION_REFRESH_RECEIPT_ROOT.split("/"))


def _refresh_name(name: Any) -> bool:
    # Automatic refresh cannot acquire ownership of arbitrary install files,
    # lock paths, recovery records, or Windows aliases/alternate data streams.
    if not isinstance(name, str) or not name or "\\" in name:
        return False
    part = PurePosixPath(name)
    return (not part.is_absolute() and part.as_posix() == name
            and not _reserved_refresh_receipt_name(name)
            and len(part.parts) >= 2 and part.parts[0] in {"generated", "skills", "plugins"}
            and name.casefold() not in {GENERATION_MANIFEST, "generated/capability-generation.lock",
                                        "generated/recovery"}
            and not name.casefold().startswith("generated/recovery/")
            and all(value not in {".", ".."} and not value.endswith((".", " "))
                    and not PureWindowsPath(value).is_reserved()
                    and not any(ord(char) < 32 or char in ':<>|"*?' for char in value)
                    for value in part.parts))


def _refresh_names(names: Any) -> bool:
    names = list(names)
    return (len(names) <= _REFRESH_FILE_COUNT and all(_refresh_name(name) for name in names)
            and len({name.casefold() for name in names}) == len(names))


def _refresh_target(root: Path, name: str) -> Path:
    from .install_identity import _has_reparse_component

    target = root / name
    if _has_reparse_component(target):
        raise GenerationRefreshError("generation_linked_target")
    for parent in target.parents:
        if parent == root.parent:
            break
        if parent.exists() and not parent.is_dir():
            raise GenerationRefreshError("generation_invalid_target")
    return target


def _refresh_bytes(root: Path, name: str, *, limit: int = _REFRESH_FILE_LIMIT) -> bytes | None:
    target = _refresh_target(root, name)
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
        raise GenerationRefreshError("generation_invalid_target")
    try:
        # lstat rejects existing FIFOs/reparse points; nonblocking/no-follow
        # are additional guards on platforms that expose them. Compare the
        # descriptor and final path with the observed ordinary file.
        descriptor = os.open(target, os.O_RDONLY | getattr(os, "O_BINARY", 0)
                             | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            def identity(value):
                return (value.st_dev, value.st_ino, value.st_mode, value.st_nlink,
                        value.st_size, value.st_mtime_ns)
            if identity(opened) != identity(info):
                raise GenerationRefreshError("generation_changed")
            content = stream.read(limit + 1)
            final_open = os.fstat(stream.fileno())
        final_path = _refresh_target(root, name).lstat()
    except OSError:
        raise GenerationRefreshError("generation_unreadable") from None
    # Windows path/descriptor ctime can differ. Same-surface ctime must remain
    # stable, alongside exact identity on both surfaces.
    if (len(content) != info.st_size or len(content) > limit
            or identity(final_open) != identity(opened) or final_open.st_ctime_ns != opened.st_ctime_ns
            or identity(final_path) != identity(info) or final_path.st_ctime_ns != info.st_ctime_ns):
        raise GenerationRefreshError("generation_changed")
    return content


def _committed_refresh_receipt(root: Path, marker: Any) -> bytes:
    # Metadata commitment is not part of recursive generation identity. It
    # fences a missing successor even if generated content returns to an old
    # setup generation ID. The trusted setup report remains the seed authority.
    if (not isinstance(marker, dict) or set(marker) != {"setup_report_sha256", "receipt_sha256"}
            or not _refresh_digest(marker["setup_report_sha256"])
            or not _refresh_digest(marker["receipt_sha256"])):
        raise GenerationRefreshError("generation_refresh_receipt_invalid")
    raw = _refresh_bytes(root, f"{GENERATION_REFRESH_RECEIPT_ROOT}/{marker['setup_report_sha256']}.json",
                         limit=GENERATION_REFRESH_RECEIPT_LIMIT)
    if raw is None or hashlib.sha256(raw).hexdigest() != marker["receipt_sha256"]:
        raise GenerationRefreshError("generation_refresh_receipt_changed")
    return raw


def _refresh_snapshot(root: Path, install_id: str, generation_id: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    from .install_identity import read_install_identity

    if not isinstance(install_id, str) or not install_id or not _refresh_digest(generation_id):
        raise GenerationRefreshError("generation_identity_invalid")
    try:
        install = read_install_identity(root)
    except (OSError, ValueError):
        raise GenerationRefreshError("generation_install_unverified") from None
    if install.install_id != install_id or install.install_root != root:
        raise GenerationRefreshError("generation_install_changed")
    raw = _refresh_bytes(root, GENERATION_MANIFEST, limit=_REFRESH_MANIFEST_LIMIT)
    if raw is None:
        raise GenerationRefreshError("generation_manifest_missing")

    def unique_fields(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise GenerationRefreshError("generation_manifest_invalid")
            value[key] = item
        return value

    try:
        manifest = json.loads(raw, object_pairs_hook=unique_fields)
    except (ValueError, UnicodeError, RecursionError):
        raise GenerationRefreshError("generation_manifest_invalid") from None
    if not isinstance(manifest, dict):
        raise GenerationRefreshError("generation_manifest_invalid")
    files = manifest.get("files")
    identity = {key: manifest.get(key) for key in ("generator_contract", "capability_generation", "files")}
    required_fields = {"schema_version", "generator_contract", "capability_generation", "files",
                       "generation_id", "activation"}
    if (set(manifest) not in (required_fields, required_fields | {"refresh_receipt"})
            or type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1
            or manifest["activation"] != "published_pending_provider_reload"
            or type(manifest.get("generator_contract")) is not int
            or manifest["generator_contract"] != GENERATOR_CONTRACT_VERSION
            or not isinstance(manifest.get("capability_generation"), str)
            or not isinstance(files, dict) or not files or not _refresh_names(files)
            or not all(_refresh_digest(digest) for digest in files.values())
            or manifest.get("generation_id") != hashlib.sha256(_encoded(identity)).hexdigest()):
        raise GenerationRefreshError("generation_manifest_invalid")
    if manifest["generation_id"] != generation_id:
        raise GenerationRefreshError("generation_changed")
    if "refresh_receipt" in manifest:
        _committed_refresh_receipt(root, manifest["refresh_receipt"])
    before = {GENERATION_MANIFEST: raw}
    total = len(raw)
    for name, digest in files.items():
        content = _refresh_bytes(root, name)
        if content is None or hashlib.sha256(content).hexdigest() != digest:
            raise GenerationRefreshError("generation_owned_bytes_changed")
        total += len(content)
        if total > _REFRESH_TOTAL_LIMIT:
            raise GenerationRefreshError("generation_size_limit")
        before[name] = content
    return manifest, before


def preflight_generation_refresh(root: Path, *, expected_install_id: str,
                                 expected_generation_id: str) -> dict[str, Any]:
    """Read-only pre-render ownership proof; publish must recheck under its lock.

    A future installed refresh caller must also coordinate the installer/config
    locks and check its active config and provider-runtime inputs before rendering.
    This proof does not authorize or perform any publication by itself.
    """
    try:
        manifest, _ = _refresh_snapshot(Path(root).absolute(), expected_install_id, expected_generation_id)
    except OSError:
        raise GenerationRefreshError("generation_unreadable") from None
    return {"generation_id": manifest["generation_id"],
            "capability_generation": manifest["capability_generation"],
            "status": "owned_generation_verified"}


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
                or _reserved_refresh_receipt_name(name)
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
    expected_install_id: str | None = None,
    expected_generation_id: str | None = None,
    refresh_receipt_basis: GenerationRefreshBasis | None = None,
    refresh_settings_revision: str | None = None,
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
    if any(_reserved_refresh_receipt_name(name) for name in prepared):
        raise GenerationRefreshError("generation_refresh_receipt_reserved")
    strict_refresh = expected_install_id is not None or expected_generation_id is not None
    with_refresh_receipt = refresh_receipt_basis is not None or refresh_settings_revision is not None
    if with_refresh_receipt:
        from .generation_refresh_receipt import (
            GenerationRefreshBasis, REFRESH_RECEIPT_LIMIT, successor_receipt_bytes,
            successor_receipt_name, verify_generation_refresh_basis, verify_setup_report_seed,
        )
        if (not strict_refresh or not isinstance(refresh_receipt_basis, GenerationRefreshBasis)
                or refresh_receipt_basis.root != root
                or refresh_receipt_basis.install_id != expected_install_id
                or refresh_receipt_basis.prior_generation_id != expected_generation_id
                or not _refresh_digest(refresh_settings_revision)
                or not _refresh_digest(capability_generation)):
            raise GenerationRefreshError("generation_refresh_receipt_invalid")
    if strict_refresh:
        if (not isinstance(expected_install_id, str) or not expected_install_id
                or not _refresh_digest(expected_generation_id)
                or not isinstance(capability_generation, str) or not capability_generation
                or portable_root is not None or portable_assets is not None
                or recover_owned_generated_conflicts or portable_source_updates is not None
                or not prepared or not _refresh_names(prepared)
                or any(not isinstance(content, bytes) or len(content) > _REFRESH_FILE_LIMIT
                       for content in prepared.values())
                or sum(map(len, prepared.values())) > _REFRESH_TOTAL_LIMIT):
            raise GenerationRefreshError("generation_refresh_invalid")
        # Validate root and generation-directory ownership before opening a lock
        # or creating anything. Repeat the exact proof inside the common lock.
        from .install_identity import read_install_identity
        try:
            install = read_install_identity(root)
        except (OSError, ValueError):
            raise GenerationRefreshError("generation_install_unverified") from None
        if install.install_id != expected_install_id or install.install_root != root:
            raise GenerationRefreshError("generation_install_changed")
        _refresh_target(root, GENERATION_MANIFEST)
        if not (root / "generated").is_dir():
            raise GenerationRefreshError("generation_manifest_missing")
        for name in prepared:
            _refresh_target(root, name)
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
    if not strict_refresh:
        root.mkdir(parents=True, exist_ok=True)
        (root / "generated").mkdir(parents=True, exist_ok=True)
    elif (len(_encoded(manifest)) > _REFRESH_MANIFEST_LIMIT
          or sum(map(len, prepared.values())) + len(_encoded(manifest)) > _REFRESH_TOTAL_LIMIT):
        raise GenerationRefreshError("generation_size_limit")
    recovery: Path | None = None
    with exclusive_file_update(root / "generated" / "capability-generation", timeout=10):
        strict_before = None
        successor_name = None
        successor_content = None
        if with_refresh_receipt:
            verify_generation_refresh_basis(refresh_receipt_basis)
            successor_name = successor_receipt_name(refresh_receipt_basis.setup_report_sha256)
            if generation_id != expected_generation_id:
                successor_content = successor_receipt_bytes(
                    refresh_receipt_basis, generation_id=generation_id,
                    capability_generation=capability_generation, settings_revision=refresh_settings_revision,
                )
                manifest["refresh_receipt"] = {
                    "setup_report_sha256": refresh_receipt_basis.setup_report_sha256,
                    "receipt_sha256": hashlib.sha256(successor_content).hexdigest(),
                }
                if (len(_encoded(manifest)) > _REFRESH_MANIFEST_LIMIT
                        or sum(map(len, prepared.values())) + len(_encoded(manifest)) > _REFRESH_TOTAL_LIMIT):
                    raise GenerationRefreshError("generation_size_limit")
        if strict_refresh:
            previous, strict_before = _refresh_snapshot(root, expected_install_id, expected_generation_id)
            if not with_refresh_receipt and "refresh_receipt" in previous:
                raise GenerationRefreshError("generation_refresh_receipt_required")
            if with_refresh_receipt and successor_content is None:
                # A no-op keeps the prior exact manifest commitment/bytes.
                manifest = previous
            # Even semantically identical unowned bytes cannot be adopted:
            # that would also acquire permission to retire them later.
            if not _refresh_names(set(previous["files"]) | set(prepared)):
                raise GenerationRefreshError("generation_refresh_invalid")
            for name in prepared.keys() - previous["files"].keys():
                if _refresh_bytes(root, name) is not None:
                    raise GenerationRefreshError("generation_unowned_target")
        else:
            previous = read_generation(root)
        previous_files = previous.get("files", {})
        if not isinstance(previous_files, dict):
            previous_files = {}
        if any(_reserved_refresh_receipt_name(name) for name in previous_files):
            raise GenerationRefreshError("generation_refresh_receipt_reserved")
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

        for name in (() if strict_refresh else previous_files.keys() & prepared.keys()):
            path = _regular_target(root, name)
            if (path.exists() and not matches_expected_or_portable(
                    name, path.read_bytes(), prepared[name], previous_files[name])):
                if not recoverable(name):
                    raise ValueError(f"managed generation conflict: {name}")
                recovered[name] = path.read_bytes()
        for name in (() if strict_refresh else prepared.keys() - previous_files.keys()):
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
        for name in (() if strict_refresh else retired):
            path = _regular_target(root, name)
            if (path.exists() and not matches_expected_or_portable(
                    name, path.read_bytes(), None, previous_files[name])):
                raise ValueError(f"managed generation conflict: {name}")
        if source_updates.keys() & previous_files.keys():
            raise ValueError("portable source updates cannot replace previously owned generated files")
        prepared[GENERATION_MANIFEST] = (
            strict_before[GENERATION_MANIFEST]
            if with_refresh_receipt and generation_id == expected_generation_id
            else _encoded(manifest)
        )
        targets = {name: _regular_target(root, name) for name in (*prepared, *retired, *source_updates)}
        before = ({name: strict_before.get(name) for name in (*prepared, *retired)}
                  if strict_before is not None else
                  {name: targets[name].read_bytes() if targets[name].exists() else None
                   for name in (*prepared, *retired)})
        if successor_name is not None and successor_content is not None:
            targets[successor_name] = _refresh_target(root, successor_name)
            before[successor_name] = refresh_receipt_basis.successor_preimage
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

        def check_preimage(name: str, expected: bytes | None) -> None:
            if strict_refresh and _refresh_bytes(
                root, name, limit=(_REFRESH_MANIFEST_LIMIT if name == GENERATION_MANIFEST else
                                   REFRESH_RECEIPT_LIMIT if name == successor_name else _REFRESH_FILE_LIMIT),
            ) != expected:
                raise GenerationRefreshError("generation_changed")

        try:
            for name, (_, content) in sorted(source_updates.items()):
                if before[name] != content:
                    _replace_bytes(_regular_target(root, name), content)
                    changed.append(name)
            order = (sorted(prepared, key=lambda name: (name.startswith("plugins/") and
                     name.endswith("/capability-generation.json"), name)) if source_mode or strict_refresh else sorted(prepared))
            for name in order:
                if name == GENERATION_MANIFEST:
                    continue
                check_preimage(name, before[name])
                if before[name] != prepared[name]:
                    if strict_refresh and before[name] is None:
                        with _create_refresh_bytes(targets[name], prepared[name]):
                            changed.append(name)
                    else:
                        _replace_bytes(targets[name], prepared[name])
                        changed.append(name)
            for name in retired:
                check_preimage(name, before[name])
                if targets[name].exists():
                    targets[name].unlink()
                    changed.append(name)
            if successor_name is not None and successor_content is not None:
                # Metadata is part of the same rollback transaction without
                # recursively owning its digest. Publish it BEFORE the
                # global manifest; a crash between them leaves a mismatch.
                verify_setup_report_seed(refresh_receipt_basis)
                check_preimage(successor_name, before[successor_name])
                if before[successor_name] is None:
                    with _create_refresh_bytes(targets[successor_name], successor_content):
                        changed.append(successor_name)
                else:
                    _replace_bytes(targets[successor_name], successor_content)
                    changed.append(successor_name)
            if strict_refresh:
                # The manifest is the commit marker. Do not claim a generation
                # whose completed bytes changed before this last replacement.
                for name in (*prepared, *retired):
                    check_preimage(name, before[name] if name == GENERATION_MANIFEST else prepared.get(name))
            if successor_name is not None:
                verify_setup_report_seed(refresh_receipt_basis)
                check_preimage(successor_name, successor_content if successor_content is not None else
                               refresh_receipt_basis.successor_preimage)
            if not strict_refresh or before[GENERATION_MANIFEST] != prepared[GENERATION_MANIFEST]:
                _replace_bytes(targets[GENERATION_MANIFEST], prepared[GENERATION_MANIFEST])
                changed.append(GENERATION_MANIFEST)
        except BaseException as error:
            rollback_errors: list[str] = []
            for name in reversed(changed):
                try:
                    # Preserve divergent foreign bytes observed after our replacement.
                    # The shared generation lock fences cooperating writers, not
                    # arbitrary path/identity changes by external applications.
                    check_preimage(name, successor_content if name == successor_name else prepared.get(name))
                    if before[name] is None:
                        targets[name].unlink(missing_ok=True)
                    else:
                        _replace_bytes(targets[name], before[name])
                except (OSError, GenerationRefreshError):
                    rollback_errors.append(name)
            if rollback_errors:
                raise RuntimeError("generation rollback requires recovery: " + ", ".join(rollback_errors)) from error
            raise
    return {**manifest, **({"recovery_path": str(recovery)} if recovery is not None else {}),
            **({"refresh_receipt_status": "published" if successor_content is not None else "unchanged"}
               if with_refresh_receipt else {})}
