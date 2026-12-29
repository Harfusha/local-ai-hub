"""Safe, local-only storage for ONNX exports from installed model snapshots.

This module does not qualify model quality or provider capability. Callers
select an installed model and configured provider; the cache binds its export
to the exact local model tree, provider, runtime, and purpose, and validates
the exported artifact before publication.
"""

from __future__ import annotations

import hashlib
import ctypes
import errno
import json
import os
import shutil
import stat
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


_MANIFEST = "manifest.json"
_SCHEMA = 2
_CHUNK_SIZE = 1024 * 1024
_MAX_MANIFEST_BYTES = 64 * 1024
_REPARSE_POINT = 0x400
_IO_REPARSE_TAG_SYMLINK = 0xA000000C
_DEFAULT_MAX_MODEL_FILES = 20_000
_DEFAULT_MAX_MODEL_BYTES = 8 * 1024**3
_DEFAULT_MAX_EXPORT_FILES = 20_000
_DEFAULT_MAX_EXPORT_BYTES = 8 * 1024**3
_DEFAULT_SCAN_SECONDS = 120.0
_DEFAULT_EXPORT_SECONDS = 900.0


class ExportCacheError(RuntimeError):
    """Base error for a fail-closed export cache operation."""


class CacheBusyError(ExportCacheError):
    """Another process owns this cache identity's publication lock."""


class ModelChangedError(ExportCacheError):
    """Local model tree changed while it was snapshotted or exported."""


class IncompleteExportError(ExportCacheError):
    """Exporter or caller validator did not confirm a complete artifact."""


class ExistingCacheError(ExportCacheError):
    """Existing identity path is malformed; it is preserved untouched."""


@dataclass(frozen=True)
class ExportCacheResult:
    path: Path
    cache_key: str
    cache_hit: bool


Exporter = Callable[[Path, Path], None]
Validator = Callable[[Path], bool]


class OnnxExportCache:
    """Atomically cache exports produced only from an existing local model.

    ``exporter(snapshot_path, output_path)`` must export from the supplied
    immutable-by-convention snapshot. ``validator(output_path)`` must apply
    the backend's completeness checks. The cache verifies identity and
    artifact integrity, not model quality or hardware suitability. It never
    downloads weights.
    """

    def __init__(
        self,
        state_dir: str | os.PathLike[str],
        *,
        max_model_files: int = _DEFAULT_MAX_MODEL_FILES,
        max_model_bytes: int = _DEFAULT_MAX_MODEL_BYTES,
        max_export_files: int = _DEFAULT_MAX_EXPORT_FILES,
        max_export_bytes: int = _DEFAULT_MAX_EXPORT_BYTES,
        scan_timeout_seconds: float = _DEFAULT_SCAN_SECONDS,
        export_timeout_seconds: float = _DEFAULT_EXPORT_SECONDS,
    ):
        raw_state = Path(state_dir).expanduser().absolute()
        _reject_reparse_chain(raw_state)
        self.root = raw_state.resolve() / "onnx-exports"
        self.max_model_files = _positive_int("max_model_files", max_model_files)
        self.max_model_bytes = _positive_int("max_model_bytes", max_model_bytes)
        self.max_export_files = _positive_int("max_export_files", max_export_files)
        self.max_export_bytes = _positive_int("max_export_bytes", max_export_bytes)
        self.scan_timeout_seconds = _positive_number("scan_timeout_seconds", scan_timeout_seconds)
        self.export_timeout_seconds = _positive_number("export_timeout_seconds", export_timeout_seconds)

    def export(
        self,
        model_path: str | os.PathLike[str],
        *,
        provider: str,
        runtime: str,
        purpose: str,
        exporter: Exporter,
        validator: Validator,
    ) -> ExportCacheResult:
        """Return existing qualified export or publish one complete local export."""
        _require_label("provider", provider)
        _require_label("runtime", runtime)
        _require_label("purpose", purpose)
        if not callable(exporter) or not callable(validator):
            raise TypeError("exporter and validator must be callable")

        raw_source = Path(model_path).expanduser().absolute()
        _reject_reparse_chain(raw_source)
        source = raw_source.resolve(strict=True)
        if not source.is_dir():
            raise ValueError("model_path must be an existing local directory")

        # Bounded content fingerprint permits lookup without copying model data.
        scan_started = time.monotonic()
        scan_deadline = scan_started + self.scan_timeout_seconds
        source_fingerprint = _tree_fingerprint_once(
            source,
            max_files=self.max_model_files,
            max_bytes=self.max_model_bytes,
            deadline=scan_deadline,
            allow_hf_blob_links=True,
        )
        identity = {
            "model_path": os.path.normcase(str(source)),
            "model_tree_sha256": source_fingerprint,
            "provider": provider.strip(),
            "runtime": runtime.strip(),
            "purpose": purpose.strip(),
        }
        canonical_identity = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        key = hashlib.sha256(canonical_identity.encode("utf-8")).hexdigest()
        target = self.root / key

        self.root.mkdir(parents=True, exist_ok=True)
        _reject_reparse_chain(self.root.absolute())
        staging_root = self.root / ".staging"
        lock_root = self.root / ".locks"
        staging_root.mkdir(exist_ok=True)
        lock_root.mkdir(exist_ok=True)
        _reject_reparse_chain(staging_root.absolute())
        _reject_reparse_chain(lock_root.absolute())
        lock_fd: int | None = None
        lock_path: Path | None = None
        lock_identity: tuple[int, int] | None = None
        stage: Path | None = None
        try:
            lock_path = lock_root / f"{key}.lock"
            try:
                lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError as exc:
                raise CacheBusyError(f"export cache identity is locked: {key}") from exc
            lock_stat = os.fstat(lock_fd)
            lock_identity = (lock_stat.st_dev, lock_stat.st_ino)
            os.write(lock_fd, f"pid={os.getpid()}\n".encode("ascii"))
            os.close(lock_fd)
            lock_fd = None

            _reject_reparse_chain(target.absolute())
            if target.exists():
                _validate_cache_entry(
                    target,
                    identity,
                    validator,
                    max_files=self.max_export_files,
                    max_bytes=self.max_export_bytes,
                    deadline=time.monotonic() + self.export_timeout_seconds,
                )
                if _tree_fingerprint_once(
                    source,
                    max_files=self.max_model_files,
                    max_bytes=self.max_model_bytes,
                    deadline=time.monotonic() + self.scan_timeout_seconds,
                    allow_hf_blob_links=True,
                ) != source_fingerprint:
                    raise ModelChangedError("local model changed during cache lookup")
                return ExportCacheResult(target / "artifact", key, True)

            stage = Path(tempfile.mkdtemp(prefix="export-", dir=staging_root))
            snapshot = stage / "model"
            output = stage / "artifact"
            snapshot.mkdir()
            output.mkdir()
            _copy_model_tree(
                source,
                snapshot,
                max_files=self.max_model_files,
                max_bytes=self.max_model_bytes,
                deadline=scan_deadline,
                allow_hf_blob_links=True,
            )
            snapshot_fingerprint = _tree_fingerprint(
                snapshot,
                max_files=self.max_model_files,
                max_bytes=self.max_model_bytes,
                deadline=scan_deadline,
            )
            after_copy = _tree_fingerprint_once(
                source,
                max_files=self.max_model_files,
                max_bytes=self.max_model_bytes,
                deadline=scan_deadline,
                allow_hf_blob_links=True,
            )
            if source_fingerprint != snapshot_fingerprint or source_fingerprint != after_copy:
                raise ModelChangedError("local model changed while snapshot was created")

            export_started = time.monotonic()
            exporter(snapshot, output)
            if time.monotonic() - export_started > self.export_timeout_seconds:
                raise IncompleteExportError("ONNX export exceeded the configured time limit")
            _validate_artifact(
                output,
                validator,
                max_files=self.max_export_files,
                max_bytes=self.max_export_bytes,
                deadline=export_started + self.export_timeout_seconds,
            )
            if (
                _tree_fingerprint(
                    snapshot,
                    max_files=self.max_model_files,
                    max_bytes=self.max_model_bytes,
                    deadline=time.monotonic() + self.scan_timeout_seconds,
                ) != source_fingerprint
                or _tree_fingerprint_once(
                    source,
                    max_files=self.max_model_files,
                    max_bytes=self.max_model_bytes,
                    deadline=time.monotonic() + self.scan_timeout_seconds,
                    allow_hf_blob_links=True,
                ) != source_fingerprint
            ):
                raise ModelChangedError("local model changed during ONNX export")

            shutil.rmtree(snapshot)
            artifact_digest = _tree_fingerprint(
                output,
                max_files=self.max_export_files,
                max_bytes=self.max_export_bytes,
                deadline=time.monotonic() + self.export_timeout_seconds,
            )
            manifest = {"schema": _SCHEMA, "identity": identity, "artifact_sha256": artifact_digest}
            (stage / _MANIFEST).write_text(
                json.dumps(manifest, sort_keys=True, separators=(",", ":")),
                encoding="utf-8",
            )
            # The target is a single same-volume directory rename. Never
            # replace an existing entry: preserve unknown or foreign contents.
            _reject_reparse_chain(target.absolute())
            if target.exists():
                raise ExistingCacheError(f"cache entry appeared during publication: {key}")
            _rename_directory_noreplace(stage, target)
            stage = None
            return ExportCacheResult(target / "artifact", key, False)
        finally:
            if lock_fd is not None:
                os.close(lock_fd)
            if lock_path is not None and lock_identity is not None:
                try:
                    current = lock_path.stat()
                    if (current.st_dev, current.st_ino) == lock_identity:
                        lock_path.unlink()
                except FileNotFoundError:
                    pass
            # After rename stage no longer exists. Before rename, it is unique
            # to this call and contains only this call's temporary files.
            if stage is not None and stage.exists():
                shutil.rmtree(stage)


def _require_label(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty exact identity")


def _rename_directory_noreplace(source: Path, target: Path) -> None:
    """Publish atomically without replacing a concurrently created target."""
    if os.name == "nt":
        # Windows os.rename refuses an existing destination.
        os.rename(source, target)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith("linux"):
        rename = getattr(libc, "renameat2", None)
        if rename is None:
            raise ExportCacheError("atomic no-replace rename is unavailable")
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    elif sys.platform == "darwin":
        rename = getattr(libc, "renamex_np", None)
        if rename is None:
            raise ExportCacheError("atomic no-replace rename is unavailable")
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(os.fsencode(source), os.fsencode(target), 4)
    else:
        raise ExportCacheError("atomic no-replace rename is unsupported on this platform")
    if result != 0:
        code = ctypes.get_errno()
        if code in (errno.EEXIST, errno.ENOTEMPTY):
            raise FileExistsError(code, os.strerror(code), str(target))
        raise OSError(code, os.strerror(code), str(target))


def _positive_int(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _positive_number(name: str, value: float) -> float:
    result = float(value)
    if result <= 0 or not result < float("inf"):
        raise ValueError(f"{name} must be a positive finite number")
    return result


def _reject_reparse_chain(path: Path) -> None:
    """Reject symlinks/junctions in every existing component, including root."""
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        if _is_reparse_point(info):
            raise ValueError(f"paths cannot traverse reparse points: {current}")


def _is_reparse_point(info) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
    )


def _is_file_symlink(info) -> bool:
    if stat.S_ISLNK(info.st_mode):
        return True
    return getattr(info, "st_reparse_tag", None) == _IO_REPARSE_TAG_SYMLINK


def _hf_cache_layout(snapshot: Path) -> tuple[Path, Path] | None:
    snapshots = snapshot.parent
    cache_root = snapshots.parent
    if snapshots.name.casefold() != "snapshots" or not cache_root.name.casefold().startswith("models--"):
        return None
    if snapshot.parent != snapshots:
        return None
    _reject_reparse_chain(cache_root.absolute())
    blobs = cache_root / "blobs"
    _reject_reparse_chain(blobs.absolute())
    if not snapshots.is_dir() or not blobs.is_dir():
        return None
    return cache_root, blobs


def _resolve_hf_blob_link(
    link: Path,
    snapshot: Path,
    layout: tuple[Path, Path] | None,
) -> Path:
    if layout is None:
        raise ValueError(f"symlink is allowed only in a Hugging Face model snapshot: {link}")
    cache_root, blobs = layout
    if snapshot.parent != cache_root / "snapshots":
        raise ValueError(f"snapshot does not belong to this Hugging Face cache root: {link}")
    link_text = os.readlink(link)
    target_text = Path(link_text)
    if target_text.is_absolute() or target_text.drive:
        raise ValueError(f"Hugging Face blob links must be relative: {link}")
    lexical_target = Path(os.path.abspath(os.path.normpath(link.parent / target_text)))
    try:
        relative = lexical_target.relative_to(blobs)
    except ValueError as exc:
        raise ValueError(f"Hugging Face blob link escapes its model cache: {link}") from exc
    if not relative.parts:
        raise ValueError(f"Hugging Face blob link must name a blob file: {link}")
    _reject_reparse_chain(lexical_target)
    resolved = lexical_target.resolve(strict=True)
    if os.path.normcase(str(resolved)) != os.path.normcase(str(lexical_target)):
        raise ValueError(f"Hugging Face blobs cannot contain symlinks: {link}")
    try:
        resolved.relative_to(blobs)
    except ValueError as exc:
        raise ValueError(f"Hugging Face blob link escapes its model cache: {link}") from exc
    info = resolved.lstat()
    if _is_reparse_point(info) or not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Hugging Face blob target must be a regular file: {link}")
    return resolved


def _ensure_hf_link_unchanged(
    link: Path,
    snapshot: Path,
    layout: tuple[Path, Path] | None,
    expected_link_info,
    expected_target: Path,
) -> None:
    current_link_info = link.lstat()
    if not _is_file_symlink(current_link_info) or not _same_file(expected_link_info, current_link_info):
        raise ModelChangedError(f"Hugging Face snapshot link changed: {link}")
    if _resolve_hf_blob_link(link, snapshot, layout) != expected_target:
        raise ModelChangedError(f"Hugging Face snapshot link target changed: {link}")


def _bounded_tree_entries(
    root: Path,
    *,
    max_files: int,
    max_bytes: int,
    deadline: float,
    allow_hf_blob_links: bool = False,
):
    """Yield bounded, lexically ordered entries without following reparse points."""
    pending = [root]
    seen_files = 0
    seen_bytes = 0
    seen_entries = 0
    layout: tuple[Path, Path] | None = None
    while pending:
        if time.monotonic() > deadline:
            raise ExportCacheError("model tree scan exceeded the configured time limit")
        directory = pending.pop()
        directory_info = directory.lstat()
        if _is_reparse_point(directory_info) or not stat.S_ISDIR(directory_info.st_mode):
            raise ValueError(f"tree paths cannot traverse reparse points: {directory}")
        try:
            with os.scandir(directory) as entries:
                children = []
                for entry in entries:
                    if time.monotonic() > deadline:
                        raise ExportCacheError("model tree scan exceeded the configured time limit")
                    children.append(entry)
                    if seen_entries + len(children) > max_files * 2:
                        raise ExportCacheError("model tree exceeded the configured entry limit")
        except OSError as exc:
            raise ExportCacheError(f"cannot scan local model directory: {directory}") from exc
        seen_entries += len(children)
        children.sort(key=lambda item: item.name)
        subdirs = []
        for child in children:
            if time.monotonic() > deadline:
                raise ExportCacheError("model tree scan exceeded the configured time limit")
            path = Path(child.path)
            info = path.lstat()
            if _is_reparse_point(info):
                if not allow_hf_blob_links or not _is_file_symlink(info):
                    raise ValueError(f"model trees cannot contain reparse points: {path}")
                if layout is None:
                    layout = _hf_cache_layout(root)
                data_path = _resolve_hf_blob_link(path, root, layout)
                data_info = data_path.lstat()
                if not stat.S_ISREG(data_info.st_mode):
                    raise ValueError(f"Hugging Face snapshot links must point to files: {path}")
                seen_files += 1
                seen_bytes += data_info.st_size
                if seen_files > max_files:
                    raise ExportCacheError("model tree exceeded the configured file limit")
                if seen_bytes > max_bytes:
                    raise ExportCacheError("model tree exceeded the configured size limit")
                yield path, data_info, data_path, info
                continue
            if stat.S_ISDIR(info.st_mode):
                yield path, info, path, None
                subdirs.append(path)
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ValueError(f"model trees cannot contain special files: {path}")
            seen_files += 1
            seen_bytes += info.st_size
            if seen_files > max_files:
                raise ExportCacheError("model tree exceeded the configured file limit")
            if seen_bytes > max_bytes:
                raise ExportCacheError("model tree exceeded the configured size limit")
            yield path, info, path, None
        pending.extend(reversed(subdirs))


def _tree_observation(
    root: Path, *, max_files: int, max_bytes: int, deadline: float,
    allow_hf_blob_links: bool = False,
) -> tuple:
    """Observe the same bounded tree and allowed blob links without reading content."""
    from .model_file_identity import model_file_stat_identity

    _reject_reparse_chain(root.absolute())
    entries = []
    found_file = False
    for path, info, data_path, link_info in _bounded_tree_entries(
        root, max_files=max_files, max_bytes=max_bytes, deadline=deadline,
        allow_hf_blob_links=allow_hf_blob_links,
    ):
        relative = path.relative_to(root).as_posix()
        if stat.S_ISDIR(info.st_mode):
            entries.append(("D", relative))
            continue
        found_file = True
        if link_info is not None:
            layout = _hf_cache_layout(root)
            _ensure_hf_link_unchanged(path, root, layout, link_info, data_path)
        identity = model_file_stat_identity(data_path)
        after = data_path.lstat()
        if (_is_reparse_point(after) or not _same_file(info, after)
                or identity[:4] != (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)):
            raise ModelChangedError(f"file changed while observing model identity: {relative}")
        if link_info is not None:
            _ensure_hf_link_unchanged(path, root, layout, link_info, data_path)
        entries.append(("F", relative, str(data_path), identity,
                        (link_info.st_dev, link_info.st_ino, link_info.st_size, link_info.st_mtime_ns) if link_info is not None else None))
    if time.monotonic() > deadline:
        raise ExportCacheError("model tree scan exceeded the configured time limit")
    if not found_file:
        raise ValueError("model directory contains no regular files")
    return tuple(entries)


def _tree_fingerprint_once(
    root: Path, *, max_files: int, max_bytes: int, deadline: float,
    allow_hf_blob_links: bool = False,
) -> str:
    """Reuse successful installed tree verification in this Hub process only."""
    from .model_file_identity import MODEL_VERIFICATION_CACHE

    options = dict(max_files=max_files, max_bytes=max_bytes, deadline=deadline,
                   allow_hf_blob_links=allow_hf_blob_links)
    return MODEL_VERIFICATION_CACHE.verify(
        ("onnx-tree-v2", os.path.normcase(str(root)), max_files, max_bytes, allow_hf_blob_links),
        observe=lambda: _tree_observation(root, **options),
        verify=lambda: _tree_fingerprint(root, **options),
    )


def _observed_file_chunks(stream, expected_size: int, deadline: float, *,
                          timeout_message: str, changed_message: str):
    """Read only the already bounded file size plus one EOF witness.

    A concurrently growing source must not defeat the tree byte limit or fill
    the export staging disk before the existing identity checks run.
    """
    remaining = expected_size
    while remaining:
        chunk = stream.read(min(_CHUNK_SIZE, remaining))
        if time.monotonic() > deadline:
            raise ExportCacheError(timeout_message)
        if not chunk or len(chunk) > remaining:
            raise ModelChangedError(changed_message)
        remaining -= len(chunk)
        yield chunk
    if time.monotonic() > deadline:
        raise ExportCacheError(timeout_message)
    if stream.read(1):
        raise ModelChangedError(changed_message)
    if time.monotonic() > deadline:
        raise ExportCacheError(timeout_message)


def _tree_fingerprint(
    root: Path,
    *,
    max_files: int,
    max_bytes: int,
    deadline: float,
    allow_hf_blob_links: bool = False,
) -> str:
    digest = hashlib.sha256()
    found_file = False
    for path, info, data_path, link_info in _bounded_tree_entries(
        root,
        max_files=max_files,
        max_bytes=max_bytes,
        deadline=deadline,
        allow_hf_blob_links=allow_hf_blob_links,
    ):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        if stat.S_ISDIR(info.st_mode):
            digest.update(b"D\0" + len(relative).to_bytes(8, "big") + relative)
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"model trees cannot contain special files: {relative.decode('utf-8')}")
        found_file = True
        digest.update(b"F\0" + len(relative).to_bytes(8, "big") + relative)
        if link_info is not None:
            layout = _hf_cache_layout(root)
            _ensure_hf_link_unchanged(path, root, layout, link_info, data_path)
        before = data_path.lstat()
        if _is_reparse_point(before):
            raise ValueError(f"model trees cannot contain reparse points: {data_path}")
        if not _same_file(info, before):
            raise ModelChangedError(f"file changed while fingerprinting: {relative.decode('utf-8')}")
        digest.update(before.st_size.to_bytes(8, "big"))
        read_size = 0
        with _open_checked_file(data_path, before) as stream:
            for chunk in _observed_file_chunks(
                stream, before.st_size, deadline,
                timeout_message="model tree scan exceeded the configured time limit",
                changed_message=f"file changed while fingerprinting: {relative.decode('utf-8')}",
            ):
                digest.update(chunk)
                read_size += len(chunk)
            after = os.fstat(stream.fileno())
        if not _same_file(before, after) or read_size != after.st_size:
            raise ModelChangedError(f"file changed while fingerprinting: {relative.decode('utf-8')}")
        if link_info is not None:
            _ensure_hf_link_unchanged(path, root, layout, link_info, data_path)
    if not found_file:
        raise ValueError("model directory contains no regular files")
    return digest.hexdigest()


def _copy_model_tree(
    source: Path,
    destination: Path,
    *,
    max_files: int,
    max_bytes: int,
    deadline: float,
    allow_hf_blob_links: bool = False,
) -> None:
    for path, info, data_path, link_info in _bounded_tree_entries(
        source,
        max_files=max_files,
        max_bytes=max_bytes,
        deadline=deadline,
        allow_hf_blob_links=allow_hf_blob_links,
    ):
        relative = path.relative_to(source)
        target = destination / relative
        if stat.S_ISDIR(info.st_mode):
            target.mkdir(parents=True, exist_ok=True)
        elif stat.S_ISREG(info.st_mode):
            target.parent.mkdir(parents=True, exist_ok=True)
            layout = _hf_cache_layout(source) if link_info is not None else None
            if link_info is not None:
                _ensure_hf_link_unchanged(path, source, layout, link_info, data_path)
            _copy_file_bounded(data_path, target, deadline, expected=info)
            if link_info is not None:
                _ensure_hf_link_unchanged(path, source, layout, link_info, data_path)
        else:
            raise ValueError(f"model trees cannot contain special files: {relative.as_posix()}")


def _copy_file_bounded(source: Path, destination: Path, deadline: float, *, expected) -> None:
    current = source.lstat()
    if _is_reparse_point(current) or not stat.S_ISREG(current.st_mode):
        raise ValueError(f"model files cannot be reparse points: {source}")
    if not _same_file(expected, current):
        raise ModelChangedError(f"file changed before copying local model: {source}")
    with _open_checked_file(source, expected) as reader, destination.open("xb") as writer:
        for chunk in _observed_file_chunks(
            reader, expected.st_size, deadline,
            timeout_message="model snapshot copy exceeded the configured time limit",
            changed_message=f"file changed while copying local model: {source}",
        ):
            if writer.write(chunk) != len(chunk):
                raise ExportCacheError("model snapshot copy incomplete")
    if not _same_file(expected, source.lstat()):
        raise ModelChangedError(f"file changed while copying local model: {source}")


def _open_checked_file(path: Path, expected):
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        if _is_reparse_point(opened) or not _same_file(expected, opened):
            raise ModelChangedError(f"file identity changed before reading: {path}")
        return os.fdopen(descriptor, "rb")
    except Exception:
        os.close(descriptor)
        raise


def _same_file(first, second) -> bool:
    return (
        first.st_dev,
        first.st_ino,
        first.st_size,
        first.st_mtime_ns,
    ) == (
        second.st_dev,
        second.st_ino,
        second.st_size,
        second.st_mtime_ns,
    )


def _validate_artifact(
    path: Path,
    validator: Validator,
    *,
    max_files: int,
    max_bytes: int,
    deadline: float,
) -> None:
    _reject_reparse_chain(path.absolute())
    if path.is_symlink() or not path.is_dir():
        raise IncompleteExportError("export produced no regular artifact files")
    found_file = False
    for entry, info, _data_path, _link_info in _bounded_tree_entries(
        path, max_files=max_files, max_bytes=max_bytes, deadline=deadline
    ):
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise IncompleteExportError("export contains a symlink or special file")
        found_file = found_file or stat.S_ISREG(info.st_mode)
    if not found_file:
        raise IncompleteExportError("export produced no regular artifact files")
    try:
        valid = validator(path)
    except Exception as exc:
        raise IncompleteExportError("export validator failed") from exc
    if valid is not True:
        raise IncompleteExportError("export validator did not confirm a complete artifact")
    if time.monotonic() > deadline:
        raise IncompleteExportError("export validation exceeded the configured time limit")


def _validate_cache_entry(
    path: Path,
    identity: dict[str, str],
    validator: Validator,
    *,
    max_files: int,
    max_bytes: int,
    deadline: float,
) -> None:
    try:
        manifest_path = path / _MANIFEST
        _reject_reparse_chain(manifest_path.absolute())
        with manifest_path.open("rb") as stream:
            raw_manifest = stream.read(_MAX_MANIFEST_BYTES + 1)
        if len(raw_manifest) > _MAX_MANIFEST_BYTES:
            raise ValueError("manifest exceeds the size limit")
        manifest = json.loads(raw_manifest)
        if (not isinstance(manifest, dict) or set(manifest) != {"schema", "identity", "artifact_sha256"}
                or manifest.get("schema") != _SCHEMA or manifest.get("identity") != identity):
            raise ValueError("manifest identity mismatch")
        _validate_artifact(
            path / "artifact",
            validator,
            max_files=max_files,
            max_bytes=max_bytes,
            deadline=deadline,
        )
        digest = _tree_fingerprint_once(path / "artifact", max_files=max_files, max_bytes=max_bytes, deadline=deadline)
        if manifest.get("artifact_sha256") != digest:
            raise ValueError("artifact digest mismatch")
    except Exception as exc:
        raise ExistingCacheError(f"existing cache entry is not valid: {path.name}") from exc
