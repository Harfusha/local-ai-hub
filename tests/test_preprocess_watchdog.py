"""Tests for PreprocessWatchdogDaemon debouncing and file change tracking."""

import os
import tempfile
import threading
import time

from src.local_ai_hub.preprocess_watchdog import (
    PreprocessWatchdogDaemon,
    _DebouncedEventHandler,
)


def test_iocp_fallback_coalesces_trailing_events_and_forwards_controls(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from src.local_ai_hub import iocp_file_watcher, preprocess_watchdog

    watchers = []
    changes = []
    delivered = threading.Event()

    class FakeWatcher:
        def __init__(self, **kwargs):
            self.options = kwargs
            watchers.append(self)

        def start(self):
            pass

        def stop(self):
            pass

    def callback(root, path, action):
        changes.append((path, action))
        if action == "modified":
            delivered.set()

    monkeypatch.setattr(preprocess_watchdog, "_WATCHDOG_AVAILABLE", False)
    monkeypatch.setattr(preprocess_watchdog.sys, "platform", "win32")
    monkeypatch.setattr(iocp_file_watcher, "IOCPFileWatcher", FakeWatcher)
    daemon = PreprocessWatchdogDaemon(callback=callback, debounce_window_s=0.1)
    assert daemon.start([str(tmp_path)])
    try:
        options = watchers[0].options
        assert options["debounce_ms"] == 0
        assert options["queue_events"] is False
        emit = options["callback"]
        emit(SimpleNamespace(path=str(tmp_path), action="rescan_required"))
        assert changes == [(".", "rescan_required")]
        path = str(tmp_path / "sample.py")
        emit(SimpleNamespace(path=path, action="modified"))
        emit(SimpleNamespace(path=path, action="modified"))
        assert delivered.wait(3)
        assert changes == [(".", "rescan_required"), ("sample.py", "modified")]
    finally:
        daemon.stop()


def test_cancelled_timer_cannot_dispatch_or_remove_newer_event(tmp_path):
    seen = []
    handler = _DebouncedEventHandler(str(tmp_path), lambda *args: seen.append(args))
    path = str(tmp_path / "sample.py")
    newer = threading.Timer(60, lambda: None)
    handler._pending_timers[path] = newer
    handler._dispatch_debounced(path, "sample.py", "deleted")
    assert handler._pending_timers[path] is newer
    assert seen == []
    handler.cancel_all()


def test_ignored_names_are_relative_to_workspace(tmp_path):
    root = tmp_path / ".local-ai-hub"
    root.mkdir()
    handler = _DebouncedEventHandler(str(root), lambda *_: None)
    assert not handler._is_ignored(str(root / "src" / "module.py"))
    assert handler._is_ignored(str(root / ".local-ai-hub" / "plans" / "plan.json"))
    assert handler._is_ignored(str(root / ".venv" / "module.py"))
    assert handler._is_ignored(str(tmp_path / "outside.py"))


def test_rename_reconciles_both_paths_and_filters_ignored_side(tmp_path):
    from types import SimpleNamespace

    root = tmp_path / ".local-ai-hub"
    root.mkdir()
    received = threading.Event()
    changes = []

    def callback(_root, relative, kind):
        changes.append((relative, kind))
        received.set()

    handler = _DebouncedEventHandler(str(root), callback, debounce_window_s=0.1)
    try:
        handler.on_moved(SimpleNamespace(src_path=str(root / "old.py"),
                                        dest_path=str(root / "new.py")))
        handler.on_moved(SimpleNamespace(src_path=str(root / ".venv" / "hidden.py"),
                                        dest_path=str(root / "visible.py")))
        assert received.wait(5)
        deadline = time.monotonic() + 5
        while len(changes) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert set(changes) == {("old.py", "deleted"), ("new.py", "created"), ("visible.py", "created")}
    finally:
        handler.cancel_all()


def test_native_watcher_delivers_source_changes_in_hub_workspace(tmp_path):
    root = tmp_path / ".local-ai-hub"
    (root / "src").mkdir(parents=True)
    (root / ".local-ai-hub").mkdir()
    received = threading.Event()
    changes = []

    def callback(_root, relative, kind):
        changes.append((relative, kind))
        if relative == os.path.join("src", "module.py"):
            received.set()

    watcher = PreprocessWatchdogDaemon(callback, debounce_window_s=0.1)
    if not watcher.start([str(root)]):
        import pytest
        pytest.skip("Filesystem watcher unavailable")
    try:
        (root / "src" / "module.py").write_text("value = 1\n", encoding="utf-8")
        (root / ".local-ai-hub" / "plan.json").write_text("{}", encoding="utf-8")
        assert received.wait(5), changes
    finally:
        watcher.stop()
    assert not any("plan.json" in path for path, _ in changes)


def test_iocp_fallback_uses_workspace_relative_exclusions(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import src.local_ai_hub.preprocess_watchdog as watchdog_module
    import src.local_ai_hub.iocp_file_watcher as iocp_module

    callbacks = []
    class FakeWatcher:
        def __init__(self, *, callback, **_kwargs):
            self.callback = callback
            callbacks.append(callback)
        def start(self):
            pass
        def stop(self):
            pass

    monkeypatch.setattr(watchdog_module, "_WATCHDOG_AVAILABLE", False)
    monkeypatch.setattr(watchdog_module, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(iocp_module, "IOCPFileWatcher", FakeWatcher)
    root = tmp_path / ".local-ai-hub"
    root.mkdir()
    seen = []
    delivered = threading.Event()
    def callback(*args):
        seen.append(args)
        delivered.set()
    watcher = PreprocessWatchdogDaemon(callback, debounce_window_s=0.01)
    try:
        assert watcher.start([str(root)])
        callbacks[0](SimpleNamespace(path=str(root / "src" / "module.py"), action="modified"))
        callbacks[0](SimpleNamespace(path=str(root / ".local-ai-hub" / "plan.json"), action="modified"))
        assert delivered.wait(3)
        assert seen == [(str(root), os.path.join("src", "module.py"), "modified")]
    finally:
        watcher.stop()


def test_directory_changes_are_forwarded_without_child_events(monkeypatch, tmp_path):
    from types import SimpleNamespace

    handler = _DebouncedEventHandler(str(tmp_path), lambda *_: None)
    changes = []
    monkeypatch.setattr(handler, "_handle_event", lambda path, action: changes.append((path, action)))
    source = str(tmp_path / "old")
    dest = str(tmp_path / "new")
    event = SimpleNamespace(is_directory=True, src_path=source, dest_path=dest)
    handler.on_created(event)
    handler.on_deleted(event)
    handler.on_moved(event)
    handler.on_modified(event)
    assert changes == [(source, "created"), (source, "deleted"),
                       (source, "deleted"), (dest, "created")]


def test_debounced_event_handler_coalescing(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from src.local_ai_hub import preprocess_watchdog

    dispatched = []
    timers = []
    current = [None]

    class FakeTimer:
        def __init__(self, interval, function, args):
            self.function = function
            self.args = args
            self.cancelled = False

        def start(self):
            timers.append(self)

        def cancel(self):
            self.cancelled = True

    # Drive timer callbacks explicitly so CPU scheduling cannot split the burst
    # or delay delivery past a fixed sleep.
    monkeypatch.setattr(preprocess_watchdog, "threading", SimpleNamespace(
        Lock=threading.Lock, Timer=FakeTimer, current_thread=lambda: current[0],
    ))
    handler = _DebouncedEventHandler(
        root=str(tmp_path), callback=lambda root, path, kind: dispatched.append((path, kind)),
        debounce_window_s=0.1,
    )
    event = SimpleNamespace(is_directory=False, src_path=str(tmp_path / "main.py"))
    for _ in range(5):
        handler.on_modified(event)

    assert handler.events_received == 5
    assert handler.events_debounced == 4
    assert all(timer.cancelled for timer in timers[:-1])
    for timer in timers:
        current[0] = timer
        timer.function(*timer.args)
    assert dispatched == [("main.py", "modified")]
    assert handler.callbacks_dispatched == 1


def test_watchdog_daemon_lifecycle():
    with tempfile.TemporaryDirectory() as tmpdir:
        daemon = PreprocessWatchdogDaemon(debounce_window_s=0.1)
        started = daemon.start([tmpdir])
        assert started is True

        stats = daemon.stats()
        assert stats.running is True
        assert len(stats.watched_roots) == 1

        daemon.stop()
        stats_after = daemon.stats()
        assert stats_after.running is False
