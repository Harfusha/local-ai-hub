"""Bounded, read-only source slices confined to the adapter workspace."""
from __future__ import annotations

import hashlib
import io
import os
import stat
from pathlib import Path
from typing import Any

MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_SOURCE_LINES = 200
SOURCE_SLICE_FIELDS = (
    "action", "path", "relative_path", "file_sha256", "line_start", "line_end",
    "requested_line_end", "total_lines", "text", "truncated", "complete", "offset", "next_offset",
)


def read_source_slice(
    workspace: str, path: str, *, line_start: int = 1,
    line_end: int = 0, max_chars: int = 4000, offset: int = 0,
    expected_file_sha256: str = "",
) -> dict[str, Any]:
    """Return exact selected text with its full source digest, or a typed error."""
    def failure(message: str) -> dict[str, Any]:
        return {"success": False, "action": "source", "error": message,
                "terminal": True, "retryable": False}

    if not isinstance(path, str) or not path or len(path) > 32768 or "\x00" in path:
        return failure("path must be a non-empty bounded source path")
    if type(line_start) is not int or line_start < 1:
        return failure("line_start must be a positive integer")
    if type(line_end) is not int or line_end < 0:
        return failure("line_end must be a non-negative integer")
    requested_end = line_end or line_start + 79
    if requested_end < line_start or requested_end - line_start + 1 > MAX_SOURCE_LINES:
        return failure(f"source range must contain 1 through {MAX_SOURCE_LINES} lines")
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    if type(max_chars) is not int or not 1 <= max_chars <= 50_000:
        return failure("max_chars must be between 1 and 50000")
=======
    if type(max_chars) is not int or max_chars < 0:
        return failure("max_chars must be a non-negative integer")
    max_chars = max(512, min(max_chars or 4000, 48_000))
>>>>>>> origin/feat/native-desktop-hub
=======
    if type(max_chars) is not int or max_chars < 0:
        return failure("max_chars must be a non-negative integer")
    max_chars = max(512, min(max_chars or 4000, 48_000))
>>>>>>> codex/pr9-v4-snapshot
=======
    if type(max_chars) is not int or max_chars < 0:
        return failure("max_chars must be a non-negative integer")
    max_chars = max(512, min(max_chars or 4000, 48_000))
>>>>>>> codex/pr9-v4-completion
    if type(offset) is not int or offset < 0:
        return failure("offset must be a non-negative integer")
    if not isinstance(expected_file_sha256, str):
        return failure("expected_file_sha256 must be a string")
    if offset and not expected_file_sha256:
        return failure("expected_file_sha256 is required for a continuation")
    try:
        root = Path(workspace).resolve(strict=True)
        if not root.is_dir():
            return failure("workspace root must be a directory")
        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            candidate.resolve(strict=False).relative_to(root)
        except ValueError:
            return failure(
                "source path must be within the workspace; if the source belongs to "
                "a different authorized workspace, provide that workspace's absolute path as root"
            )
        target = candidate.resolve(strict=True)
        try:
            relative = target.relative_to(root)
        except ValueError:
            return failure(
                "source path must be within the workspace; if the source belongs to "
                "a different authorized workspace, provide that workspace's absolute path as root"
            )
        if not target.is_file():
            return failure("source path must name a regular file")
        path_before = target.stat()
        # Nonblocking/no-follow flags also reject or avoid hanging on swapped
        # special files where the host provides these flags.
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(target, flags)
        with os.fdopen(descriptor, "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode):
                return failure("source path must name a regular file")
            if before.st_size > MAX_SOURCE_BYTES:
                return failure("source file exceeds the 4 MiB read bound")
            data = source.read(MAX_SOURCE_BYTES + 1)
            after = os.fstat(source.fileno())
        if len(data) > MAX_SOURCE_BYTES:
            return failure("source file exceeds the 4 MiB read bound")
        current_target = candidate.resolve(strict=True)
        try:
            current_target.relative_to(root)
        except ValueError:
            return failure("source path must remain within the workspace")
        current = current_target.stat()
        def identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
            return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
        def same_file_identity(value: os.stat_result) -> tuple[int, int, int, int]:
            return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
        if (
            current_target != target
            or identity(path_before) != identity(current)
            or identity(before) != identity(after)
            or same_file_identity(path_before) != same_file_identity(before)
        ):
            return failure("source changed while reading; slice not returned")
        if b"\x00" in data:
            return failure("source is binary or uses an unsupported encoding")
        content = data.decode("utf-8", errors="strict")
    except FileNotFoundError:
        return failure("source file not found")
    except (OSError, ValueError, RuntimeError) as exc:
        return failure(f"source read rejected: {type(exc).__name__}")

    digest = hashlib.sha256(data).hexdigest()
    if expected_file_sha256 and expected_file_sha256 != digest:
        return failure("source revision changed; restart pagination")
    selected_parts: list[str] = []
    total_lines = 0
    selected_chars = 0
    # A newline-dense file must not allocate millions of tiny line strings.
    with io.StringIO(content, newline="") as stream:
        for total_lines, line in enumerate(stream, 1):
            if line_start <= total_lines <= requested_end:
                selected_chars += len(line)
                selected_parts.append(line)
    if line_start > total_lines and not (total_lines == 0 and line_start == 1):
        return failure("line_start exceeds the source line count")
    selected = "".join(selected_parts)
    if offset > selected_chars:
        return failure("offset exceeds the selected source range")
    text = selected[offset:offset + max_chars]
    next_offset = offset + len(text) if offset + len(text) < selected_chars else None
    truncated = offset != 0 or next_offset is not None
    returned_end = line_start + selected[:offset].count("\n") + len(text.splitlines()) - 1
    return {
        "success": True, "action": "source", "path": str(target),
        "relative_path": relative.as_posix(), "file_sha256": digest,
        "line_start": line_start, "line_end": returned_end,
        "requested_line_end": requested_end, "total_lines": total_lines,
        "text": text, "truncated": truncated, "complete": not truncated,
        "offset": offset, "next_offset": next_offset,
    }
