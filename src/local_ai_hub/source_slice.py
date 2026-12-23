"""Bounded, read-only source slices confined to the adapter workspace."""
from __future__ import annotations

import hashlib
import io
import os
import re
import stat
from pathlib import Path
from typing import Any

MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_SOURCE_LINES = 200
SOURCE_SLICE_FIELDS = (
    "action", "path", "relative_path", "file_sha256", "line_start", "line_end",
    "requested_line_start", "requested_line_end", "total_lines", "query_match", "text", "truncated", "complete", "offset", "next_offset",
)


def read_source_document(workspace: str, path: str, expected_file_sha256: str = "") -> dict[str, Any]:
    """Read one bounded, stable source revision for internal source checks."""
    def failure(message: str) -> dict[str, Any]:
        return {"success": False, "action": "source", "error": message,
                "terminal": True, "retryable": False}

    if not isinstance(path, str) or not path or len(path) > 32768 or "\x00" in path:
        return failure("path must be a non-empty bounded source path")
    if not isinstance(expected_file_sha256, str):
        return failure("expected_file_sha256 must be a string")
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
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(target, flags)
        with os.fdopen(descriptor, "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode):
                return failure("source path must name a regular file")
            if before.st_size > MAX_SOURCE_BYTES:
                return failure("source file exceeds the 4 MiB read bound")
            # Avoid allocating the full source limit for every small file.
            # The extra byte detects growth before the identity recheck.
            data = source.read(before.st_size + 1)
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
            or len(data) != before.st_size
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
    total_lines = sum(1 for _ in io.StringIO(content, newline=""))
    return {
        "success": True, "action": "source", "path": str(target),
        "relative_path": relative.as_posix(), "file_sha256": digest,
        "total_lines": total_lines, "_content": content,
    }


def locate_source_quotes(
    workspace: str, path: str, quotes: list[str], *, expected_file_sha256: str = "",
    line_starts: list[int | None] | None = None,
) -> dict[str, Any]:
    """Locate unique bounded quotes in one stable source revision without returning source text."""
    if not isinstance(quotes, list) or not 1 <= len(quotes) <= 32:
        return {"success": False, "action": "source", "error": "quotes must contain 1 through 32 items",
                "terminal": True, "retryable": False}
    if any(not isinstance(quote, str) or not 4 <= len(quote) <= 500 or "\x00" in quote for quote in quotes):
        return {"success": False, "action": "source", "error": "each quote must contain 4 through 500 text characters",
                "terminal": True, "retryable": False}
    if line_starts is not None and (not isinstance(line_starts, list) or len(line_starts) != len(quotes) or any(
        value is not None and (type(value) is not int or value < 1) for value in line_starts
    )):
        return {"success": False, "action": "source", "error": "invalid quote line hints",
                "terminal": True, "retryable": False}
    document = read_source_document(workspace, path, expected_file_sha256)
    if document.get("success") is not True:
        return document
    content = document.pop("_content")
    matches = []
    lines = content.splitlines(keepends=True) if line_starts is not None else []
    for index, quote in enumerate(quotes):
        hint = line_starts[index] if line_starts is not None else None
        search = ("".join(lines[hint - 1:hint + quote.count("\n")]) if hint is not None else content)
        offset = search.find(quote)
        if offset < 0 or search.find(quote, offset + 1) >= 0:
            matches.append(None)
            continue
        start = (hint if hint is not None else 1) + search[:offset].count("\n")
        end = start + quote.rstrip("\r\n").count("\n")
        matches.append({"start_line": start, "end_line": end})
    document["matches"] = matches
    return document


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
    if type(max_chars) is not int or not 1 <= max_chars <= 50_000:
        return failure("max_chars must be between 1 and 50000")
    if type(offset) is not int or offset < 0:
        return failure("offset must be a non-negative integer")
    if not isinstance(expected_file_sha256, str):
        return failure("expected_file_sha256 must be a string")
    if offset and not expected_file_sha256:
        return failure("expected_file_sha256 is required for a continuation")
    document = read_source_document(workspace, path, expected_file_sha256)
    return slice_source_document(document, line_start=line_start, requested_end=requested_end,
                                 max_chars=max_chars, offset=offset)


def read_source_query_slice(workspace: str, path: str, *, query: str, max_chars: int = 4000,
                            expected_file_sha256: str = "") -> dict[str, Any]:
    """Select an exact source window around a literal query when available."""
    document = read_source_document(workspace, path, expected_file_sha256)
    if document.get("success") is not True:
        return document
    import io

    needle = query.casefold().strip()
    from collections import deque
    previous = deque(maxlen=20)
    match_line = None
    if needle:
        with io.StringIO(document["_content"], newline="") as stream:
            for number, line in enumerate(stream, 1):
                if needle in line.casefold():
                    match_line = number
                    break
                previous.append((number, len(line)))
    start = match_line or 1
    if match_line is not None:
        remaining_context = max_chars // 2 if type(max_chars) is int and max_chars > 0 else 0
        for number, length in reversed(previous):
            if length > remaining_context:
                break
            start = number
            remaining_context -= length
    result = slice_source_document(document, line_start=start, requested_end=start + 79, max_chars=max_chars)
    if result.get("success") is True:
        result["query_match"] = match_line is not None
    return result


def slice_source_document(document: dict[str, Any], *, line_start: int, requested_end: int,
                          max_chars: int, offset: int = 0) -> dict[str, Any]:
    """Slice an already verified source snapshot using validated range arguments."""
    def failure(message: str) -> dict[str, Any]:
        return {"success": False, "action": "source", "error": message,
                "terminal": True, "retryable": False}

    if document.get("success") is not True:
        return document
    if (type(line_start) is not int or line_start < 1 or type(requested_end) is not int
            or requested_end < line_start or requested_end - line_start + 1 > MAX_SOURCE_LINES
            or type(max_chars) is not int or not 1 <= max_chars <= 50_000
            or type(offset) is not int or offset < 0):
        return failure("invalid source slice range")
    target = document["path"]
    relative = Path(document["relative_path"])
    digest = document["file_sha256"]
    content = document["_content"]
    total_lines = document["total_lines"]
    selected_parts: list[str] = []
    selected_chars = 0
    # A newline-dense file must not allocate millions of tiny line strings.
    with io.StringIO(content, newline="") as stream:
        for current_line, line in enumerate(stream, 1):
            if current_line > requested_end:
                break
            if line_start <= current_line <= requested_end:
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
    # Match StringIO(newline=""): only CR, LF and CRLF end source lines.
    # A newline containing the final returned character belongs to that line.
    end_position = offset + len(text)
    start_breaks = end_breaks = 0
    for match in re.compile(r"\r\n|[\r\n]").finditer(selected):
        if match.end() > end_position:
            break
        start_breaks += match.end() <= offset
        end_breaks += match.end() < end_position
    returned_start = line_start + start_breaks
    returned_end = line_start + end_breaks if text else returned_start - 1
    return {
        "success": True, "action": "source", "path": target,
        "relative_path": relative.as_posix(), "file_sha256": digest,
        "line_start": returned_start, "line_end": returned_end, "requested_line_start": line_start,
        "requested_line_end": requested_end, "total_lines": total_lines,
        "text": text, "truncated": truncated, "complete": not truncated,
        "offset": offset, "next_offset": next_offset,
    }
