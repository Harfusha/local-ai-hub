"""Bounded, read-only source slices confined to the adapter workspace."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_SOURCE_LINES = 200
SOURCE_SLICE_FIELDS = (
    "action", "path", "relative_path", "file_sha256", "line_start", "line_end",
    "requested_line_start", "requested_line_end", "total_lines", "query_match", "query_match_span",
    "text", "truncated", "complete", "offset", "next_offset",
)

_LINE_BREAK = re.compile(r"\r\n|[\r\n]")


def _line_break_count(content: str, start: int, end: int) -> int:
    """Count CR/LF/CRLF endings whose end position is in (start, end]."""
    if end <= start:
        return 0
    lf_count = content.count("\n", start, end)
    cr_count = content.count("\r", start, end)
    if not cr_count:
        return lf_count
    count = lf_count + cr_count - content.count("\r\n", start, end)
    if end < len(content) and content[end - 1] == "\r" and content[end] == "\n":
        count -= 1
    return count


def source_page_char_limit(requested_tokens: int, max_text_chars: int) -> int:
    """Existing exact source projection cap, shared with literal selection."""
    return min(max_text_chars, max(1, requested_tokens // 4))


def _query_match_visible(span: Any, offset: int, length: int) -> bool:
    # Match coordinates are half-open offsets relative to the requested range.
    return (isinstance(span, list) and len(span) == 2
            and all(type(value) is int for value in span)
            and offset <= span[0] < span[1] <= offset + length)


def source_page_prefix(page: dict[str, Any], length: int) -> dict[str, Any]:
    """Project a verified page's prefix using its original physical line origin.

    Only CR/LF/CRLF end source lines. The final returned character belongs to
    its line, including a split CRLF. An unchanged page retains its original
    terminal cursor (which may be null even when its offset is nonzero).
    """
    text = page["text"]
    if type(length) is not int or not 0 <= length <= len(text) or (text and not length):
        raise ValueError("invalid source page prefix")
    result = {key: page[key] for key in SOURCE_SLICE_FIELDS if key in page}
    if length < len(text):
        result.update(
            text=text[:length],
            line_end=page["line_start"] + _line_break_count(text, 0, length - 1),
            next_offset=page["offset"] + length,
            truncated=True,
            complete=False,
        )
        if "query_match" in result:
            # A clipped prefix cannot claim a full literal unless its exact
            # span still fits. Do not retain an unverifiable legacy True.
            result["query_match"] = (result["query_match"] is True and
                                     _query_match_visible(result.get("query_match_span"), page["offset"], length))
    return result


def _after_line_breaks(content: str, count: int, *, start: int = 0) -> int:
    """Locate a bounded line window without copying the complete source text."""
    if count <= 0:
        return start
    if count <= MAX_SOURCE_LINES:
        for index, match in enumerate(_LINE_BREAK.finditer(content, start), 1):
            if index == count:
                return match.end()
        return len(content)
    # For a deep page in a newline-dense file, use C-level counts instead of
    # constructing one match or line per preceding newline. Clamp at EOF.
    low, high = start, len(content)
    completed = 0
    while low + 1 < high:
        middle = (low + high) // 2
        observed = completed + _line_break_count(content, low, middle)
        if observed < count:
            low, completed = middle, observed
        else:
            high = middle
    return high


@dataclass(frozen=True, slots=True)
class AuthorizedSourceRoot:
    """One local MCP source read's authorized path and physical directory."""
    path: Path
    identity: tuple[int, int]


def _bound_source_root_current(binding: AuthorizedSourceRoot) -> bool:
    from .api_spec_extraction import _directory_identity, _linked_stat

    try:
        info = binding.path.lstat()
        return (stat.S_ISDIR(info.st_mode) and not _linked_stat(info)
                and _directory_identity(info) == binding.identity
                and binding.path.resolve(strict=True) == binding.path)
    except (OSError, RuntimeError, ValueError):
        return False


def authorize_source_root(config: dict[str, Any], raw: Any) -> AuthorizedSourceRoot:
    """Apply the existing server root policy before any local source access."""
    from .repository_scope import RepositoryScopeError, authorized_repository_root
    from .api_spec_extraction import _directory_identity

    if (not isinstance(raw, str) or not raw.strip() or "\x00" in raw
            or len(raw.strip()) > 4096 or not Path(raw.strip()).is_absolute()):
        raise RepositoryScopeError("source requires an explicit absolute repository root", "invalid_root")
    root = Path(authorized_repository_root(config, raw))
    try:
        identity = _directory_identity(root.lstat())
    except (OSError, RuntimeError, ValueError) as exc:
        raise RepositoryScopeError("source repository identity is unavailable", "invalid_root") from exc
    binding = AuthorizedSourceRoot(root, identity)
    if identity[1] <= 0 or not _bound_source_root_current(binding):
        raise RepositoryScopeError("source repository identity changed or is unavailable", "invalid_root")
    return binding


def source_scope_error(exc: Any) -> dict[str, Any]:
    return {"success": False, "action": "source", "status_code": exc.status_code,
            "error_code": exc.code, "error": str(exc), "terminal": True, "retryable": False,
            "operation_not_started": True}


def read_source_document(workspace: str | Path | AuthorizedSourceRoot, path: str, expected_file_sha256: str = "") -> dict[str, Any]:
    """Read one bounded, stable source revision for internal source checks."""
    def failure(message: str) -> dict[str, Any]:
        return {"success": False, "action": "source", "error": message,
                "terminal": True, "retryable": False}

    if not isinstance(path, str) or not path or len(path) > 32768 or "\x00" in path:
        return failure("path must be a non-empty bounded source path")
    if not isinstance(expected_file_sha256, str):
        return failure("expected_file_sha256 must be a string")
    def identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)

    def same_file_identity(value: os.stat_result) -> tuple[int, int, int, int]:
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)

    binding = workspace if isinstance(workspace, AuthorizedSourceRoot) else None
    if binding is not None:
        from .api_spec_extraction import _api_source_stat, _open_api_source, _linked_stat
    try:
        if binding is not None:
            if not _bound_source_root_current(binding):
                return failure("authorized source repository changed; source not read")
            root = binding.path
        else:
            if isinstance(workspace, AuthorizedSourceRoot):
                return failure("invalid source binding")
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
        if binding is None and not target.is_file():
            return failure("source path must name a regular file")
        # Source excerpts leave the process. Keep local credentials out of
        # those excerpts even when the repository root is authorized.
        name = target.name.casefold()
        env_template = name.endswith((".example", ".sample", ".template"))
        if ((name == ".env" or name.startswith(".env.")) and not env_template
                or name in {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}):
            return failure("source path names a sensitive credential file")
        if binding is not None:
            path_before = _api_source_stat(root, binding.identity, target)
            if not 0 <= path_before.st_size <= MAX_SOURCE_BYTES:
                return failure("source file exceeds the 4 MiB read bound")
            if not _bound_source_root_current(binding):
                return failure("authorized source repository changed; source not read")
            descriptor = _open_api_source(root, binding.identity, target)
        else:
            path_before = target.stat()
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(target, flags)
        with os.fdopen(descriptor, "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode):
                return failure("source path must name a regular file")
            # Never read from a substituted descriptor, even when the path's
            # later identity check would detect it. Windows handle and path
            # change times differ; compare stable identity across them.
            if same_file_identity(path_before) != same_file_identity(before):
                return failure("source changed before reading; slice not returned")
            if binding is not None:
                checked = _api_source_stat(root, binding.identity, target)
                if (_linked_stat(before) or identity(checked) != identity(path_before)
                        or not _bound_source_root_current(binding)):
                    return failure("authorized source changed before reading; slice not returned")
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
        if binding is not None:
            current = _api_source_stat(root, binding.identity, current_target)
            if not _bound_source_root_current(binding):
                return failure("authorized source repository changed; slice not returned")
        else:
            current = current_target.stat()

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
        if re.search(rb"(?m)^-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----\r?$", data):
            return failure("source contains a private key")
        content = data.decode("utf-8", errors="strict")
    except FileNotFoundError:
        return failure("source file not found")
    except (OSError, ValueError, RuntimeError) as exc:
        if binding is not None:
            return failure("authorized source is unavailable or changed; slice not returned")
        return failure(f"source read rejected: {type(exc).__name__}")

    digest = hashlib.sha256(data).hexdigest()
    if expected_file_sha256 and expected_file_sha256 != digest:
        return failure("source revision changed; restart pagination")
    total_lines = _line_break_count(content, 0, len(content))
    if content and content[-1] not in "\r\n":
        total_lines += 1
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
    total_lines = document["total_lines"]
    # Reuse preceding hint offsets rather than allocating all source lines.
    hint_offsets: dict[int, int] = {}
    previous_hint, previous_offset = 1, 0
    for hint in sorted({
        value for value in (line_starts or ())
        if value is not None and value <= total_lines
    }):
        previous_offset = _after_line_breaks(
            content, hint - previous_hint, start=previous_offset
        )
        hint_offsets[hint] = previous_offset
        previous_hint = hint

    locations: list[tuple[int, int] | None] = []
    for index, quote in enumerate(quotes):
        quote_hint = line_starts[index] if line_starts is not None else None
        if quote_hint is None:
            search_start, search_end = 0, len(content)
        elif quote_hint in hint_offsets:
            search_start = hint_offsets[quote_hint]
            # Keep the existing hinted window (quote line breaks plus one
            # line), but use the same CR/LF/CRLF semantics as source paging.
            quote_breaks = _line_break_count(quote, 0, len(quote))
            search_end = _after_line_breaks(content, quote_breaks + 1, start=search_start)
        else:
            locations.append(None)
            continue
        offset = content.find(quote, search_start, search_end)
        if offset < 0 or content.find(quote, offset + 1, search_end) >= 0:
            locations.append(None)
            continue
        locations.append((offset, offset + len(quote) - 1))

    # Resolve all matched start/final-character positions in one ordered
    # pass over non-overlapping prefixes. A trailing newline belongs to
    # its actual physical line, including CR-only and empty CRLF lines.
    line_numbers: dict[int, int] = {}
    previous_position, line_number = 0, 1
    for position in sorted({
        position for location in locations if location is not None for position in location
    }):
        line_number += _line_break_count(content, previous_position, position)
        line_numbers[position] = line_number
        previous_position = position
    document["matches"] = [
        None if location is None else {
            "start_line": line_numbers[location[0]], "end_line": line_numbers[location[1]],
        }
        for location in locations
    ]
    return document


def read_source_slice(
    workspace: str | Path | AuthorizedSourceRoot, path: str, *, line_start: int = 1,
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


def _casefold_match_span(line: str, needle: str) -> tuple[int, int] | None:
    """Map the existing casefold literal search back to exact source characters."""
    folded = line.casefold()
    start = folded.find(needle)
    if start < 0:
        return None
    end = start + len(needle)
    if len(folded) == len(line):
        return start, end
    # Unicode casefold can expand a character (for example ß into ss).
    # Resolve only the matching span, without a per-character offset array.
    raw_start, position = 0, 0
    for raw_end, char in enumerate(line, 1):
        position += len(char.casefold())
        if position <= start:
            raw_start = raw_end
        if position >= end:
            return raw_start, raw_end
    return None


def read_source_query_slice(workspace: str | Path | AuthorizedSourceRoot, path: str, *, query: str, max_chars: int = 4000,
                            expected_file_sha256: str = "") -> dict[str, Any]:
    """Select an exact source window, displaying the full literal when it fits."""
    document = read_source_document(workspace, path, expected_file_sha256)
    if document.get("success") is not True:
        return document
    import io

    needle = query.casefold().strip()
    from collections import deque
    previous: deque[tuple[int, int]] = deque(maxlen=20)
    match_line = None
    match_span = None
    if needle:
        with io.StringIO(document["_content"], newline="") as stream:
            for number, line in enumerate(stream, 1):
                match_span = _casefold_match_span(line, needle)
                if match_span is not None:
                    match_line = number
                    break
                previous.append((number, len(line)))
    start = match_line or 1
    preceding_chars = 0
    if match_line is not None:
        remaining_context = max_chars // 2 if type(max_chars) is int and max_chars > 0 else 0
        for number, length in reversed(previous):
            if length > remaining_context:
                break
            start = number
            preceding_chars += length
            remaining_context -= length
    span = ([preceding_chars + match_span[0], preceding_chars + match_span[1]]
            if match_span is not None else None)
    # Keep ordinary short results exactly as before. If the literal would
    # disappear beyond the page cap, use the existing range-relative cursor
    # to begin at the actual match. The omitted prefix is explicit in offset.
    offset = span[0] if span is not None and type(max_chars) is int and span[1] > max_chars else 0
    result = slice_source_document(document, line_start=start, requested_end=start + 79,
                                   max_chars=max_chars, offset=offset)
    if result.get("success") is True:
        if span is not None:
            result["query_match_span"] = span
        result["query_match"] = _query_match_visible(span, result["offset"], len(result["text"]))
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
    if line_start > total_lines and not (total_lines == 0 and line_start == 1):
        return failure("line_start exceeds the source line count")
    range_start = _after_line_breaks(content, line_start - 1)
    range_end = _after_line_breaks(content, requested_end - line_start + 1, start=range_start)
    selected_chars = range_end - range_start
    if offset > selected_chars:
        return failure("offset exceeds the selected source range")
    start_position = range_start + offset
    text = content[start_position:min(range_end, start_position + max_chars)]
    next_offset = offset + len(text) if offset + len(text) < selected_chars else None
    truncated = offset != 0 or next_offset is not None
    # Match StringIO(newline=""): only CR, LF and CRLF end source lines.
    # A newline containing the final returned character belongs to that line.
    end_position = start_position + len(text)
    start_breaks = _line_break_count(content, range_start, start_position)
    end_breaks = _line_break_count(content, range_start, end_position - 1) if text else 0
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
