"""Synthetic measurements of actual full-resource and GPU-only consumer boundaries."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import time

import pytest
from local_ai_hub import basalt_resource_guard as rg, basalt_runtime as br
from local_ai_hub.basalt_resource_guard import ResourceGuard, ResourceSample, ResourceTelemetryError
from local_ai_hub.gpu_monitor import gpu_capacity_identity
from local_ai_hub import magnitude_service as ms
from test_basalt_resident_resource_snapshot import _runtime
from test_native_shared_fit import setup
from test_native_elastic_idle import scheduler

G = 1024**3
UUID = "GPU-12345678-1234"


def _sample(gpu, oldest, **kw):
    return replace(ResourceSample(0, UUID, 4*G, 12*G, 16*G, 0, 20*G, 20*G,
                                  gpu, oldest_observation_at=oldest), **kw)


def test_producer_independent_lower_bounds_without_extra_measurement(monkeypatch):
    now = [100.0]
    calls = []
    monkeypatch.setattr(rg, "time", SimpleNamespace(monotonic=lambda: now[0]))
    def observe(label, elapsed, value):
        calls.append((label, now[0]))
        now[0] += elapsed
        return value
    monkeypatch.setattr(rg, "_owned_rss", lambda owner: observe(("rss", owner), 2.0, G))
    monkeypatch.setattr(rg.psutil, "virtual_memory", lambda: observe("ram", 1.0, SimpleNamespace(available=20*G)))
    monkeypatch.setattr(rg, "_windows_commit_available_bytes", lambda: observe("commit", 0.6, 19*G))
    monkeypatch.setattr(rg, "_nvidia_memory", lambda index: observe(("gpu", index), 0.5, (UUID, 4*G, 12*G, 16*G)))
    sample = rg.sample_resources(0, (123, 1.0))
    assert [label for label, _ in calls] == [("rss", (123, 1.0)), "ram", "commit", ("gpu", 0)]
    assert sample.oldest_observation_at == 100.0
    assert sample.sampled_at == pytest.approx(103.6)
    assert now[0] - sample.sampled_at == pytest.approx(.5)
    assert rg.full_resource_sample_age(sample) == pytest.approx(4.1)
    assert (sample.owned_rss_bytes, sample.physical_available_bytes, sample.commit_available_bytes,
            sample.vram_free_bytes, sample.gpu_uuid) == (G,20*G,19*G,12*G,UUID)


@pytest.mark.parametrize("gpu,oldest", [(99.5, None), (99.5, True), (99.5, float("nan")),
    (99.5, float("inf")), (99.5, 10**400), (99.5, 99.6), (100.1, 99.0),
    (float("nan"), 99.0), (False, 99.0)])
def test_unknown_full_timestamp_fails_closed(gpu, oldest):
    assert rg.full_resource_sample_age(_sample(gpu, oldest), now=100.0) is None


@pytest.mark.parametrize("oldest,gpu,reason", [(99.,99.5,"native_capacity_available"),
    (96.,99.5,"native_guard_sample_stale"), (98.,99.5,"native_guard_sample_stale"),
    (None,99.5,"native_guard_sample_stale"), (99.,100.1,"native_guard_sample_stale")])
def test_actual_resident_full_age_and_post_baseline(oldest,gpu,reason,monkeypatch):
    rt,guard,first = _runtime()
    monkeypatch.setattr(br,"time",SimpleNamespace(monotonic=lambda:100.0))
    guard.baseline = replace(first,sampled_at=98.0,oldest_observation_at=97.9)
    guard.last_sample = replace(first,sampled_at=gpu,oldest_observation_at=oldest)
    def forbidden(*a, **k): pytest.fail("resident decision may not resample or contact listener")
    monkeypatch.setattr(br,"sample_resources",forbidden)
    monkeypatch.setattr(rg,"sample_resources",forbidden)
    monkeypatch.setattr(rt,"_owns_listener",forbidden)
    receipt=rt.resident_capacity_diagnostic(65536)
    assert receipt["reason"]==reason
    if oldest is None or gpu>100: assert "native_sample_age_ms" not in receipt
    else: assert receipt["native_sample_age_ms"]==int((100.-oldest)*1000)


def test_actual_monitor_stale_full_sample_uses_original_failure_grace(monkeypatch):
    now=[100.0]; calls=[]
    monkeypatch.setattr(rg,"time",SimpleNamespace(monotonic=lambda:now[0]))
    baseline=_sample(99.9,99.0)
    guard=ResourceGuard(baseline,ram_cap_bytes=8*G,vram_cap_bytes=10*G,ram_reserve_bytes=4*G,vram_reserve_bytes=2*G)
    stamp=[None]
    def probe(index,owner):
        calls.append((index,owner))
        return _sample(now[0]-.2, None if stamp[0] is None else now[0]-stamp[0])
    monkeypatch.setattr(rg,"sample_resources",probe)
    stamp[0]=4.0
    assert guard.check((123,1.0)) is None and guard.last_sample is baseline and guard.last_error
    now[0]=104.9
    assert guard.check((123,1.0)) is None and guard.last_sample is baseline
    now[0]=105.0
    assert guard.check((123,1.0))=="resource_telemetry_unavailable" and guard.last_sample is baseline
    stamp[0]=None
    assert guard.check((123,1.0))=="resource_telemetry_unavailable" and guard.last_sample is baseline
    stamp[0]=.5
    assert guard.check((123,1.0)) is None and guard.last_error is None and guard.last_sample is not baseline
    previous=guard.last_sample; stamp[0]=4.0
    assert guard.check((123,1.0)) is None and guard.last_sample is previous
    assert calls==[(0,(123,1.0))]*6


@pytest.mark.parametrize("oldest,allowed",[(99.,True),(96.,False),(None,False),(99.7,False)])
def test_actual_cold_baseline_is_one_full_fresh_sample(oldest,allowed,monkeypatch):
    rt=br.BasaltRuntime(br.BasaltConfig(Path("fake.exe"),Path("fake.py"),Path("fake.basalt"),"fixture"))
    calls=[]
    monkeypatch.setattr(rg,"time",SimpleNamespace(monotonic=lambda:100.0))
    sample=_sample(99.5,oldest)
    monkeypatch.setattr(br,"sample_resources",lambda index:calls.append(index) or sample)
    if allowed:
        assert rt._prepare_resource_guard().baseline is sample
    else:
        with pytest.raises(ResourceTelemetryError,match="measurement expired"):rt._prepare_resource_guard()
        assert rt._resource_guard is None
    assert calls==[0]


@pytest.mark.parametrize("oldest_age,gpu_age,allowed",[(5.,.25,True),(None,.25,True),(2.5,2.1,False),(None,-1.,False)])
def test_actual_scheduler_grant_keeps_gpu_only_two_second_age(tmp_path,oldest_age,gpu_age,allowed,monkeypatch):
    s,j,store,_=setup(tmp_path,has_resident=False)
    assert s._claim_job_capacity(j)
    grant=s._native_capacity_grant(j);assert grant is not None
    prior=store.capacity_snapshot(); calls=[]
    original=store.bind_scheduler_native_capacity_lease
    def bind(*args,**kwargs):
        calls.append(kwargs["free_sample_timestamp"])
        return original(*args,**kwargs)
    monkeypatch.setattr(store,"bind_scheduler_native_capacity_lease",bind)
    now=time.monotonic(); wall=time.time()
    sample=_sample(now-gpu_age,None if oldest_age is None else now-oldest_age)
    assert grant.bind(7*G,sample) is allowed
    if allowed:
        assert len(calls)==1 and calls[0]==pytest.approx(wall-gpu_age,abs=.1)
        assert j.gpu_capacity_lease["requested_bytes"]==7*G+2560*1024**2
    else:
        assert calls==[] and store.capacity_snapshot()==prior


@pytest.mark.parametrize("oldest_age,gpu_age,allowed",[(5.,.25,True),(None,.25,True),(2.5,2.1,False)])
def test_actual_auxiliary_gpu_projection_uses_gpu_age_no_resize(tmp_path,monkeypatch,oldest_age,gpu_age,allowed):
    s,store,aux,controls,_=scheduler(tmp_path,monkeypatch)
    calls=[]; now=time.monotonic(); wall=time.time()
    sample=_sample(now-gpu_age,None if oldest_age is None else now-oldest_age)
    monkeypatch.setattr(rg,"sample_resources",lambda index:calls.append(index) or sample)
    prior=store.capacity_snapshot()
    result=s.prepare_native_auxiliary_capacity(G)
    assert (result is not None) is allowed
    if result is not None:
        assert result["sample_age_seconds"]==pytest.approx(gpu_age,abs=.1)
        assert result["timestamp"]==pytest.approx(wall-gpu_age,abs=.1)
        assert result["vram_available_mb"]==12*1024
    assert calls==[0] and controls==[] and store.capacity_snapshot()==prior
    assert not s._gpu_prepare_in_progress


@pytest.mark.parametrize("oldest_age,gpu_age,allowed",[(5.,.25,True),(None,.25,True),(2.5,2.1,False)])
def test_actual_magnitude_uses_real_gpu_bound_grant(tmp_path,monkeypatch,oldest_age,gpu_age,allowed):
    s,j,store,_=setup(tmp_path,has_resident=False)
    device="GPU-"+"a"*32
    original=s._admission
    s._admission=lambda **kw:{**original(**kw),"capacity_gpu_identity":gpu_capacity_identity(device)}
    assert s._claim_job_capacity(j)
    grant=s._native_capacity_grant(j);assert grant is not None
    service=ms.MagnitudeOwnedService.__new__(ms.MagnitudeOwnedService)
    guard=service.guard=object()
    plan=ms.MagnitudeLoadPlan("local:abc",grant.context_tokens,G,"cuda:"+"a"*32,guard)
    now=time.monotonic()
    sample=_sample(now-gpu_age,None if oldest_age is None else now-oldest_age,
                   gpu_uuid=device,vram_free_bytes=14*G,vram_used_bytes=2*G)
    reads=[];dispatch=[]
    monkeypatch.setattr(rg,"sample_resources",lambda index:reads.append(index) or sample)
    schema={"paths":{"/api/v1/instances":{"post":{
        "requestBody":{"content":{"application/json":{"schema":{"$ref":"#/components/schemas/EnsureModelInstanceRequest"}}}},
        "responses":{"200":{"content":{"application/json":{"schema":{"$ref":"#/components/schemas/ModelInstance"}}}}}}}}}
    monkeypatch.setattr(service,"read_metadata",lambda *a,**k:schema)
    ready={"id":"instance","modelId":"local:abc","lifecycle":{"_tag":"Ready",
           "allocation":{"contextWindowTokens":grant.context_tokens},"device":{"id":plan.device_id,"backend":"cuda"}}}
    monkeypatch.setattr(service,"_request_json",lambda *a,**k:dispatch.append(a) or ready)
    if allowed:
        assert service.ensure_instance(plan,logical_model=j.model,grant=grant,deadline=now+10) is ready
    else:
        with pytest.raises(PermissionError,match="CUDA capacity binding failed"):
            service.ensure_instance(plan,logical_model=j.model,grant=grant,deadline=now+10)
    assert reads==[0] and len(dispatch)==int(allowed)


@pytest.mark.parametrize("edit,reason",[(dict(gpu_uuid="GPU-other"),"gpu_identity_changed"),
    (dict(physical_available_bytes=G),"system_physical_ram_reserve_low"),
    (dict(vram_free_bytes=G),"device_vram_reserve_low")])
def test_old_full_measurement_does_not_weaken_observed_hard_limits(monkeypatch,edit,reason):
    monkeypatch.setattr(rg,"time",SimpleNamespace(monotonic=lambda:100.0))
    guard=ResourceGuard(_sample(99.9,99.),ram_cap_bytes=8*G,vram_cap_bytes=10*G,ram_reserve_bytes=4*G,vram_reserve_bytes=2*G)
    observed=_sample(99.5,95.,**edit)
    monkeypatch.setattr(rg,"sample_resources",lambda *a:observed)
    assert guard.check((123,1.))==reason and guard.last_sample is observed


def test_unknown_baseline_cannot_positively_admit_resident(monkeypatch):
    rt,guard,first=_runtime()
    guard.baseline=replace(guard.baseline,oldest_observation_at=None)
    assert rt.resident_capacity_diagnostic(65536)["reason"]=="native_guard_sample_stale"


@pytest.mark.parametrize("oldest_age",[4.,None])
def test_actual_start_refuses_expired_full_baseline_before_any_native_spawn(monkeypatch,oldest_age):
    rt=br.BasaltRuntime(br.BasaltConfig(Path("fake.exe"),Path("fake.py"),Path("fake.basalt"),"fixture"))
    monkeypatch.setattr(rt,"_validate_config",lambda:None)
    monkeypatch.setattr(rt,"_plan",lambda *a,**k:{})
    calls=[]; now=time.monotonic()
    monkeypatch.setattr(br,"sample_resources",lambda i:calls.append(i) or _sample(now-.1,None if oldest_age is None else now-oldest_age))
    def forbidden(*a,**k):pytest.fail("stale baseline may not start a native process")
    monkeypatch.setattr(rt,"_spawn",forbidden)
    with pytest.raises(RuntimeError,match="stage=resource_admission reason=resource_telemetry_unavailable"):
        rt.start(timeout=10.)
    assert calls==[0] and rt._process is None and rt._resource_guard is None


def test_actual_owned_failure_receipt_uses_full_age_and_never_admits_old_measurement(monkeypatch):
    from unittest.mock import Mock
    rt=br.BasaltRuntime(br.BasaltConfig(Path("fake.exe"),Path("fake.py"),Path("fake.basalt"),"fixture"))
    rt._process=Mock(pid=77);rt._process.poll.return_value=None
    rt._process_created_at=1.0;rt._port=1234
    owner=rt._stream_owner(); now=time.monotonic()
    initial=_sample(now-.2,now-1.)
    actual=_sample(now-.1,now-4.,physical_available_bytes=G)
    guard=ResourceGuard(initial,ram_cap_bytes=8*G,vram_cap_bytes=10*G,ram_reserve_bytes=4*G,vram_reserve_bytes=2*G)
    rt._resource_guard=guard
    monkeypatch.setattr(rg,"sample_resources",lambda *a:actual)
    monkeypatch.setattr(br,"terminate_tree",lambda *a,**k:True)
    rt._start_resource_guard(guard)
    until=time.monotonic()+2
    while time.monotonic()<until and not (rt.guard_failure_diagnostic(owner) or {}).get("cleanup_confirmed"):
        time.sleep(.01)
    receipt=rt.guard_failure_diagnostic(owner)
    assert receipt["reason"]=="system_physical_ram_reserve_low" and receipt["sample_is_trigger"] is True
    assert receipt["sample"]["age_ms_at_failure"]>=4000 and receipt["cleanup_confirmed"] is True
    assert rt._process is None
