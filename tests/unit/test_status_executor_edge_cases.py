from __future__ import annotations

import threading
import time

import pytest
from local_ai_hub.status_executor import StatusDependencyExecutor


def test_status_executor_invalid_max_workers_rejected():
    with pytest.raises(ValueError, match="max_workers must be positive"):
        StatusDependencyExecutor(max_workers=0, capacity=1)

    with pytest.raises(ValueError, match="max_workers must be positive"):
        StatusDependencyExecutor(max_workers=-1, capacity=1)


def test_status_executor_submit_non_callable_rejected_immediately():
    executor = StatusDependencyExecutor(max_workers=1, capacity=1)
    try:
        with pytest.raises(TypeError, match="callable"):
            executor.submit("not_callable")  # type: ignore[arg-type]

        # Ensure slot was not leaked by invalid submission
        future = executor.submit(lambda: 42)
        assert future.result(timeout=1.0) == 42
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_status_executor_properties_and_idempotent_shutdown():
    executor = StatusDependencyExecutor(max_workers=2, capacity=3)
    try:
        assert executor.capacity == 3
        assert executor.max_workers == 2
        assert executor.is_shutdown is False
        assert executor.pending_count == 0

        fut = executor.submit(lambda: 100)
        assert fut.result(timeout=1.0) == 100
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    assert executor.is_shutdown is True
    # Idempotent shutdown call should succeed without error
    executor.shutdown(wait=True, cancel_futures=True)


def test_status_executor_close_is_bounded_and_can_be_retried_after_worker_finishes():
    started = threading.Event()
    release = threading.Event()
    executor = StatusDependencyExecutor(max_workers=1, capacity=2)

    def blocked_probe():
        started.set()
        return release.wait(timeout=2.0)

    running = executor.submit(blocked_probe)
    queued = executor.submit(lambda: "should be cancelled")
    try:
        assert started.wait(timeout=1.0)
        before = time.monotonic()
        assert executor.close(timeout=0.05) is False
        elapsed = time.monotonic() - before

        assert elapsed < 0.5
        assert queued.cancelled()
        assert executor.is_shutdown is True

        release.set()
        assert running.result(timeout=1.0) is True
        assert executor.close(timeout=1.0) is True
    finally:
        release.set()
        executor.shutdown(wait=True, cancel_futures=True)


def test_status_executor_close_is_bounded_while_future_callbacks_block():
    # A Future may be complete before its callbacks return. In Hub status
    # scheduling, a cancellation callback takes the dependency-accounting lock.
    for cancel_queued in (True, False):
        probe_started = threading.Event()
        release_probe = threading.Event()
        callback_started = threading.Event()
        release_callback = threading.Event()
        close_returned = threading.Event()
        results = []
        executor = StatusDependencyExecutor(max_workers=1, capacity=2)

        def probe():
            probe_started.set()
            return release_probe.wait(timeout=3.0)

        def blocked_callback(_future):
            callback_started.set()
            release_callback.wait(timeout=3.0)

        def close_executor():
            results.append(executor.close(timeout=0.05))
            close_returned.set()

        running = executor.submit(probe)
        closer = threading.Thread(target=close_executor, daemon=True)
        try:
            assert probe_started.wait(timeout=1.0)
            future = executor.submit(lambda: None) if cancel_queued else running
            future.add_done_callback(blocked_callback)
            if not cancel_queued:
                release_probe.set()
                assert callback_started.wait(timeout=1.0)
            closer.start()
            assert callback_started.wait(timeout=1.0)
            assert close_returned.wait(timeout=0.5), "close exceeded its deadline in a Future callback"
            assert results == [False]
            assert executor.is_shutdown
        finally:
            release_callback.set()
            release_probe.set()
            if closer.ident is not None:
                closer.join(timeout=3.0)
            executor.shutdown(wait=True, cancel_futures=True)
        assert not closer.is_alive()
        assert executor.close(timeout=1.0) is True
