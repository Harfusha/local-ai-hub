import hashlib
import threading
import time

from local_ai_hub import app_status


def make_cached_status(light=True):
    app = app_status.AppStatusMixin()
    app.config = {}
    app._live_status_lock = threading.Lock()
    identity = hashlib.sha256(repr({}).encode()).hexdigest()
    key = f"{'light' if light else 'full'}:process:{identity}"
    app._live_status_cache = {key: (time.monotonic() - 10, {
        "hub_online": True, "scheduler": {"gpu_admission_state": "available"},
        "gpu_admission_state": "available", "dependency_status": {},
    })}
    lock = threading.Lock()
    lock.acquire()
    app._live_status_refresh_locks = {key: lock}
    return app, key, lock


def test_light_status_coalesces_with_publishing_refresh():
    app, key, lock = make_cached_status()
    waiting = threading.Event()

    class ObservedLock:
        def acquire(self, **kwargs):
            if kwargs.get("blocking") is False:
                waiting.set()
            return lock.acquire(**kwargs)

        def release(self):
            lock.release()

    app._live_status_refresh_locks[key] = ObservedLock()

    def publish():
        assert waiting.wait(1)
        with app._live_status_lock:
            app._live_status_cache[key] = (time.monotonic(), {
                "hub_online": True, "scheduler": {"gpu_admission_state": "available"},
                "gpu_admission_state": "available", "dependency_status": {},
            })
        lock.release()

    producer = threading.Thread(target=publish)
    producer.start()
    try:
        result = app._realtime_status(light=True)
    finally:
        producer.join(1)
    assert not producer.is_alive()
    assert result["snapshot_cached"] is True
    assert not result.get("snapshot_stale", False)
    assert result["gpu_admission_state"] == "available"


def test_light_status_keeps_expired_observations_stale_after_wait(monkeypatch):
    monkeypatch.setattr(app_status, "_LIGHT_STATUS_REFRESH_WAIT_SECONDS", 0.01)
    app, _, lock = make_cached_status()
    try:
        result = app._realtime_status(light=True)
    finally:
        lock.release()
    assert result["snapshot_stale"] is True
    assert result["status_age_ms"] >= 10000
    assert result["gpu_admission_state"] == "unknown"


def test_full_status_does_not_wait_for_refresh():
    app, key, lock = make_cached_status(light=False)

    class NonblockingOnly:
        def acquire(self, **kwargs):
            assert kwargs == {"blocking": False}
            return lock.acquire(**kwargs)

    app._live_status_refresh_locks[key] = NonblockingOnly()
    try:
        result = app._realtime_status(light=False)
    finally:
        lock.release()
    assert result["snapshot_stale"] is True
