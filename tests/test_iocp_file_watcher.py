"""Unit tests for Windows Kernel IOCP File Watcher."""

import ctypes
import struct
import sys
import tempfile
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

            # Wait for kernel event propagation
            time.sleep(0.3)

            events = watcher.poll_events()
            all_events = captured_events + events
            assert len(all_events) > 0
            paths = [e.path for e in all_events]
            assert any("hello.py" in p for p in paths)

            # Modify file
            test_file.write_text("print('updated')\n", encoding="utf-8")
            time.sleep(0.3)

            events2 = watcher.poll_events()
            all_events2 = captured_events + events2
            assert len(all_events2) >= 2
        finally:
            watcher.stop()


def test_iocp_watcher_graceful_stop_without_start() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        watcher = IOCPFileWatcher(directory=tmp_dir)
        # Should not raise exception
        watcher.stop()
        events = watcher.poll_events()
        assert events == []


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

        def ReadDirectoryChangesW(self, *args):
            arms.append(args)
            return 1

        def GetLastError(self):
            return 0

        def GetQueuedCompletionStatus(self, _port, byte_count, _key, overlapped, _timeout):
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
