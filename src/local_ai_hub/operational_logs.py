"""Bounded, read-only access to the Hub's own operational log files.

Source IDs are an allowlist, never filesystem paths. History cursors address a
snapshot of one retained file, not a gap-free stream across rotating files.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, BinaryIO


MAX_PAGE_BYTES = 512 * 1024
MAX_HUB_ARCHIVES = 64
_ANCHOR_BYTES = 64
_MAX_CURSOR_LENGTH = 1024
_FAMILIES = (
    ("hub", "Hub", ("logs", "hub.log"), MAX_HUB_ARCHIVES),
    ("hub_stderr", "Hub stderr", ("logs", "hub_stderr.log"), 3),
    ("supervisor", "Supervisor", ("supervisor.log",), 3),
    ("llama_cpp", "llama.cpp", ("logs", "llama.cpp-server.log"), 0),
    ("agent_telemetry", "Agent telemetry", ("agents.jsonl",), 0),
)
_SOURCES = {
    family if number == 0 else f"{family}.{number}": (
        family, label if number == 0 else f"{label} · archive {number}",
        parts if number == 0 else (*parts[:-1], f"{parts[-1]}.{number}"), number > 0,
    )
    for family, label, parts, backups in _FAMILIES
    for number in range(backups + 1)
}


class LogReadError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status

    def response(self) -> dict[str, Any]:
        result = {
            "success": False, "error": str(self), "error_code": self.code,
            "terminal": True, "retryable": False,
        }
        if self.code == "log_cursor_stale":
            result["reset_required"] = True
        return result


def _stale_cursor() -> LogReadError:
    return LogReadError(
        "log_cursor_stale", "This log changed or rotated. Reload its latest entries.", status=409,
    )


def _source(source: str) -> tuple[str, str, tuple[str, ...], bool]:
    if not isinstance(source, str) or source not in _SOURCES:
        raise LogReadError("invalid_log_source", "Unknown operational log source.")
    return _SOURCES[source]


def _verify_windows_path(fd: int, expected: Path) -> None:
    # Validate the opened handle, not a second path lookup which can race a
    # junction replacement. This follows the repository's confined-read pattern.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    get_final = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    get_final.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    get_final.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    length = get_final(msvcrt.get_osfhandle(fd), buffer, len(buffer), 0)
    if not length or length >= len(buffer):
        raise OSError("cannot verify opened log")
    actual = buffer.value
    if actual.startswith("\\\\?\\UNC\\"):
        actual = "\\\\" + actual[8:]
    elif actual.startswith("\\\\?\\"):
        actual = actual[4:]
    if os.path.normcase(os.path.normpath(actual)) != os.path.normcase(os.path.normpath(str(expected))):
        raise OSError("opened log differs from managed file")


def _open_log(root: Path, parts: tuple[str, ...]) -> tuple[int, os.stat_result]:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0)
    if os.name == "nt":
        candidate = root
        for part in parts:
            candidate /= part
            info = candidate.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise OSError("log paths cannot contain reparse points")
        fd = os.open(candidate, flags)
    else:
        if not all(hasattr(os, name) for name in ("O_NOFOLLOW", "O_DIRECTORY", "O_NONBLOCK")):
            raise OSError("secure log traversal unavailable")
        directory_fd = os.open(root, flags | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts[:-1]:
                next_fd = os.open(part, flags | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = next_fd
            # O_NONBLOCK prevents a swapped FIFO from waiting for a writer.
            fd = os.open(parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise OSError("log source must be a regular file")
        if os.name == "nt":
            _verify_windows_path(fd, root.joinpath(*parts))
        return fd, info
    except Exception:
        os.close(fd)
        raise


def _metadata(root: Path, parts: tuple[str, ...]) -> dict[str, Any]:
    try:
        fd, info = _open_log(root, parts)
    except FileNotFoundError:
        return {"available": False, "size_bytes": None, "modified_at": None, "reason": "Not created"}
    except OSError:
        return {"available": False, "size_bytes": None, "modified_at": None, "reason": "Unavailable"}
    os.close(fd)
    return {"available": True, "size_bytes": info.st_size, "modified_at": info.st_mtime}


def _source_location(
    root: Path, source: str, parts: tuple[str, ...],
) -> tuple[Path, tuple[str, ...], dict[str, Any]]:
    if source != "agent_telemetry":
        return root, parts, {}
    from . import agent_telemetry

    recorder = agent_telemetry._RECORDER
    if recorder is not None:
        path = Path(recorder.log_path)
        mode = recorder.mode
    else:
        # Match the recorder's trusted server-side destination, without
        # constructing a recorder (which can create directories on a GET).
        # Preserve the final path component so no-follow can reject a symlink.
        configured_file = os.environ.get("LOCAL_AI_TELEMETRY_LOG")
        path = Path(configured_file) if configured_file else agent_telemetry._resolve_telemetry_dir() / "agents.jsonl"
        mode = agent_telemetry._resolve_default_mode()
    if not path.name or path.name in {".", ".."}:
        raise OSError("agent telemetry destination must identify a file")
    known_mode = mode if mode in {"off", "minimal", "compact", "full"} else "unknown"
    return path.parent.resolve(), (path.name,), {
        "recording_mode": known_mode,
        "file_recording_enabled": mode in {"compact", "full"} if known_mode != "unknown" else None,
    }


def _recording_metadata(metadata: dict[str, Any], recording: dict[str, Any]) -> dict[str, Any]:
    result = {**metadata, **recording}
    if not metadata["available"] and metadata.get("reason") == "Not created":
        if recording.get("recording_mode") == "off":
            result["reason"] = "Agent telemetry recording is off; no retained file"
        elif recording.get("recording_mode") == "minimal":
            result["reason"] = "Minimal mode keeps events in memory; no retained file"
    return result


def list_log_sources(state_dir: str | Path, *, hub_backup_count: int = 5) -> dict[str, Any]:
    root = Path(state_dir).resolve()
    sources = []
    # Probe fixed names, never scan a directory with unbounded user-created
    # entries. Stale numeric backups remain inspectable after config changes.
    for source, (family, label, parts, archived) in _SOURCES.items():
        try:
            source_root, source_parts, recording = _source_location(root, source, parts)
            metadata = _recording_metadata(_metadata(source_root, source_parts), recording)
        except (OSError, ValueError, RuntimeError):
            metadata = {"available": False, "size_bytes": None, "modified_at": None, "reason": "Unavailable"}
        if archived and not metadata["available"]:
            continue
        sources.append({"id": source, "label": label, "family": family, "archived": archived, **metadata})
    over_limit = _metadata(root, ("logs", f"hub.log.{MAX_HUB_ARCHIVES + 1}"))
    return {
        "success": True, "default_source": "hub", "sources": sources,
        "sources_truncated": (
            isinstance(hub_backup_count, int) and hub_backup_count > MAX_HUB_ARCHIVES
        ) or over_limit.get("reason") != "Not created",
    }


def _read_at(handle: BinaryIO, start: int, length: int) -> bytes:
    handle.seek(start)
    return handle.read(length)


def _anchor(handle: BinaryIO, start: int, length: int) -> str:
    return hashlib.blake2s(_read_at(handle, start, length), digest_size=16).hexdigest()


def _snapshot(handle: BinaryIO, source: str, info: os.stat_result) -> dict[str, Any]:
    size = info.st_size
    length = min(size, _ANCHOR_BYTES)
    return {
        "v": 1, "source": source, "device": info.st_dev, "inode": info.st_ino,
        "snapshot_end": size, "end": size,
        "head": _anchor(handle, 0, length), "tail": _anchor(handle, size - length, length),
    }


def _decode_cursor(before: str, source: str) -> dict[str, Any]:
    invalid = LogReadError("invalid_log_cursor", "Invalid log history cursor.")
    if (not isinstance(before, str) or not before or len(before) > _MAX_CURSOR_LENGTH
            or re.fullmatch(r"[A-Za-z0-9_-]+", before) is None):
        raise invalid
    try:
        cursor = json.loads(base64.b64decode(before + "=" * (-len(before) % 4), altchars=b"-_", validate=True))
    except (ValueError, UnicodeError):
        raise invalid from None
    if not isinstance(cursor, dict) or set(cursor) != {
        "v", "source", "device", "inode", "snapshot_end", "end", "head", "tail",
    }:
        raise invalid
    if cursor["source"] != source or type(cursor["v"]) is not int or cursor["v"] != 1:
        raise invalid
    if any(type(cursor[field]) is not int or not 0 <= cursor[field] < 2 ** 128
           for field in ("device", "inode", "snapshot_end", "end")):
        raise invalid
    if not 0 < cursor["end"] <= cursor["snapshot_end"]:
        raise invalid
    if any(not isinstance(cursor[field], str) or re.fullmatch(r"[0-9a-f]{32}", cursor[field]) is None
           for field in ("head", "tail")):
        raise invalid
    return cursor


def _encode_cursor(snapshot: dict[str, Any], end: int) -> str:
    raw = json.dumps({**snapshot, "end": end}, separators=(",", ":")).encode("ascii")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _check_snapshot(handle: BinaryIO, snapshot: dict[str, Any]) -> None:
    info = os.fstat(handle.fileno())
    end = snapshot["snapshot_end"]
    length = min(end, _ANCHOR_BYTES)
    if (info.st_dev != snapshot["device"] or info.st_ino != snapshot["inode"] or info.st_size < end
            or _anchor(handle, 0, length) != snapshot["head"]
            or _anchor(handle, end - length, length) != snapshot["tail"]):
        raise _stale_cursor()


def _page(handle: BinaryIO, end: int, snapshot_end: int, count: int) -> dict[str, Any]:
    if end == 0:
        return {"lines": [], "range_start": 0, "range_end": 0, "truncated": False,
                "truncated_start": False, "truncated_end": False, "byte_limit_reached": False}
    start = max(0, end - MAX_PAGE_BYTES)
    window_start = max(0, start - 4)
    window = _read_at(handle, window_start, end - window_start)
    if len(window) != end - window_start:
        raise _stale_cursor()
    # Keep a UTF-8 code point whole when a huge physical line must be split.
    while start > window_start and window[start - window_start] & 0xC0 == 0x80:
        start -= 1
    data = window[start - window_start:]
    starts_mid_line = start > 0 and window[start - window_start - 1:start - window_start] != b"\n"
    if starts_mid_line:
        first_newline = data.find(b"\n")
        if 0 <= first_newline < len(data) - 1:
            # Leave this partial line for the older page; the returned cursor
            # points at the first whole line we actually include.
            start += first_newline + 1
            data = data[first_newline + 1:]
            starts_mid_line = False
    pieces = data.split(b"\n")
    if data.endswith(b"\n"):
        pieces.pop()
    skip = max(0, len(pieces) - count)
    range_start = start + sum(len(piece) + 1 for piece in pieces[:skip])
    truncated_start = starts_mid_line and skip == 0
    truncated_end = end < snapshot_end and not data.endswith(b"\n")
    decoded = []
    for index in range(skip, len(pieces)):
        piece = pieces[index]
        if index < len(pieces) - 1 or data.endswith(b"\n"):
            piece = piece.removesuffix(b"\r")
        decoded.append(piece.decode("utf-8", errors="replace"))
    return {
        "lines": decoded,
        "range_start": range_start, "range_end": end,
        "truncated": truncated_start or truncated_end,
        "truncated_start": truncated_start, "truncated_end": truncated_end,
        "byte_limit_reached": end > MAX_PAGE_BYTES and (len(pieces) < count or truncated_start),
    }


def read_log_tail(
    state_dir: str | Path, *, source: str = "hub", lines: int = 50, before: str | None = None,
) -> dict[str, Any]:
    _, _, parts, _ = _source(source)
    if type(lines) is not int:
        raise LogReadError("invalid_log_lines", "Log line count must be an integer.")
    count = max(1, min(lines, 1000))  # Keep the existing endpoint's bounded clamp.
    cursor = _decode_cursor(before, source) if before is not None else None
    root = Path(state_dir).resolve()
    try:
        source_root, source_parts, recording = _source_location(root, source, parts)
    except (OSError, ValueError, RuntimeError):
        if cursor is not None:
            raise _stale_cursor() from None
        raise LogReadError("log_tail_unavailable", "Log tail unavailable.") from None
    try:
        fd, info = _open_log(source_root, source_parts)
    except FileNotFoundError:
        if cursor is not None:
            raise _stale_cursor() from None
        return _recording_metadata({
            "success": True, "source": source, "before": before, "lines": [], "available": False,
            "has_more": False, "next_cursor": None, "range_start": 0, "range_end": 0,
            "snapshot_end": 0, "truncated": False, "truncated_start": False,
            "truncated_end": False, "byte_limit_reached": False, "reason": "Not created",
        }, recording)
    except OSError:
        if cursor is not None:
            raise _stale_cursor() from None
        raise LogReadError("log_tail_unavailable", "Log tail unavailable.") from None
    with os.fdopen(fd, "rb", buffering=0) as handle:
        snapshot = cursor if cursor is not None else _snapshot(handle, source, info)
        _check_snapshot(handle, snapshot)
        page = _page(handle, snapshot["end"], snapshot["snapshot_end"], count)
        _check_snapshot(handle, snapshot)
    next_cursor = _encode_cursor(snapshot, page["range_start"]) if page["range_start"] > 0 else None
    return {
        "success": True, "source": source, "before": before, "available": True,
        "snapshot_end": snapshot["snapshot_end"], "has_more": next_cursor is not None,
        "next_cursor": next_cursor, **page, **recording,
    }
