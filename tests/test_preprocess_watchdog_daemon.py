import pytest

from local_ai_hub import preprocess_watchdog


def test_running_daemon_adds_new_roots_on_later_start(tmp_path, monkeypatch):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    class Observer:
        def __init__(self):
            self.scheduled = []

        def schedule(self, handler, path, *, recursive):
            assert recursive
            watch = (handler, path)
            self.scheduled.append(watch)
            return watch

        def start(self):
            pass

        def stop(self):
            pass

        def join(self, timeout=None):
            pass

    observer = Observer()
    monkeypatch.setattr(preprocess_watchdog, "_WATCHDOG_AVAILABLE", True)
    monkeypatch.setattr(preprocess_watchdog, "Observer", lambda: observer)
    daemon = preprocess_watchdog.PreprocessWatchdogDaemon()
    try:
        assert daemon.start([str(first)])
        assert daemon.start([str(first), str(second)])
        assert set(daemon.stats().watched_roots) == {str(first), str(second)}
        assert len(observer.scheduled) == 2
    finally:
        daemon.stop()


@pytest.mark.parametrize("failure", ["schedule", "start"])
def test_failed_start_can_retry(tmp_path, monkeypatch, failure):
    root = tmp_path / "root"
    root.mkdir()
    observers = []
    should_fail = True

    class Observer:
        def __init__(self):
            self.scheduled = []
            self.started = False

        def schedule(self, handler, path, *, recursive):
            nonlocal should_fail
            assert recursive
            if failure == "schedule" and should_fail:
                should_fail = False
                raise RuntimeError("schedule failed")
            self.scheduled.append((handler, path))

        def start(self):
            nonlocal should_fail
            if failure == "start" and should_fail:
                should_fail = False
                raise RuntimeError("start failed")
            self.started = True

        def stop(self):
            pass

        def join(self, timeout=None):
            pass

    def create_observer():
        observer = Observer()
        observers.append(observer)
        return observer

    monkeypatch.setattr(preprocess_watchdog, "_WATCHDOG_AVAILABLE", True)
    monkeypatch.setattr(preprocess_watchdog, "Observer", create_observer)
    daemon = preprocess_watchdog.PreprocessWatchdogDaemon()
    try:
        with pytest.raises(RuntimeError):
            daemon.start([str(root)])
        assert not daemon.stats().running
        assert not daemon.stats().watched_roots

        assert daemon.start([str(root)])
        assert len(observers) == 2
        assert observers[-1].started
        assert daemon.stats().watched_roots == (str(root),)
    finally:
        daemon.stop()


def test_running_daemon_can_retry_new_root_after_schedule_failure(tmp_path, monkeypatch):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    attempts = []
    should_fail = True

    class Observer:
        def __init__(self):
            self.start_calls = 0

        def schedule(self, handler, path, *, recursive):
            nonlocal should_fail
            assert recursive
            attempts.append(path)
            if path == str(second) and should_fail:
                should_fail = False
                raise RuntimeError("schedule failed")
            return handler

        def start(self):
            self.start_calls += 1

        def stop(self):
            pass

        def join(self, timeout=None):
            pass

    observer = Observer()
    monkeypatch.setattr(preprocess_watchdog, "_WATCHDOG_AVAILABLE", True)
    monkeypatch.setattr(preprocess_watchdog, "Observer", lambda: observer)
    daemon = preprocess_watchdog.PreprocessWatchdogDaemon()
    try:
        assert daemon.start([str(first)])
        with pytest.raises(RuntimeError, match="schedule failed"):
            daemon.start([str(first), str(second)])

        assert daemon.stats().running
        assert daemon.stats().watched_roots == (str(first),)

        assert daemon.start([str(first), str(second)])
        assert daemon.stats().watched_roots == (str(first), str(second))
        assert attempts.count(str(second)) == 2
        assert observer.start_calls == 1
    finally:
        daemon.stop()
