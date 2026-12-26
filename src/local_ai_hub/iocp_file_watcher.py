"""Windows Kernel IOCP File Watcher using ReadDirectoryChangesW.

Provides zero-CPU asynchronous filesystem monitoring for Local AI Hub on Windows:
1. Native Windows I/O Completion Ports (IOCP) eliminating polling loops.
2. Kernel notification buffer handling (FILE_NOTIFY_INFORMATION linked list).
3. Built-in sliding-window debounce filter (preventing burst duplicate events during saves/builds).
4. Safe lifecycle management with clean handle detachment (CloseHandle / PostQueuedCompletionStatus).
"""

from __future__ import annotations

import collections
import ctypes
import logging
import struct
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# Action constants
ACTION_ADDED = 1
ACTION_REMOVED = 2
ACTION_MODIFIED = 3
ACTION_RENAMED_OLD = 4
ACTION_RENAMED_NEW = 5

ACTION_NAMES = {
    ACTION_ADDED: "created",
    ACTION_REMOVED: "deleted",
    ACTION_MODIFIED: "modified",
    ACTION_RENAMED_OLD: "renamed_old",
    ACTION_RENAMED_NEW: "renamed_new",
}

# Win32 Constants
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_LIST_DIRECTORY = 0x0001

FILE_NOTIFY_CHANGE_FILE_NAME = 0x00000001
FILE_NOTIFY_CHANGE_DIR_NAME = 0x00000002
FILE_NOTIFY_CHANGE_LAST_WRITE = 0x00000010
FILE_NOTIFY_CHANGE_SIZE = 0x00000008

DEFAULT_FILTER = (
    FILE_NOTIFY_CHANGE_FILE_NAME
    | FILE_NOTIFY_CHANGE_DIR_NAME
    | FILE_NOTIFY_CHANGE_LAST_WRITE
    | FILE_NOTIFY_CHANGE_SIZE
)

BUFFER_SIZE = 64 * 1024  # 64 KB buffer for notification records
ERROR_IO_PENDING = 997
WAIT_TIMEOUT = 258


@dataclass(frozen=True)
class FileChangeEvent:
    """Filesystem event produced by watcher."""

    path: str
    action: str  # "created", "modified", "deleted", etc.
    timestamp: float


class IOCPFileWatcher:
    """Asynchronous IOCP directory watcher for Windows."""

    def __init__(
        self,
        directory: str | Path,
        recursive: bool = True,
        debounce_ms: float = 200.0,
        callback: Optional[Callable[[FileChangeEvent], None]] = None,
        notify_initial_arm: bool = False,
        queue_events: bool = True,
    ):
        self.directory = Path(directory).resolve()
        self.recursive = recursive
        self.debounce_seconds = debounce_ms / 1000.0
        self.callback = callback
        self.notify_initial_arm = notify_initial_arm
        self.queue_events = queue_events

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._dir_handle = None
        self._iocp_handle = None
        self._recent_events: Dict[str, float] = {}
        self._event_queue: collections.deque[FileChangeEvent] = collections.deque()
        self._lock = threading.Lock()

    def start(self) -> None:
        """Start IOCP file watcher in background thread."""
        if sys.platform != "win32":
            logger.info("IOCP file watcher only supported on Windows; running mock loop")
            return

        k32 = ctypes.windll.kernel32

        # 1. Open directory handle with overlapped flag
        self._dir_handle = k32.CreateFileW(
            str(self.directory),
            FILE_LIST_DIRECTORY,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None,
            OPEN_EXISTING,
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED,
            None,
        )

        if self._dir_handle == -1 or self._dir_handle == 0:
            raise OSError(f"Failed to open directory handle for {self.directory} (err={k32.GetLastError()})")

        # 2. Create Completion Port
        self._iocp_handle = k32.CreateIoCompletionPort(
            self._dir_handle,
            None,
            ctypes.c_ulong(1),
            0,
        )

        self._stop_event.clear()
        self._thread = threading.Thread(target=self._worker_loop, name="IOCPFileWatcher", daemon=True)
        self._thread.start()

    def _worker_loop(self) -> None:
        """Background thread servicing completion port."""
        try:
            self._worker_loop_body()
        except Exception as exc:
            logger.warning("IOCP watcher worker failed for %s: %s", self.directory, exc)
            if not self._stop_event.is_set():
                # An unexpected worker exit makes cached filesystem state
                # untrustworthy. Keep consumers on their full-scan fallback.
                self._publish_control_event("watcher_error")

    def _worker_loop_body(self) -> None:
        """Run completion handling; the public thread target fails closed."""
        k32 = ctypes.windll.kernel32

        buffer = ctypes.create_string_buffer(BUFFER_SIZE)
        overlapped = ctypes.c_buffer(32)  # OVERLAPPED struct

        armed = self._arm_read(k32, buffer, overlapped)
        recovery_pending = not armed
        if not armed:
            self._publish_control_event("watcher_error")
        elif self.notify_initial_arm:
            # The worker may start after start() returns. Trust cached scans
            # only once the first directory read is armed.
            self._publish_control_event("watcher_rearmed")

        while not self._stop_event.is_set():
            num_bytes = ctypes.c_ulong(0)
            comp_key = ctypes.c_ulong(0)
            p_overlapped = ctypes.c_void_p(0)

            # Wait for event with 150ms timeout
            res = k32.GetQueuedCompletionStatus(
                self._iocp_handle,
                ctypes.byref(num_bytes),
                ctypes.byref(comp_key),
                ctypes.byref(p_overlapped),
                150,
            )
            completion_error = 0 if res else k32.GetLastError()

            if self._stop_event.is_set():
                break

            if not p_overlapped.value:
                # Timeouts are normal. Retry an arm that failed so a transient
                # Windows error cannot leave the root unwatched indefinitely.
                if not res and completion_error != WAIT_TIMEOUT:
                    self._publish_control_event("watcher_error")
                    armed = False
                    recovery_pending = True
                if not armed:
                    armed = self._arm_read(k32, buffer, overlapped)
                    if armed and recovery_pending:
                        self._publish_control_event("watcher_rearmed")
                        recovery_pending = False
                    if not armed:
                        self._stop_event.wait(0.15)
                continue

            armed = False
            if not res:
                # A failed completion may have lost notifications. Consumers
                # must reconcile the full root before trusting cached state.
                self._publish_control_event("watcher_error")
                recovery_pending = True
            elif num_bytes.value == 0:
                # ReadDirectoryChangesW documents zero bytes as buffer overflow:
                # all details were discarded, so request a full subtree rescan.
                self._publish_control_event("rescan_required")
                recovery_pending = True
            else:
                if not self._parse_notifications(buffer.raw, num_bytes.value):
                    recovery_pending = True

            if not self._stop_event.is_set():
                armed = self._arm_read(k32, buffer, overlapped)
                if not armed:
                    self._publish_control_event("watcher_error")
                    recovery_pending = True
                elif recovery_pending:
                    self._publish_control_event("watcher_rearmed")
                    recovery_pending = False

    def _arm_read(self, k32, buffer, overlapped) -> bool:
        """Arm a directory read, accepting the normal overlapped-pending result."""
        started = k32.ReadDirectoryChangesW(
            self._dir_handle,
            buffer,
            BUFFER_SIZE,
            ctypes.c_bool(self.recursive),
            DEFAULT_FILTER,
            None,
            overlapped,
            None,
        )
        if started:
            return True
        return k32.GetLastError() == ERROR_IO_PENDING

    def _publish_control_event(self, action: str) -> None:
        """Publish root-wide invalidation when event details are incomplete."""
        event = FileChangeEvent(path=str(self.directory), action=action, timestamp=time.time())
        if self.queue_events:
            with self._lock:
                self._event_queue.append(event)
        if self.callback:
            try:
                self.callback(event)
            except Exception as exc:
                logger.warning("Watcher callback error for %s: %s", action, exc)

    def _parse_notifications(self, raw_bytes: bytes, length: int) -> bool:
        """Validate the entire notification batch before publishing any paths."""
        offset = 0
        records: list[tuple[str, str]] = []
        try:
            if not 0 < length <= len(raw_bytes):
                raise ValueError("invalid batch length")
            while True:
                if offset + 12 > length:
                    raise ValueError("truncated header")
                next_offset, action, name_len = struct.unpack_from("<III", raw_bytes, offset)
                end = offset + 12 + name_len
                if action not in ACTION_NAMES or not name_len or name_len % 2 or end > length:
                    raise ValueError("invalid notification")
                rel_path = raw_bytes[offset + 12:end].decode("utf-16le")
                parts = rel_path.replace("\\", "/").split("/")
                if any(part in {"", ".", ".."} for part in parts) or ":" in rel_path or "\0" in rel_path:
                    raise ValueError("invalid relative path")
                records.append((rel_path, ACTION_NAMES[action]))
                if not next_offset:
                    if length - end > 3:
                        raise ValueError("unexpected data after final notification")
                    break
                if next_offset % 4 or next_offset < 12 + name_len or offset + next_offset >= length:
                    raise ValueError("invalid next notification offset")
                offset += next_offset
        except (ValueError, UnicodeError, struct.error):
            self._publish_control_event("rescan_required")
            return False

        now = time.time()
        for rel_path, action_name in records:
            full_path = str(self.directory / rel_path)
            with self._lock:
                last_time = self._recent_events.get(full_path, 0.0)
                if self.debounce_seconds <= 0 or now - last_time >= self.debounce_seconds:
                    if self.debounce_seconds > 0:
                        self._recent_events[full_path] = now
                    evt = FileChangeEvent(path=full_path, action=action_name, timestamp=now)
                    if self.queue_events:
                        self._event_queue.append(evt)
                    if self.callback:
                        try:
                            self.callback(evt)
                        except Exception as e:
                            logger.warning("Watcher callback error: %s", e)
        return True

    def poll_events(self) -> List[FileChangeEvent]:
        """Drain queued filesystem events."""
        with self._lock:
            events = list(self._event_queue)
            self._event_queue.clear()
            return events

    def stop(self) -> None:
        """Stop watcher and release kernel handles."""
        self._stop_event.set()
        if sys.platform == "win32":
            k32 = ctypes.windll.kernel32
            if self._iocp_handle:
                # Wake up worker thread
                k32.PostQueuedCompletionStatus(self._iocp_handle, 0, 0, None)
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=1.0)
            if self._dir_handle:
                k32.CloseHandle(self._dir_handle)
                self._dir_handle = None
            if self._iocp_handle:
                k32.CloseHandle(self._iocp_handle)
                self._iocp_handle = None
