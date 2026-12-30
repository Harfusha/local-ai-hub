"""Unit tests for Windows Kernel IOCP File Watcher."""

import ctypes
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from local_ai_hub.iocp_file_watcher import FileChangeEvent, IOCPFileWatcher


@pytest.mark.skipif(sys.platform != "win32", reason="Windows IOCP tests require win32 platform")
def test_iocp_watcher_live_file_events() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        watch_path = Path(tmp_dir)
        captured_events: list[FileChangeEvent] = []

        def _on_event(evt: FileChangeEvent):
            captured_events.append(evt)

        watcher = IOCPFileWatcher(
            directory=watch_path,
            recursive=True,
            debounce_ms=50.0,
            callback=_on_event,
        )
        watcher.start()

        try:
            # Create a file
            test_file = watch_path / "hello.py"
            test_file.write_text("print('hello')\n", encoding="utf-8")

            deadline = time.monotonic() + 5
            while not any(e.path == str(test_file) for e in captured_events) and time.monotonic() < deadline:
                time.sleep(0.02)
            assert any(e.path == str(test_file) for e in captured_events)

            # Wait past the configured debounce and require a new notification.
            time.sleep(0.06)
            captured_events.clear()
            test_file.write_text("print('updated')\n", encoding="utf-8")
            deadline = time.monotonic() + 5
            while not any(e.path == str(test_file) and e.action == "modified" for e in captured_events) and time.monotonic() < deadline:
                time.sleep(0.02)
            assert any(e.path == str(test_file) and e.action == "modified" for e in captured_events)
        finally:
            watcher.stop()


def test_iocp_watcher_graceful_stop_without_start() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        watcher = IOCPFileWatcher(directory=tmp_dir)
        # Should not raise exception
        watcher.stop()
        events = watcher.poll_events()
        assert events == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows IOCP tests require win32 platform")
def test_iocp_watcher_restarts_after_cancelled_read(tmp_path):
    watcher = IOCPFileWatcher(directory=tmp_path)
    for _ in range(3):
        watcher.start()
        with pytest.raises(RuntimeError, match="already running"):
            watcher.start()
        watcher.stop()
        assert not watcher._thread.is_alive()
        assert watcher._dir_handle is None
        assert watcher._iocp_handle is None
        assert watcher._read_buffer is None


def test_callback_only_watcher_does_not_accumulate_events_or_paths(tmp_path):
    received = []
    watcher = IOCPFileWatcher(
        directory=tmp_path, callback=received.append, debounce_ms=0, queue_events=False,
    )
    name = "sample.json".encode("utf-16le")
    notification = struct.pack("<III", 0, 3, len(name)) + name
    watcher._parse_notifications(notification, len(notification))
    watcher._parse_notifications(notification, len(notification))
    watcher._publish_control_event("watcher_error")
    assert [event.action for event in received] == ["modified", "modified", "watcher_error"]
    assert watcher.poll_events() == []
    assert watcher._recent_events == {}


def test_debounce_preserves_different_actions_for_same_path(tmp_path):
    watcher = IOCPFileWatcher(directory=tmp_path, debounce_ms=5000)
    name = "sample.py".encode("utf-16le")
    for action in (1, 3, 3):
        notification = struct.pack("<III", 0, action, len(name)) + name
        assert watcher._parse_notifications(notification, len(notification))
    assert [event.action for event in watcher.poll_events()] == ["created", "modified", "modified"]


def test_debounce_preserves_recreation_after_delete(tmp_path):
    watcher = IOCPFileWatcher(directory=tmp_path, debounce_ms=5000)
    name = "sample.py".encode("utf-16le")
    for action in (1, 2, 1):
        notification = struct.pack("<III", 0, action, len(name)) + name
        assert watcher._parse_notifications(notification, len(notification))
    assert [event.action for event in watcher.poll_events()] == ["created", "deleted", "created"]


def test_debounce_cache_is_bounded(monkeypatch, tmp_path):
    monkeypatch.setattr("local_ai_hub.iocp_file_watcher.MAX_DEBOUNCE_ENTRIES", 2)
    watcher = IOCPFileWatcher(directory=tmp_path, debounce_ms=5000)
    for path in ("a", "b", "c"):
        name = path.encode("utf-16le")
        batch = struct.pack("<III", 0, 3, len(name)) + name
        assert watcher._parse_notifications(batch, len(batch))
    assert len(watcher._recent_events) == 2
    assert len(watcher.poll_events()) == 3


def test_callback_can_drain_queue_without_deadlock(tmp_path):
    received = []
    watcher = IOCPFileWatcher(directory=tmp_path, callback=lambda event: received.extend(watcher.poll_events()))
    name = "sample.py".encode("utf-16le")
    batch = struct.pack("<III", 0, 3, len(name)) + name
    worker = threading.Thread(target=watcher._parse_notifications, args=(batch, len(batch)), daemon=True)
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert [event.action for event in received] == ["modified"]


@pytest.mark.parametrize("batch", [
    b"short",
    struct.pack("<III", 0, 3, 8) + b"x",
    struct.pack("<III", 0, 3, 2) + b"\x00\xd8",
    struct.pack("<III", 0, 99, 2) + "x".encode("utf-16le"),
    struct.pack("<III", 1, 3, 2) + "x".encode("utf-16le"),
    struct.pack("<III", 0, 3, 4) + "..".encode("utf-16le"),
    struct.pack("<III", 0, 3, 2) + "x".encode("utf-16le") + b"hidden record",
    struct.pack("<III", 16, 3, 2) + "x".encode("utf-16le") + b"\0\0" + b"bad",
])
def test_malformed_notification_batch_invalidates_without_partial_delivery(tmp_path, batch):
    received = []
    watcher = IOCPFileWatcher(directory=tmp_path, callback=received.append)
    assert watcher._parse_notifications(batch, len(batch)) is False
    assert [event.action for event in received] == ["rescan_required"]
    assert watcher.poll_events() == received


@pytest.mark.parametrize(
    ("first_result", "first_count", "invalidation_action"),
    [(1, 0, "rescan_required"), (0, 0, "watcher_error"), (1, 3, "rescan_required")],
)
def test_iocp_watcher_lost_completion_invalidates_root_rearms_and_delivers_later_event(
    monkeypatch, tmp_path, first_result, first_count, invalidation_action,
):
    callback_events = []
    watcher = IOCPFileWatcher(directory=tmp_path, callback=callback_events.append)
    watcher._dir_handle = 11
    watcher._iocp_handle = 12
    arms = []
    name = "later.txt".encode("utf-16le")
    notification = struct.pack("<III", 0, 1, len(name)) + name

    class FakeKernel32:
        calls = 0
        cancelled = False

        def CancelIoEx(self, *_args):
            self.cancelled = True
            return 1

        def GetOverlappedResult(self, *_args):
            return 0

        def CloseHandle(self, *_args):
            return 1

        def ReadDirectoryChangesW(self, *args):
            arms.append(args)
            return 1

        def GetLastError(self):
            return 0

        def GetQueuedCompletionStatus(self, _port, byte_count, _key, overlapped, _timeout):
            if self.cancelled:
                ctypes.cast(overlapped, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p(1)
                return 0
            self.calls += 1
            if self.calls == 1:
                result, count, pending = first_result, first_count, 1
            elif self.calls == 2:
                result, count, pending = 1, len(notification), 1
            else:
                watcher._stop_event.set()
                result, count, pending = 0, 0, 0

            ctypes.cast(byte_count, ctypes.POINTER(ctypes.c_ulong))[0] = count
            ctypes.cast(overlapped, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p(pending)
            if self.calls == 1 and first_count:
                ctypes.memmove(arms[-1][1], b"bad", first_count)
            if self.calls == 2:
                # The worker reads from its active buffer after this completion.
                args = arms[-1]
                ctypes.memmove(args[1], notification, len(notification))
            return result

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=FakeKernel32()), raising=False)

    watcher._worker_loop()

    events = watcher.poll_events()
    assert len(arms) == 3
    expected_actions = [invalidation_action]
    expected_actions.append("watcher_rearmed")
    expected_actions.append("created")
    assert [event.action for event in events] == expected_actions
    assert events[0].path == str(tmp_path.resolve())
    assert events[-1].path.endswith("later.txt")
    assert callback_events == events


def test_iocp_rearms_before_callback_and_preserves_completed_buffer(tmp_path):
    arms = []
    observed = []
    name = "source.py".encode("utf-16le")
    notification = struct.pack("<III", 0, 3, len(name)) + name

    def callback(event):
        observed.append((event.action, event.path, len(arms)))

    watcher = IOCPFileWatcher(directory=tmp_path, callback=callback)

    class Kernel:
        calls = 0

        def ReadDirectoryChangesW(self, *args):
            arms.append(args)
            # A newly armed read may overwrite the previous buffer immediately.
            if len(arms) == 2:
                ctypes.memset(args[1], 0, len(notification))
            return 1

        def GetQueuedCompletionStatus(self, _port, count, _key, overlapped, _timeout):
            self.calls += 1
            if self.calls == 1:
                ctypes.memmove(arms[-1][1], notification, len(notification))
                ctypes.cast(count, ctypes.POINTER(ctypes.c_ulong))[0] = len(notification)
                ctypes.cast(overlapped, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p(1)
            else:
                watcher._stop_event.set()
            return 1

    watcher._kernel32 = Kernel()
    watcher._worker_loop_body()
    assert observed == [("modified", str(tmp_path / "source.py"), 2)]


def test_iocp_dequeue_failure_does_not_rearm_pending_overlapped(monkeypatch, tmp_path):
    events = []
    watcher = IOCPFileWatcher(directory=tmp_path, callback=events.append)
    arms = []
    cleanup_pending = []

    class BrokenDequeue:
        def ReadDirectoryChangesW(self, *args):
            arms.append(args)
            if len(arms) > 1:
                raise AssertionError("pending OVERLAPPED was re-armed")
            return 1

        def GetQueuedCompletionStatus(self, *_args):
            # Failure with no dequeued OVERLAPPED leaves the read pending.
            return 0

        def GetLastError(self):
            return 6  # ERROR_INVALID_HANDLE, distinct from WAIT_TIMEOUT

    watcher._kernel32 = BrokenDequeue()
    monkeypatch.setattr(watcher, "_close_handles", lambda: cleanup_pending.append(watcher._pending_read))
    watcher._worker_loop()
    assert len(arms) == 1
    assert cleanup_pending == [True]
    assert [event.action for event in events] == ["watcher_error"]


def test_iocp_watcher_unexpected_worker_exit_publishes_fail_closed_event(monkeypatch, tmp_path):
    callback_events = []
    watcher = IOCPFileWatcher(directory=tmp_path, callback=callback_events.append)

    class BrokenKernel32:
        def ReadDirectoryChangesW(self, *_args):
            raise OSError("synthetic completion port failure")

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=BrokenKernel32()), raising=False)

    watcher._worker_loop()

    events = watcher.poll_events()
    assert [event.action for event in events] == ["watcher_error"]
    assert events[0].path == str(tmp_path.resolve())
    assert callback_events == events
