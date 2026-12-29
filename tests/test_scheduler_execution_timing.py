from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from local_ai_hub.scheduler import AffinityScheduler
from tests.scheduler_fixture_support import fresh_gpu_resource


def _scheduler(tmp_path, *, loaded=False, prepare=None, parallel=1):
    prepared = []

    def prepare_model(model, **_kwargs):
        prepared.append(model)
        if prepare is not None:
            prepare()
        else:
            time.sleep(0.01)
        return []

    runtime = SimpleNamespace(
        loaded_models=lambda: ["model"] if loaded else [],
        loaded_model_details=lambda **_kwargs: [{"name": "model", "context_length": 1_000_000}] if loaded else [],
        prepare_model=prepare_model, resource_status=fresh_gpu_resource,
    )
    scheduler = AffinityScheduler(runtime, {"server": {"state_dir": str(tmp_path)},
                                            "scheduler": {"max_parallel": parallel}})
    scheduler.model_policy.parallel_limit = lambda _model: parallel
    return scheduler, prepared


def test_fresh_dispatch_after_verified_idle_unload_resets_current_state(tmp_path):
    scheduler, prepared = _scheduler(tmp_path)
    scheduler.idle_timeout_seconds = 300
    scheduler.runtime.unload_model = lambda *_args, **_kwargs: True
    scheduler.runtime.loaded_model_inventory = lambda **_kwargs: {
        "complete": True, "backend_available": True, "errors": {}, "models": [],
    }
    try:
        def dispatch():
            scheduler.submit("model", source="foreground", execute=lambda: {"success": True}, wait_timeout=5)

        dispatch()
        with scheduler._cond:
            target = scheduler._claim_idle_unload(scheduler._last_model_activity + 301)
        assert target == "model"
        scheduler._perform_idle_unload(target)
        assert scheduler.status()["idle_unload_state"] == "verified_unloaded"
        dispatch()
        status = scheduler.status()
        assert prepared == ["model", "model"]
        assert status["active_model"] == "model"
        assert status["idle_unload_state"] == "not_requested"
        assert status["stats"]["idle_unloads"] == 1
        assert status["active_batch_dispatched"] == 1
        assert status["inflight"] == status["queued"] == 0
    finally:
        scheduler.close()


def test_embedding_admission_expired_before_enqueue():
    from local_ai_hub.scheduler import SchedulerAdmissionTimeoutError
    from local_ai_hub.service_repository import ServiceRepositoryMixin

    def submit(*args, **kwargs):
        raise SchedulerAdmissionTimeoutError("expired before enqueue")

    service = ServiceRepositoryMixin()
    service.config = {"models": {"embedding": "fixture", "embedding_backend": "ollama"}}
    service.scheduler = SimpleNamespace(submit=submit)
    result = service.embed(["text"], wait_timeout=0.1)
    assert result["error_code"] == "scheduler_admission_timeout"
    assert result["terminal"] and result["timed_out"] and not result["retryable"]
    assert result["request_not_sent"] and result["operation_not_started"]


def test_cancelled_submit_cannot_displace_pending_background_work(tmp_path):
    import pytest
    from local_ai_hub.scheduler import SchedulerCancelledError

    scheduler, _ = _scheduler(tmp_path, loaded=True)
    cancelled = threading.Event()
    cancelled.set()
    try:
        with scheduler._cond:
            scheduler.max_queue = 1
            queued = scheduler.enqueue("model", source="background", execute=lambda: {"success": True})
            with pytest.raises(SchedulerCancelledError) as caught:
                scheduler.submit("model", source="foreground", execute=lambda: {}, cancel_event=cancelled)
            assert caught.value.state == "pending" and caught.value.job.done.is_set()
            assert scheduler._pending == [queued]
            assert not queued.done.is_set()
            assert scheduler._stats["submitted"] == 1
    finally:
        scheduler.close()


def test_deadline_during_admission_cannot_displace_pending_work(tmp_path, monkeypatch):
    import pytest
    from local_ai_hub.scheduler import SchedulerAdmissionTimeoutError

    scheduler, _ = _scheduler(tmp_path, loaded=True)
    try:
        with scheduler._cond:
            scheduler.max_queue = 1
            queued = scheduler.enqueue("model", source="background", execute=lambda: {"success": True})
            def slow_admission(**kwargs):
                time.sleep(0.03)
                return {"state": "admitted"}

            monkeypatch.setattr(scheduler, "_admission", slow_admission)
            with pytest.raises(SchedulerAdmissionTimeoutError):
                scheduler.submit("model", source="foreground", execute=lambda: {}, wait_timeout=0.01)
            assert scheduler._pending == [queued]
            assert not queued.done.is_set()
    finally:
        scheduler.close()


def test_cancel_during_probe_stops_only_that_waiter(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import pytest
    from local_ai_hub import vram_balancer
    from local_ai_hub.scheduler import SchedulerCancelledError

    scheduler, _ = _scheduler(tmp_path)
    started, release, cancelled = threading.Event(), threading.Event(), threading.Event()

    def probe():
        started.set()
        assert release.wait(3)
        return {"available": True, "vendor": "nvidia", "vram_total_mb": 8192,
                "vram_used_mb": 1024, "vram_available_mb": 7168, "timestamp": time.time()}

    monkeypatch.setattr(vram_balancer, "get_gpu_telemetry", probe)
    monkeypatch.setattr(vram_balancer, "get_host_resource_telemetry", lambda: {})
    balancer = vram_balancer.VRAMBalancer()
    scheduler.runtime.vram_balancer = balancer
    scheduler.runtime.resource_status = balancer.status
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(scheduler.submit, "model", source="foreground",
                                 execute=lambda: {}, cancel_event=cancelled, wait_timeout=2)
            try:
                assert started.wait(1)
                cancelled.set()
                with pytest.raises(SchedulerCancelledError):
                    future.result(timeout=0.8)
                assert scheduler._stats["submitted"] == 0
                assert balancer.status()["telemetry_sampling"] is True
            finally:
                release.set()
            with balancer._condition:
                assert balancer._condition.wait_for(lambda: not balancer._sampling, timeout=1)
            assert balancer.status()["vram_available_mb"] == 7168
    finally:
        scheduler.close()


def test_live_dispatch_uses_existing_priority_selector_instead_of_queue_insertion_order(tmp_path):
    scheduler, _ = _scheduler(tmp_path, loaded=True)
    entered, release = threading.Event(), threading.Event()
    order = []

    def occupied():
        entered.set()
        assert release.wait(3)
        return {"success": True}

    def execute(name):
        order.append(name)
        return {"success": True}

    try:
        first = scheduler.enqueue("model", source="test", execute=occupied, background=False)
        assert entered.wait(2)
        low = scheduler.enqueue("model", source="test", execute=lambda: execute("low"), priority=1, background=False)
        high = scheduler.enqueue("model", source="test", execute=lambda: execute("high"), priority=8, background=False)
        release.set()
        assert first.done.wait(3) and low.done.wait(3) and high.done.wait(3)
        assert order == ["high", "low"]
    finally:
        release.set()
        scheduler.close()


def test_queue_deadline_does_not_limit_running_work(tmp_path):
    import pytest
    from local_ai_hub.scheduler import SchedulerTimeoutError

    scheduler, _ = _scheduler(tmp_path, loaded=True)
    entered, release = threading.Event(), threading.Event()
    ran = []

    def occupied():
        entered.set()
        assert release.wait(3)
        return {"success": True}

    try:
        first = scheduler.enqueue("model", source="test", execute=occupied, background=False)
        assert entered.wait(2)
        with pytest.raises(SchedulerTimeoutError) as error:
            scheduler.submit("model", source="test", execute=lambda: ran.append(True),
                             wait_timeout=2, queue_timeout_seconds=0.1)
        assert error.value.state == "pending" and error.value.retryable
        assert not ran
        release.set()
        assert first.done.wait(2)

        def running():
            time.sleep(0.25)
            return {"success": True}

        result = scheduler.submit("model", source="test", execute=running,
                                  wait_timeout=2, queue_timeout_seconds=0.15)
        assert result["success"] is True
    finally:
        release.set()
        scheduler.close()
