import threading
import pytest
from types import SimpleNamespace

from local_ai_hub.scheduler import AffinityScheduler


@pytest.mark.parametrize("background", [False, True])
def test_sample_wait_does_not_hold_queue_lock(background):
    started = threading.Event()
    release = threading.Event()
    errors = []

    class Balancer:
        def status(self, force=False, *, max_wait_seconds=None):
            if force:
                started.set()
                assert release.wait(3)
                return {"available": True}
            return {"telemetry_error": "sample_pending"}

    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler.runtime = SimpleNamespace(vram_balancer=Balancer())
    scheduler.config = {}
    scheduler.default_caller_wait_timeout = 5
    scheduler.max_caller_wait_timeout = 5
    scheduler._cpu_route_memory_estimate = lambda *a, **kw: None

    def stop_after_sampling(*args, **kwargs):
        raise RuntimeError("queue reached")

    scheduler._queue_job_locked = stop_after_sampling

    def submit():
        try:
            scheduler.submit("fixture", source="test", execute=lambda: {}, background=background)
        except RuntimeError as error:
            errors.append(str(error))

    worker = threading.Thread(target=submit)
    worker.start()
    try:
        assert started.wait(3)
        acquired = scheduler._cond.acquire(timeout=0.5)
        if acquired:
            scheduler._cond.release()
        assert acquired
    finally:
        release.set()
        worker.join(timeout=3)
    assert not worker.is_alive()
    assert errors == ["queue reached"]


def test_cpu_sample_respects_deadline_and_cancellation(monkeypatch):
    import time
    import local_ai_hub.scheduler as scheduler_module

    scheduler = object.__new__(AffinityScheduler)
    scheduler._cpu_sample_previous = (1, 2, 3)
    calls = []
    scheduler._cpu_resource_status = lambda: calls.append("sample") or {}
    sleeps = []
    stop = threading.Event()

    def sleep_and_cancel(seconds):
        sleeps.append(seconds)
        stop.set()

    monkeypatch.setattr(scheduler_module.time, "sleep", sleep_and_cancel)
    assert scheduler.prime_cpu_resource_status(deadline=time.monotonic() + 0.01) == {}
    assert not sleeps
    assert scheduler.prime_cpu_resource_status(should_stop=stop.is_set) == {}
    assert len(sleeps) == 1
    assert len(calls) == 2


def test_missing_cpu_counters_do_not_wait(monkeypatch):
    import local_ai_hub.scheduler as scheduler_module

    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(cpu_resource_status=lambda: {"available": False})
    monkeypatch.setattr(scheduler_module.time, "sleep", lambda _: (_ for _ in ()).throw(AssertionError("waited")))
    assert scheduler.prime_cpu_resource_status() == {"available": False}

    scheduler.runtime = SimpleNamespace()
    scheduler._cpu_sample_lock = threading.Lock()
    scheduler._cpu_sample_previous = (1, 2, 3)
    scheduler._cpu_sample_usage = (1, 50)
    monkeypatch.setattr(scheduler_module, "_cpu_time_counters", lambda: None)
    assert scheduler.prime_cpu_resource_status() == {}
    assert scheduler._cpu_sample_previous is None
    assert scheduler._cpu_sample_usage is None


def test_explicit_pending_cpu_provider_can_be_sampled(monkeypatch):
    import local_ai_hub.scheduler as scheduler_module

    scheduler = object.__new__(AffinityScheduler)
    readings = iter([{"telemetry_error": "sample_pending"}, {"available": True}])
    scheduler.runtime = SimpleNamespace(cpu_resource_status=lambda: next(readings))
    clock = [0.0]
    monkeypatch.setattr(scheduler_module, "time", SimpleNamespace(
        monotonic=lambda: clock[0], sleep=lambda duration: clock.__setitem__(0, clock[0] + duration)))
    assert scheduler.prime_cpu_resource_status(deadline=1.0) == {"available": True}
    assert clock[0] == 0.15
