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
from typing import Any, Callable, List, Optional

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
MAX_DEBOUNCE_ENTRIES = 65536
ERROR_IO_PENDING = 997
WAIT_TIMEOUT = 258


def _windows_kernel32() -> Any:
    if sys.platform != "win32":
        raise OSError("IOCP requires Windows")
    return ctypes.windll.kernel32


def _configure_kernel32(k32: Any) -> None:
    """Use pointer-sized Windows handles and completion keys on 64-bit hosts."""
    from ctypes import wintypes

    handle = wintypes.HANDLE
    ptr = ctypes.c_void_p
    dword = wintypes.DWORD
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, dword, dword, ptr, dword, dword, handle]
    k32.CreateFileW.restype = handle
    k32.CreateIoCompletionPort.argtypes = [handle, handle, ctypes.c_size_t, dword]
    k32.CreateIoCompletionPort.restype = handle
    k32.GetQueuedCompletionStatus.argtypes = [handle, ptr, ptr, ptr, dword]
    k32.ReadDirectoryChangesW.argtypes = [handle, ptr, dword, wintypes.BOOL, dword, ptr, ptr, ptr]
    k32.PostQueuedCompletionStatus.argtypes = [handle, dword, ctypes.c_size_t, ptr]
    k32.CancelIoEx.argtypes = [handle, ptr]
    k32.CloseHandle.argtypes = [handle]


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
        self._dir_handle: int | None = None
        self._iocp_handle: int | None = None
        self._recent_events: collections.OrderedDict[tuple[str, str], float] = collections.OrderedDict()
        self._event_queue: collections.deque[FileChangeEvent] = collections.deque()
        self._lock = threading.Lock()
        self._pending_read = False
        self._read_buffer: ctypes.Array[ctypes.c_char] | None = None
        self._overlapped: ctypes.Array[ctypes.c_char] | None = None
        self._kernel32: Any = None

    def start(self) -> None:
        """Start IOCP file watcher in background thread."""
        if self._thread and self._thread.is_alive():
            raise RuntimeError("IOCP watcher is already running")
        if sys.platform != "win32":
            logger.info("IOCP file watcher only supported on Windows; running mock loop")
            return

        # Keep function signatures private to this watcher. Other modules may
        # use the shared ctypes.windll kernel32 with different bindings.
        k32 = self._kernel32 = ctypes.WinDLL("kernel32")
        _configure_kernel32(k32)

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

        if self._dir_handle in (None, -1, 0, ctypes.c_void_p(-1).value):
            raise OSError(f"Failed to open directory handle for {self.directory} (err={k32.GetLastError()})")

        # 2. Create Completion Port
        self._iocp_handle = k32.CreateIoCompletionPort(
            self._dir_handle,
            None,
            1,
            0,
        )
        if not self._iocp_handle:
            k32.CloseHandle(self._dir_handle)
            self._dir_handle = None
            raise OSError(f"Failed to create completion port for {self.directory}")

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
        finally:
            self._close_handles()

    def _worker_loop_body(self) -> None:
        """Run completion handling; the public thread target fails closed."""
        k32 = self._kernel32 or _windows_kernel32()

        buffer = ctypes.create_string_buffer(BUFFER_SIZE)
        overlapped = ctypes.c_buffer(32)  # OVERLAPPED struct
        self._read_buffer, self._overlapped = buffer, overlapped

        armed = self._arm_read(k32, buffer, overlapped)
        self._pending_read = armed
        recovery_pending = not armed
        if not armed:
            self._publish_control_event("watcher_error")
        elif self.notify_initial_arm:
            # The worker may start after start() returns. Trust cached scans
            # only once the first directory read is armed.
            self._publish_control_event("watcher_rearmed")

        while not self._stop_event.is_set():
            num_bytes = ctypes.c_ulong(0)
            comp_key = ctypes.c_size_t(0)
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

            if p_overlapped.value:
                self._pending_read = False

            if self._stop_event.is_set():
                break

            if not p_overlapped.value:
                # Timeouts are normal. Retry an arm that failed so a transient
                # Windows error cannot leave the root unwatched indefinitely.
                if not res and completion_error != WAIT_TIMEOUT:
                    # No OVERLAPPED was dequeued. The previous read may still
                    # own its buffer, so never re-arm it here. Let the worker
                    # cancel/drain the pending read during handle cleanup.
                    self._publish_control_event("watcher_error")
                    return
                if not armed:
                    armed = self._arm_read(k32, buffer, overlapped)
                    self._pending_read = armed
                    if armed and recovery_pending:
                        self._publish_control_event("watcher_rearmed")
                        recovery_pending = False
                    if not armed:
                        self._stop_event.wait(0.15)
                continue

            # The next overlapped read may overwrite the buffer immediately.
            # Copy the completed bytes before rearming, then invoke callbacks
            # only after the new read is pending. Callbacks may perform DB I/O.
            completed_bytes = buffer.raw[:num_bytes.value] if res and num_bytes.value else b""
            armed = False
            self._pending_read = False
            if not self._stop_event.is_set():
                armed = self._arm_read(k32, buffer, overlapped)
                self._pending_read = armed

            # Deliver loss before a successful rearm notification so consumers
            # invalidate their cached snapshot before trusting the new watch.
            if not res:
                self._publish_control_event("watcher_error")
                recovery_pending = True
            elif num_bytes.value == 0:
                self._publish_control_event("rescan_required")
                recovery_pending = True
            elif not self._parse_notifications(completed_bytes, num_bytes.value):
                recovery_pending = True

            if not self._stop_event.is_set():
                if not armed:
                    self._publish_control_event("watcher_error")
                    recovery_pending = True
                elif recovery_pending:
                    self._publish_control_event("watcher_rearmed")
                    recovery_pending = False

    def _arm_read(self, k32: Any, buffer: ctypes.Array[ctypes.c_char], overlapped: ctypes.Array[ctypes.c_char]) -> bool:
        """Arm a directory read, accepting the normal overlapped-pending result."""
        started = k32.ReadDirectoryChangesW(
            self._dir_handle,
            buffer,
            BUFFER_SIZE,
            self.recursive,
            DEFAULT_FILTER,
            None,
            overlapped,
            None,
        )
        if started:
            return True
        return bool(k32.GetLastError() == ERROR_IO_PENDING)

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
                # A create followed by a write must reach consumers even inside
                # the debounce window, since the first scan may precede the write.
                event_key = (full_path, action_name)
                # A different action ends the previous debounce window for this
                # path, so delete/recreate sequences cannot lose the new create.
                for other_action in ACTION_NAMES.values():
                    if other_action != action_name:
                        self._recent_events.pop((full_path, other_action), None)
                while self._recent_events:
                    oldest = next(iter(self._recent_events.values()))
                    if now - oldest < self.debounce_seconds:
                        break
                    self._recent_events.popitem(last=False)
                last_time = self._recent_events.get(event_key, 0.0)
                # Repeated writes can arrive after a consumer rebuilt its cache.
                # Deliver every modification so that the later write invalidates it.
                if action_name == "modified" or self.debounce_seconds <= 0 or now - last_time >= self.debounce_seconds:
                    if self.debounce_seconds > 0:
                        self._recent_events[event_key] = now
                        self._recent_events.move_to_end(event_key)
                        if len(self._recent_events) > MAX_DEBOUNCE_ENTRIES:
                            self._recent_events.popitem(last=False)
                    evt = FileChangeEvent(path=full_path, action=action_name, timestamp=now)
                    if self.queue_events:
                        self._event_queue.append(evt)
                else:
                    continue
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
        """Signal the worker, which owns cancellation and handle cleanup."""
        self._stop_event.set()
        if sys.platform == "win32":
            k32 = self._kernel32 or _windows_kernel32()
            if self._iocp_handle:
                k32.PostQueuedCompletionStatus(self._iocp_handle, 0, 0, None)
            if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
                self._thread.join(timeout=1.0)
            if not self._thread or not self._thread.is_alive():
                self._close_handles()

    def _close_handles(self) -> None:
        if sys.platform != "win32":
            return
        k32 = self._kernel32 or _windows_kernel32()
        if self._dir_handle and self._pending_read and self._overlapped is not None:
            k32.CancelIoEx(self._dir_handle, self._overlapped)
            # IOCP completion must be dequeued before the OVERLAPPED storage
            # can be released. A posted wakeup may precede the cancellation.
            while True:
                transferred, key, completed = ctypes.c_ulong(), ctypes.c_size_t(), ctypes.c_void_p()
                k32.GetQueuedCompletionStatus(self._iocp_handle, ctypes.byref(transferred),
                                               ctypes.byref(key), ctypes.byref(completed), 150)
                if completed.value:
                    break
        self._pending_read = False
        if self._dir_handle:
            k32.CloseHandle(self._dir_handle)
            self._dir_handle = None
        if self._iocp_handle:
            k32.CloseHandle(self._iocp_handle)
            self._iocp_handle = None
        self._read_buffer = self._overlapped = None
