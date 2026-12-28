from types import SimpleNamespace
from threading import Event

from local_ai_hub.basalt_capacity import NativeCapacityGrant, scoped_native_capacity_grant
from local_ai_hub.scheduler import AffinityScheduler
from tests.scheduler_fixture_support import fresh_gpu_resource


def test_background_magnitude_uses_native_planning_grant(monkeypatch):
    route = SimpleNamespace(kv="magnitude-native", context=4096, vram_cap_bytes=4 * 1024**3,
                            vram_reserve_mib=512, gpu_index=0)
    provider = SimpleNamespace(supports=lambda model: model == "nemo95", route=route)
    runtime = SimpleNamespace(resource_status=lambda **kw: fresh_gpu_resource(), magnitude=provider)
    scheduler = AffinityScheduler(runtime, {"models": {"fast_code": "nemo95"},
                                            "scheduler": {"max_parallel": 1, "max_queue": 8}})
    job = SimpleNamespace(done=Event(), execution_resource=None, required_inference_device=None,
                          model="nemo95", background=True, task_strategy="fast", admission={},
                          capacity_retry_at=0.0, gpu_capacity_lease=None)
    calls = []
    try:
        assert scheduler._native_cold_config_for_model("nemo95", background=True) is route
        admission = scheduler._admission(background=True, model="nemo95", wait_for_sample=False)
        assert admission["vram_estimate_source"] == "native_plan_pending"
        scheduler._external_gpu_store = object()
        monkeypatch.setattr(scheduler, "_admission", lambda **kw: admission)
        monkeypatch.setattr(scheduler, "_claim_native_planning_capacity",
                            lambda selected, cfg, decision: calls.append((selected, cfg)) or True)
        with scheduler._cond:
            assert scheduler._claim_job_capacity(job)
        assert calls == [(job, route)]
    finally:
        scheduler._external_gpu_store = None
        scheduler.close()


def test_native_job_cannot_dispatch_without_a_capacity_store(monkeypatch):
    scheduler = AffinityScheduler(
        SimpleNamespace(resource_status=lambda **kw: fresh_gpu_resource()),
        {"models": {"fast_code": "nemo95"}, "scheduler": {"max_parallel": 1, "max_queue": 8}},
    )
    job = SimpleNamespace(done=Event(), execution_resource=None, required_inference_device=None,
                          model="nemo95", admission={}, capacity_retry_at=0.0)
    try:
        scheduler._external_gpu_store = None
        monkeypatch.setattr(scheduler, "_native_cold_shared_config", lambda job: object())
        with scheduler._cond:
            scheduler._pending.append(job)
            assert not scheduler._claim_job_capacity(job)
        assert job.done.is_set()
        assert job.admission["reason"] == "native_capacity_store_unavailable"
    finally:
        scheduler.close()


def test_native_job_without_device_identity_waits_for_bound_grant(monkeypatch):
    scheduler = AffinityScheduler(
        SimpleNamespace(resource_status=lambda **kw: fresh_gpu_resource()),
        {"models": {"fast_code": "nemo95"}, "scheduler": {"max_parallel": 1, "max_queue": 8}},
    )
    job = SimpleNamespace(done=Event(), execution_resource=None, required_inference_device=None,
                          model="nemo95", background=False, task_strategy="fast", admission={},
                          capacity_retry_at=0.0, gpu_capacity_lease=None)
    try:
        scheduler._external_gpu_store = object()
        monkeypatch.setattr(scheduler, "_native_cold_shared_config", lambda job: SimpleNamespace(gpu_index=0))
        monkeypatch.setattr(scheduler, "_claim_native_planning_capacity", lambda *args: False)
        monkeypatch.setattr(scheduler, "_claim_internal_gpu", lambda: (_ for _ in ()).throw(AssertionError("unbound fence")))
        monkeypatch.setattr(scheduler, "_admission", lambda **kw: {
            "state": "accepted", "vram_admission": "adaptive"})
        with scheduler._cond:
            assert not scheduler._claim_job_capacity(job)
        assert not job.done.is_set()
        assert job.capacity_retry_at > 0
    finally:
        scheduler._external_gpu_store = None
        scheduler.close()


def test_native_plan_is_deferred_until_bound_and_post_unload_requires_capacity(monkeypatch):
    scheduler = AffinityScheduler(
        SimpleNamespace(resource_status=lambda **kw: fresh_gpu_resource()),
        {"models": {"fast_code": "nemo95"}, "scheduler": {"max_parallel": 1, "max_queue": 8}},
    )
    scheduler._external_gpu_store = None
    route = SimpleNamespace(kv="magnitude-native", context=4096, vram_cap_bytes=4 * 1024**3,
                            vram_reserve_mib=512, gpu_index=0)
    monkeypatch.setattr(scheduler, "_native_cold_config_for_model", lambda *a, **k: route)
    try:
        initial = scheduler._admission(background=False, model="nemo95", wait_for_sample=False)
        assert initial["vram_admission"] == "deferred"
        assert initial["vram_estimate_source"] == "native_plan_pending"
        grant = NativeCapacityGrant("nemo95", 4096, route.kv, route.vram_cap_bytes,
                                   512 * 1024**2, "lease", lambda *a, **k: True, lambda: True)
        with scoped_native_capacity_grant(grant):
            admitted = scheduler._post_unload_vram_admission("nemo95")
        assert admitted["state"] == "admitted"
        assert admitted["vram_required_bytes"] == grant.model_budget_bytes + grant.reserve_bytes
        revoked = NativeCapacityGrant("nemo95", 4096, route.kv, 1, 1, "lease", lambda *a, **k: True)
        with scoped_native_capacity_grant(revoked):
            assert scheduler._post_unload_vram_admission("nemo95")["state"] == "rejected"
    finally:
        scheduler.close()
