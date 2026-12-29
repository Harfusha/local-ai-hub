"""Recheck indexed inputs before publishing source-derived relationships."""

from __future__ import annotations

from collections.abc import Iterable
import hashlib
import os
from pathlib import Path
import stat
import time

from .evidence import _evidence_path_under_root


def _identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def verified_graph_bytes(root: str, path: str, source: Path, observed: os.stat_result, digest: str) -> bytes | None:
    if not stat.S_ISREG(observed.st_mode):
        return None
    with source.open("rb") as stream:
        before = os.fstat(stream.fileno())
        # Path and handle change timestamps differ on Windows. The
        # descriptor must be the same regular file before reading.
        if (not stat.S_ISREG(before.st_mode) or _identity(before)[:4] != _identity(observed)[:4]):
            return None
        raw = stream.read(before.st_size + 1)
        after = os.fstat(stream.fileno())
    if (len(raw) != before.st_size or _identity(before) != _identity(after)
            or _evidence_path_under_root(root, path, strict=True) != source
            or _identity(source.stat()) != _identity(observed)
            or hashlib.sha256(raw).hexdigest() != digest):
        return None
    return raw


def graph_source_error(
    root: str, inputs: Iterable[tuple[str, Path, os.stat_result, str]], deadline: float,
) -> str | None:
    """Reject changed paths and same-size edits even when mtime was restored."""
    for path, source, observed, digest in inputs:
        if time.monotonic() >= deadline:
            return "scan_limit"
        try:
            if _evidence_path_under_root(root, path, strict=True) != source:
                return "source_unavailable"
            if _identity(source.stat()) != _identity(observed):
                return "source_unavailable"
            if verified_graph_bytes(root, path, source, observed, digest) is None:
                return "source_unavailable"
        except (OSError, RuntimeError, ValueError):
            return "source_unavailable"
    return "scan_limit" if time.monotonic() >= deadline else None
