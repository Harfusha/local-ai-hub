"""Bounded inventory metadata revisions for structural-search pagination."""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from typing import Callable


_SUFFIXES = (".py", ".php", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".cs")
_MAX_SOURCE_BYTES = 4 * 1024 * 1024
_MAX_INVENTORY_BYTES = 256 * 1024 * 1024


def _content_digest(path: Path, root: Path, before: os.stat_result,
                    is_symlink_or_reparse_point: Callable[[Path], bool]) -> bytes:
    """Hash a bounded regular file, rejecting path or identity changes during read."""
    def identity(value: os.stat_result) -> tuple[int, ...]:
        return (value.st_dev, value.st_ino, value.st_mode, value.st_size, value.st_mtime_ns)

    if (not stat.S_ISREG(before.st_mode) or before.st_size > _MAX_SOURCE_BYTES
            or is_symlink_or_reparse_point(path) or not path.resolve(strict=True).is_relative_to(root.resolve())):
        raise ValueError("unverifiable source file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if identity(opened) != identity(before):
            raise ValueError("source changed before hashing")
        content = hashlib.sha256()
        size = 0
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            if size > _MAX_SOURCE_BYTES:
                raise ValueError("source exceeds hashing limit")
            content.update(chunk)
        after = os.fstat(stream.fileno())
    current = path.stat(follow_symlinks=False)
    if (size != before.st_size or identity(opened) != identity(after) or identity(after) != identity(current)
            or opened.st_ctime_ns != after.st_ctime_ns or before.st_ctime_ns != current.st_ctime_ns
            or is_symlink_or_reparse_point(path) or not path.resolve(strict=True).is_relative_to(root.resolve())):
        raise ValueError("source changed during hashing")
    return content.digest()


def source_inventory_revision(
    root: Path,
    pattern: str,
    path: Path | None,
    ignore_dirs: set[str],
    *,
    is_symlink_or_reparse_point: Callable[[Path], bool],
) -> str | None:
    """Hash bounded source contents and metadata; return None when unverifiable.

    Each file is checked before and after reading. The inventory is a sequential
    scan, not an atomic filesystem snapshot.
    """
    digest = hashlib.sha256()
    digest.update(b"structural-inventory-v2\0")
    digest.update(os.fsencode(str(root)))
    digest.update(b"\0")
    digest.update(pattern.encode("utf-8", errors="replace"))
    digest.update(b"\0")
    digest.update(os.fsencode(path.relative_to(root).as_posix()) if path is not None else b"*")
    count = 0
    total_bytes = 0
    failed = False

    def feed(candidate: Path) -> bool:
        nonlocal count, total_bytes
        count += 1
        if count > 100_401:
            return False
        try:
            item = candidate.stat(follow_symlinks=False)
            rel = os.fsencode(candidate.relative_to(root).as_posix())
            stat_fields = (
                item.st_mode, item.st_dev, item.st_ino, item.st_size,
                item.st_mtime_ns, item.st_ctime_ns,
                int(getattr(item, "st_file_attributes", 0)),
            )
            digest.update(len(rel).to_bytes(4, "big"))
            digest.update(rel)
            digest.update(repr(stat_fields).encode("ascii"))
            digest.update(b"\0")
            if not stat.S_ISDIR(item.st_mode):
                total_bytes += item.st_size
                if total_bytes > _MAX_INVENTORY_BYTES:
                    return False
                digest.update(_content_digest(candidate, root, item, is_symlink_or_reparse_point))
            return True
        except (OSError, RuntimeError, ValueError):
            return False

    if path is not None:
        return digest.hexdigest() if feed(path) else None

    def onerror(_error: OSError) -> None:
        nonlocal failed
        failed = True

    for current_root, dirs, filenames in os.walk(root, onerror=onerror):
        dirs.sort()
        kept_dirs: list[str] = []
        for dirname in dirs:
            if dirname in ignore_dirs or dirname.startswith("."):
                continue
            candidate = Path(current_root) / dirname
            if not feed(candidate):
                return None
            try:
                if not is_symlink_or_reparse_point(candidate):
                    kept_dirs.append(dirname)
            except (OSError, ValueError):
                return None
        dirs[:] = kept_dirs
        for filename in sorted(filenames):
            if filename.endswith(_SUFFIXES) and not feed(Path(current_root) / filename):
                return None
        if failed:
            return None
    return digest.hexdigest() if not failed else None
