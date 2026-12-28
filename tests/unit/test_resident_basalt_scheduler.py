from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from local_ai_hub.scheduler import AffinityScheduler, Job
from tests.scheduler_fixture_support import fresh_gpu_resource

MODEL = "basalt:fixture"


class Runtime:
    def __init__(self):
        self.operations = []
        self.inventory_reads = 0
        self.changed_after_read = False
        self.basalt = SimpleNamespace(supports=lambda model: model == MODEL, inventory=self.inventory,
            provider_for_model=lambda model: SimpleNamespace(supports=lambda key: key == MODEL,
                runtime=SimpleNamespace(resident_capacity_available=lambda context: context <= 32768)))

    def inventory(self):
        self.inventory_reads += 1
        identity = "other" if self.changed_after_read and self.inventory_reads > 1 else MODEL
        return {"complete": True, "models": [{"name": identity, "model": identity, "backend": "basalt-cuda",
                                                  "context_length": 32768, "status": "loaded",
                                                  "identity_verified": True, "digest": "a" * 64}]}

    def resource_status(self, **kwargs):
        return fresh_gpu_resource(host_ram_total_bytes=32*1024**3, host_ram_available_bytes=20*1024**3,
            host_ram_sample_timestamp=time.time(), host_commit_available_bytes=20*1024**3,
            host_commit_sample_timestamp=time.time(), host_commit_sample_state="available")

    def loaded_model_details(self, **kwargs):
        return []

    def loaded_models(self):
        return []

    def prepare_model(self, model, **kwargs):
        self.operations.append(("prepare", model))
        raise AssertionError("resident-only work must never prepare a model")

    def unload_model(self, model, **kwargs):
        self.operations.append(("unload", model))
        raise AssertionError("resident-only work must never unload a model")


@pytest.fixture
def scheduler():
    runtime=Runtime()
    manager=AffinityScheduler(runtime,{"models":{"general":MODEL}, "scheduler":{"idle_timeout_seconds":0,
        "max_parallel":1}, "preprocessing":{"idle_grace_seconds":0,"model_switch_idle_seconds":0}})
    with manager._cond:
        manager._active_model=MODEL
        manager._active_task_strategy="smart"
        manager._verified_resident_model=MODEL
    try:
        yield manager, runtime
    finally:
        manager.close()


def test_resident_native_background_uses_existing_model_without_prepare_or_unload(scheduler):
    manager,runtime=scheduler
    result=manager.submit_resident_basalt(MODEL,source="preprocess:warm",context_tokens=4096,
                                           wait_timeout=2,execute=lambda:{"success":True,"response":"card"})
    assert result["success"] is True, result
    assert result["_lah_scheduler_background"] is True
    assert runtime.inventory_reads >= 2 and runtime.operations == []


def test_changed_native_identity_is_unstarted_before_execute(scheduler):
    manager,runtime=scheduler
    runtime.changed_after_read=True
    result=manager.submit_resident_basalt(MODEL,source="preprocess:warm",context_tokens=4096,
        wait_timeout=2,execute=lambda:pytest.fail("unknown owner cannot receive prompt"))
    assert result["error_code"] == "resident_basalt_unavailable" and result["operation_not_started"] and result["request_not_sent"]
    assert runtime.operations == [] and not manager._internal_gpu_uncertain


def test_foreground_arrival_prunes_resident_background_before_any_switch(scheduler):
    manager,runtime=scheduler
    manager.background_idle_grace=60
    manager._last_foreground_activity=time.monotonic()
    results=[]
    thread=threading.Thread(target=lambda:results.append(manager.submit_resident_basalt(MODEL,source="preprocess:warm",
        context_tokens=4096,wait_timeout=2,execute=lambda:pytest.fail("foreground must win"))))
    thread.start()
    deadline=time.monotonic()+1
    while time.monotonic()<deadline:
        with manager._cond:
            if manager._pending:
                foreign=Job(id=999,model="foreground",source="user",priority=9,execute=lambda:{"success":True})
                manager._pending.append(foreign)
                eligible=manager._eligible_jobs(time.monotonic())
                assert eligible == [foreign]
                manager._pending.remove(foreign)
                break
        time.sleep(.005)
    thread.join(3)
    assert results and results[0]["operation_not_started"] and results[0]["error_code"] == "resident_basalt_unavailable"
    assert runtime.operations == []


def test_dedicated_background_lease_is_not_displaced(scheduler):
    manager,runtime=scheduler
    with manager._cond:
        manager._background_gpu_lease=True
    try:
        result=manager.submit_resident_basalt(MODEL,source="preprocess:warm",context_tokens=4096,wait_timeout=2,
            execute=lambda:pytest.fail("must preserve dedicated background lease"))
        assert result["operation_not_started"] and manager._background_gpu_lease is True
        assert runtime.operations == []
    finally:
        with manager._cond:
            manager._background_gpu_lease=False


def test_foreground_arrives_during_native_context_recheck(scheduler):
    manager,runtime=scheduler
    entered=threading.Event(); release=threading.Event()
    original=runtime.basalt.inventory
    def inventory():
        result=original()
        if runtime.inventory_reads > 1:
            entered.set()
            assert release.wait(2)
        return result
    runtime.basalt.inventory=inventory
    results=[]
    thread=threading.Thread(target=lambda:results.append(manager.submit_resident_basalt(MODEL,source="preprocess:warm",
        context_tokens=4096,wait_timeout=4,execute=lambda:pytest.fail("foreground arrived before execute"))))
    thread.start()
    assert entered.wait(2)
    foreign=Job(id=999,model="foreground",source="user",priority=9,execute=lambda:{"success":True})
    # Hold the queued foreground until the warm worker has returned. No actual
    # foreground dispatch is needed to reproduce this pre-start race.
    foreign.capacity_retry_at=time.monotonic()+10
    with manager._cond:
        manager._pending.append(foreign)
    release.set(); thread.join(4)
    with manager._cond:
        manager._pending.remove(foreign)
    assert results and results[0]["operation_not_started"] and results[0]["request_not_sent"]
    assert runtime.operations == [] and not manager._internal_gpu_uncertain


def test_cancelled_resident_job_never_executes(scheduler):
    from local_ai_hub.scheduler import SchedulerCancelledError
    manager,runtime=scheduler
    stop=threading.Event(); stop.set()
    with pytest.raises(SchedulerCancelledError) as caught:
        manager.submit_resident_basalt(MODEL,source="preprocess:warm",context_tokens=4096,
            wait_timeout=2,cancel_event=stop,execute=lambda:pytest.fail("cancelled call"))
    assert caught.value.state == "pending"
    assert runtime.operations == [] and not manager._internal_gpu_uncertain


@pytest.mark.parametrize("field,value,reason", [
    ("_active_model", "other", "active_model_mismatch"),
    ("_active_execution_resource", {}, "cpu_execution_active"),
    ("_switching", True, "model_switching"),
    ("_background_gpu_lease", True, "dedicated_background_lease"),
    ("_foreground_preempting", True, "foreground_preempting"),
    ("_inflight", 1, "inflight_work"),
])
def test_resident_context_hint_reports_exact_unavailable_reason(scheduler, field, value, reason):
    manager, runtime = scheduler
    with manager._cond:
        original = getattr(manager, field)
        setattr(manager, field, value)
        try:
            assert manager.resident_basalt_context_hint(MODEL) is None
            record = manager._resident_basalt_last_hint
            assert record["reason"] == reason and record["eligible"] is False
            assert record["context_tokens"] is None and runtime.inventory_reads == 0
        finally:
            setattr(manager, field, original)
    assert manager.resident_basalt_context_hint(MODEL) == 32768
    assert manager.status()["resident_basalt_last_hint"]["reason"] == "resident_available"


def test_resident_hint_reports_native_inventory_or_ownership_without_prompt(scheduler, monkeypatch):
    manager, runtime = scheduler
    runtime.basalt.inventory = lambda: {"complete": False, "models": [], "error": "private detail"}
    assert manager.resident_basalt_context_hint(MODEL) is None
    assert manager._resident_basalt_last_hint["reason"] == "native_resident_inventory_unavailable"
    assert "private detail" not in str(manager._resident_basalt_last_hint)
    monkeypatch.setattr(manager, "_external_gpu_reserved", lambda: True)
    assert manager.resident_basalt_context_hint(MODEL) is None
    assert manager._resident_basalt_last_hint["reason"] == "external_reservation_or_uncertain"
    monkeypatch.setattr(manager, "_external_gpu_reserved", lambda: False)
    monkeypatch.setattr(manager, "_capacity_sharing_active", lambda: True)
    assert manager.resident_basalt_context_hint(MODEL) is None
    assert manager._resident_basalt_last_hint["reason"] == "capacity_sharing_or_unknown"



def test_resident_native_queue_rejects_missing_host_capacity_evidence(scheduler, monkeypatch):
    manager, runtime = scheduler
    monkeypatch.setattr(manager, "_resource_status", lambda: fresh_gpu_resource(
        pressure_level="high", throttle_background=True, vram_total_mb=16303, vram_available_mb=2204))
    assert manager.resident_basalt_context_hint(MODEL) == 32768
    result = manager.submit_resident_basalt(MODEL, source="preprocess:file-card", context_tokens=4096,
        wait_timeout=2, execute=lambda: pytest.fail("missing host evidence must reject"))
    assert result["error_code"] == "resident_basalt_unavailable" and result["request_not_sent"] is True
    diagnostic = manager.status()["resident_basalt_last_admission"]
    assert diagnostic["reason"] == "resource_pressure" and diagnostic["state"] == "rejected"
    assert diagnostic["pressure_level"] == "high" and diagnostic["vram_available_bytes"] == 2204 * 1024**2
    assert runtime.operations == []


def test_resident_native_high_occupancy_admits_zero_increment(scheduler, monkeypatch):
    manager, runtime = scheduler
    native = SimpleNamespace(resident_capacity_available=lambda context: context <= 32768)
    runtime.basalt.provider_for_model = lambda model: SimpleNamespace(supports=lambda key: key == MODEL, runtime=native)
    def resources(**changes):
        now = time.time()
        return fresh_gpu_resource(**{**dict(pressure_level="high", throttle_background=True,
            vram_total_mb=16303, vram_available_mb=2204, host_ram_total_bytes=32*1024**3,
            host_ram_available_bytes=10*1024**3, host_ram_sample_timestamp=now,
            host_commit_available_bytes=15*1024**3, host_commit_sample_timestamp=now,
            host_commit_sample_state="available"), **changes})
    monkeypatch.setattr(manager, "_resource_status", resources)
    # Ordinary background remains throttled regardless of the native resident.
    assert manager._admission(background=True, model=MODEL)["state"] == "rejected"
    with manager._cond:
        admission = manager._admission(background=True, model=MODEL, resident_basalt_context=4096)
    assert admission["vram_estimate_source"] == "resident_basalt"
    assert admission["vram_incremental_required_bytes"] == 0
    result = manager.submit_resident_basalt(MODEL, source="preprocess:file-card", context_tokens=4096,
        wait_timeout=2, execute=lambda: {"success": True, "response": "card"})
    assert result["success"] is True, result
    assert runtime.operations == []
    # Global load labels do not override the native resident capacity proof.
    critical = resources(pressure_level="critical", host_cpu_sample_state="available",
                         host_cpu_utilization_pct=99, host_cpu_sample_timestamp=time.time())
    with manager._cond:
        assert manager._admission(background=True, model=MODEL, resource=critical,
                                  resident_basalt_context=4096)["vram_estimate_source"] == "resident_basalt"
    monkeypatch.setattr(manager, "_resource_status", lambda: critical)
    result = manager.submit_resident_basalt(MODEL, source="preprocess:file-card", context_tokens=4096,
        wait_timeout=2, execute=lambda: {"success": True})
    assert result["success"] is True, result
    for overrides in ({"battery_saver": True}, {"host_ram_available_bytes": 0}, {"telemetry_stale": True},
                      {"host_ram_sample_timestamp": 0}):
        with manager._cond:
            rejected = manager._admission(background=True, model=MODEL, resource=resources(**overrides),
                                          resident_basalt_context=4096)
        assert rejected["state"] == "rejected", (overrides, rejected)
    # Windows requires fresh commit evidence in addition to physical RAM;
    # POSIX does not expose a Windows commit limit. Exercise both explicit
    # host contracts without changing the actual OS or skipping any guard.
    from local_ai_hub import scheduler as scheduler_module
    actual_os = scheduler_module.os
    class HostOS:
        def __init__(self, name): self.name = name
        def __getattr__(self, key): return getattr(actual_os, key)
    with monkeypatch.context() as platform:
        platform.setattr(scheduler_module, "os", HostOS("nt"))
        with manager._cond:
            admitted = manager._admission(background=True, model=MODEL, resource=resources(),
                                          resident_basalt_context=4096)
        assert admitted["vram_estimate_source"] == "resident_basalt"
        for overrides in ({"host_commit_sample_timestamp": 0}, {"host_commit_sample_state": "unavailable"},
                          {"host_commit_available_bytes": 0}):
            with manager._cond:
                rejected = manager._admission(background=True, model=MODEL, resource=resources(**overrides),
                                              resident_basalt_context=4096)
            assert rejected["state"] == "rejected", (overrides, rejected)
    with monkeypatch.context() as platform:
        platform.setattr(scheduler_module, "os", HostOS("posix"))
        with manager._cond:
            admitted = manager._admission(background=True, model=MODEL,
                resource=resources(host_commit_sample_timestamp=0, host_commit_sample_state="unavailable"),
                resident_basalt_context=4096)
        assert admitted["vram_estimate_source"] == "resident_basalt" and admitted["vram_incremental_required_bytes"] == 0
    native.resident_capacity_available = lambda context: False
    assert manager._admission(background=True, model=MODEL, resident_basalt_context=4096)["state"] == "rejected"


def test_resident_native_guard_loss_after_queue_never_sends_prompt(scheduler):
    manager, runtime = scheduler
    checks = []
    def capacity(context):
        checks.append(context)
        return len(checks) == 1
    runtime.basalt.provider_for_model = lambda model: SimpleNamespace(supports=lambda key: key == MODEL,
        runtime=SimpleNamespace(resident_capacity_available=capacity))
    result = manager.submit_resident_basalt(MODEL, source="preprocess:file-card", context_tokens=4096,
        wait_timeout=2, execute=lambda: pytest.fail("expired capacity proof must not send prompt"))
    assert result["operation_not_started"] and result["request_not_sent"]
    assert checks == [4096, 4096] and runtime.operations == []
    proof = manager.status()["resident_basalt_last_admission"]
    assert proof["resident_dispatch_reason"] == "native_guard_capacity_unavailable"
    assert proof["dispatch_vram_free_bytes"] == 20 * 1024**3


@pytest.mark.parametrize("mode, expected", [("pending", True), ("stale", True), ("timeout", False),
    ("foreground", False), ("cancel", False), ("identity", False), ("floor", False)])
def test_resident_dispatch_joins_one_refresh_outside_scheduler_lock(scheduler, monkeypatch, mode, expected):
    from local_ai_hub.scheduler import SchedulerCancelledError
    manager, runtime = scheduler
    refreshed = []
    stop = threading.Event()
    foreign = Job(id=9999, model="foreground", source="user", priority=9, execute=lambda: {"success": True})
    foreign.capacity_retry_at = time.monotonic() + 10
    original = runtime.resource_status
    def stale_resource():
        data = original()
        if runtime.inventory_reads > 1:
            data.update(telemetry_stale=True, sample_age_seconds=6)
            if mode != "stale":
                data["telemetry_error"] = "sample_pending"
        return data
    def refresh(*, force, max_wait_seconds):
        assert force is True and 0 < max_wait_seconds <= 1.5
        assert not manager._cond._is_owned(), "GPU telemetry must not block other scheduler admissions"
        refreshed.append(True)
        if mode == "timeout":
            return {**original(), "telemetry_stale": True, "sample_age_seconds": 6,
                    "telemetry_error": "sample_wait_timeout", "telemetry_wait_timed_out": True}
        if mode == "foreground":
            with manager._cond:
                manager._pending.append(foreign)
        if mode == "cancel":
            stop.set()
        if mode == "identity":
            runtime.basalt.inventory = lambda: {"complete": True, "models": []}
        if mode == "floor":
            provider = runtime.basalt.provider_for_model(MODEL)
            runtime.basalt.provider_for_model = lambda _model: SimpleNamespace(supports=provider.supports,
                runtime=SimpleNamespace(resident_capacity_available=lambda _context: False))
        return original()
    runtime.vram_balancer = SimpleNamespace(status=refresh)
    monkeypatch.setattr(manager, "_resource_status", stale_resource)
    executes = []
    try:
        result = manager.submit_resident_basalt(MODEL, source="preprocess:file-card", context_tokens=4096,
            wait_timeout=2, cancel_event=stop, execute=lambda: executes.append(True) or {"success": True})
    except SchedulerCancelledError:
        assert mode == "cancel"
        result = {"success": False}
    finally:
        with manager._cond:
            if foreign in manager._pending:
                manager._pending.remove(foreign)
    assert bool(result.get("success")) is expected, result
    assert bool(executes) is expected and refreshed == [True] and runtime.operations == []
    if mode == "timeout":
        proof = manager.status()["resident_basalt_last_admission"]
        assert proof["resident_dispatch_reason"] == "vram_telemetry_stale" and proof["dispatch_gpu_refresh"] == "unavailable"
    if mode == "pending":
        proof = manager.status()["resident_basalt_last_admission"]
        assert proof["resident_dispatch_reason"] == "dispatch_verified" and proof["dispatch_gpu_refresh"] == "fresh"


def test_warm_relevance_scheduler_hint_fails_closed_on_lock_contention(scheduler):
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    manager, runtime = scheduler
    held, release = threading.Event(), threading.Event()
    def own():
        with manager._cond:
            held.set()
            release.wait(2)
    thread = threading.Thread(target=own)
    thread.start()
    try:
        assert held.wait(1)
        with resident_relevance_deadline_scope(MonotonicDeadline(3)):
            started = time.monotonic()
            assert manager.resident_basalt_context_hint(MODEL) is None
            assert time.monotonic() - started < 0.1
        assert runtime.inventory_reads == 0
    finally:
        release.set()
        thread.join(1)



@pytest.mark.parametrize("snapshot,requested,reason", [
    ({"complete": False, "models": [], "error": "Basalt inventory busy"}, 262144, "native_inventory_busy"),
    ({"complete": True, "models": []}, 262144, "native_model_not_loaded"),
    ({"complete": False, "models": [], "error": "private native failure"}, 262144, "native_inventory_unavailable"),
    ({"complete": True, "models": [{"name": MODEL, "model": MODEL, "backend": "basalt-cuda",
        "status": "loaded", "context_length": 65536, "identity_verified": True, "digest": "a" * 64}]}, 262144, "native_context_changed"),
])
def test_general_resident_rejection_reports_safe_prequeue_reason(scheduler, snapshot, requested, reason):
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    manager, runtime = scheduler
    runtime.basalt.inventory = lambda: snapshot
    with resident_relevance_deadline_scope(MonotonicDeadline(1.5)):
        result = manager.submit_resident_basalt(MODEL, source="proxy:resident-general", context_tokens=requested,
            wait_timeout=1.5, execute=lambda: pytest.fail("must not dispatch"))
    assert result["request_not_sent"] and result["operation_not_started"] and not result["retryable"]
    assert result["resident_dispatch_stage"] == "admission"
    assert result["resident_dispatch_reason"] == reason
    assert "private native failure" not in str(result)
    assert runtime.operations == []


def test_general_resident_expired_before_inventory_never_queries_or_dispatches(scheduler):
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    manager, runtime = scheduler
    runtime.basalt.inventory = lambda: pytest.fail("deadline exhausted")
    with resident_relevance_deadline_scope(MonotonicDeadline(0)):
        result = manager.submit_resident_basalt(MODEL, source="proxy:resident-general", context_tokens=262144,
            wait_timeout=1.5, execute=lambda: pytest.fail("must not dispatch"))
    assert result["resident_dispatch_reason"] == "native_inventory_deadline"
    assert result["request_not_sent"] and not result["retryable"]
    assert runtime.operations == []

@pytest.mark.parametrize("source", ["context-relevance", "proxy:resident-general"])
def test_warm_relevance_scheduler_carries_deadline_to_dispatch_worker(scheduler, source):
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, ResidentRelevanceTimings, resident_relevance_deadline_scope, current_resident_relevance_deadline
    manager, runtime = scheduler
    original = runtime.inventory
    seen = []
    def inventory():
        seen.append(current_resident_relevance_deadline())
        return original()
    runtime.basalt.inventory = inventory
    deadline = MonotonicDeadline(3)
    timings = ResidentRelevanceTimings()
    with resident_relevance_deadline_scope(deadline, timings=timings):
        result = manager.submit_resident_basalt(MODEL, source=source, context_tokens=4096,
            wait_timeout=3, execute=lambda: {"success": current_resident_relevance_deadline() is deadline})
    assert result["success"] is True, result
    assert seen.count(deadline) >= 2 and runtime.operations == []
    stages = timings.snapshot()["stages"]
    assert stages["resident_submit"]["started"] == stages["resident_submit"]["completed"] == 1
    assert stages["dispatch_verify"]["started"] == stages["dispatch_verify"]["completed"] == 1


@pytest.mark.parametrize("grace", [15.0, 30.0])
@pytest.mark.parametrize("source", ["context-relevance", "proxy:resident-general"])
def test_scoped_context_relevance_does_not_wait_for_autonomous_idle_grace(scheduler, grace, source):
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    manager, runtime = scheduler
    manager.background_idle_grace = grace
    manager._last_foreground_activity = time.monotonic()
    started = time.monotonic()
    with resident_relevance_deadline_scope(MonotonicDeadline(3)):
        result = manager.submit_resident_basalt(MODEL, source=source, context_tokens=4096,
            wait_timeout=3, cancel_event=threading.Event(), execute=lambda: {"success": True})
    assert result["success"] is True and time.monotonic() - started < 1
    assert runtime.operations == []


@pytest.mark.parametrize("source,scoped", [("context-relevance", False), ("proxy:resident-general", False), ("preprocess:warm", False), ("preprocess:warm", True)])
def test_untrusted_or_autonomous_resident_work_keeps_grace(scheduler, source, scoped):
    from contextlib import nullcontext
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    manager, runtime = scheduler
    manager.background_idle_grace = 30
    manager._last_foreground_activity = time.monotonic()
    with manager._cond:
        with resident_relevance_deadline_scope(MonotonicDeadline(3)) if scoped else nullcontext():
            job = manager._queue_job_locked(MODEL, source=source, execute=lambda: pytest.fail("must wait"),
                priority=0, background=True, deadline=time.monotonic()+3, resident_basalt_context=4096)
        assert manager._eligible_jobs(time.monotonic()) == []
        manager._pending.remove(job)
    assert runtime.operations == []


def test_scoped_relevance_still_yields_to_pending_foreground(scheduler):
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    manager, runtime = scheduler
    manager.background_idle_grace = 30
    manager._last_foreground_activity = time.monotonic()
    with manager._cond:
        with resident_relevance_deadline_scope(MonotonicDeadline(3)):
            job = manager._queue_job_locked(MODEL, source="context-relevance", execute=lambda: pytest.fail("foreground wins"),
                priority=0, background=True, deadline=time.monotonic()+3, resident_basalt_context=4096)
        foreground = Job(id=999, model="foreground", source="user", priority=9, execute=lambda: {"success": True})
        manager._pending.append(foreground)
        assert manager._eligible_jobs(time.monotonic()) == [foreground]
        assert job.done.is_set() and job.result["request_not_sent"]
        manager._pending.remove(foreground)
    assert runtime.operations == []


@pytest.mark.parametrize("blocker", ["cancelled", "expired", "inflight", "dedicated_lease", "switching", "foreign_reservation", "wrong_active"])
def test_scoped_relevance_grace_exception_never_overrides_dispatch_barriers(scheduler, blocker, monkeypatch):
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    manager, runtime = scheduler
    manager.background_idle_grace = 30
    manager._last_foreground_activity = time.monotonic()
    cancelled = threading.Event()
    with manager._cond:
        with resident_relevance_deadline_scope(MonotonicDeadline(3)):
            job = manager._queue_job_locked(MODEL, source="context-relevance", execute=lambda: pytest.fail("must not dispatch"),
                priority=0, background=True, deadline=time.monotonic()+3, cancel_event=cancelled, resident_basalt_context=4096)
        assert job.request_dependent_resident_relevance
        if blocker == "cancelled": cancelled.set()
        elif blocker == "expired": job.deadline = time.monotonic()-1
        elif blocker == "inflight": monkeypatch.setattr(manager, "_inflight", 1)
        elif blocker == "dedicated_lease": monkeypatch.setattr(manager, "_background_gpu_lease", True)
        elif blocker == "switching": monkeypatch.setattr(manager, "_switching", True)
        elif blocker == "foreign_reservation": monkeypatch.setattr(manager, "_external_gpu_reserved", lambda: True)
        elif blocker == "wrong_active": monkeypatch.setattr(manager, "_active_model", "other")
        now = time.monotonic()
        assert job not in manager._eligible_jobs(now)
        if job in manager._pending:
            manager._pending.remove(job)
    assert runtime.operations == []
