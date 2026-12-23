from collections import deque
from contextlib import contextmanager
import threading
from types import SimpleNamespace

from local_ai_hub import http_server


def test_rate_limit_records_admissions_in_lock_order(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(http_server, "time", SimpleNamespace(monotonic=lambda: clock.now))
    window = deque()
    first = True

    @contextmanager
    def lock():
        nonlocal first
        if first:
            first = False
            # A different request obtains the lock before the waiting request.
            window.append(2.0)
            clock.now = 2.25
        yield

    limiter = SimpleNamespace(
        _rate_lock=lock(),
        _rate_limit_requests=2,
        _rate_limit_window=1.0,
        _rate_window=window,
    )
    check = http_server.LocalAIHTTPServer.check_rate_limit

    assert check(limiter)
    assert list(window) == [2.0, 2.25]

    clock.now = 3.1
    limiter._rate_lock = lock()
    assert check(limiter)
    limiter._rate_lock = lock()
    assert not check(limiter)


def test_zero_configured_rate_limit_disables_request_throttle():
    limiter = SimpleNamespace(
        _rate_lock=threading.Lock(),
        _rate_limit_requests=600,
        _rate_limit_window=60.0,
        _rate_window=deque(),
    )

    http_server.LocalAIHTTPServer.configure_rate_limit(limiter, 0, 60.0)

    assert limiter._rate_limit_requests == 0
    assert all(http_server.LocalAIHTTPServer.check_rate_limit(limiter) for _ in range(5))
    assert list(limiter._rate_window) == []
