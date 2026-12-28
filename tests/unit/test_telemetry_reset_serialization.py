from concurrent.futures import ThreadPoolExecutor
from threading import Event

from local_ai_hub.telemetry import TelemetryStore


def test_reset_serializes_concurrent_enqueue(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path, enabled=False)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store._init_db_with_recovery()
    store.enabled = True
    draining, resume, producer_started = Event(), Event(), Event()

    def flush_while_paused(timeout):
        draining.set()
        assert resume.wait(5)
        return True

    def enqueue():
        producer_started.set()
        return store._enqueue("test", {"index": 1})

    monkeypatch.setattr(store, "flush", flush_while_paused)
    with ThreadPoolExecutor(max_workers=2) as executor:
        reset = executor.submit(store.reset)
        try:
            assert draining.wait(5)
            acquired = store._reset_lock.acquire(blocking=False)
            if acquired:
                store._reset_lock.release()
            assert not acquired
            producer = executor.submit(enqueue)
            assert producer_started.wait(5)
            assert not producer.done()
        finally:
            resume.set()
        assert reset.result(timeout=5) is True
        assert producer.result(timeout=5) is True

    assert store._stats["queued"] == store._stats["accepted"] == 1
    assert store._queue.get_nowait() == ("test", {"index": 1})
    assert store._live_events
