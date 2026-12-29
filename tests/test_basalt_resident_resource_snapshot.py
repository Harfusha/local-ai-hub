"""Actual runtime capacity proof, synthetic immutable samples and owner only."""
from dataclasses import replace
import threading
import time
from pathlib import Path
from types import SimpleNamespace
import pytest
from local_ai_hub.basalt_runtime import BasaltRuntime, BasaltConfig
from local_ai_hub.basalt_resource_guard import ResourceGuard, ResourceSample

G = 1024**3


def _runtime():
    rt = BasaltRuntime(BasaltConfig(Path("fake.exe"),Path("fake.py"),Path("fake.basalt"),"fixture"))
    ready = SimpleNamespace(context=65536)
    rt._ready = ready
    rt._process = SimpleNamespace(poll=lambda:None)
    rt._process_created_at = 1.0
    rt._port = 1234
    rt._guard_stop = threading.Event()
    now = time.monotonic()
    def sample(stamp):
        return ResourceSample(0,"GPU-Fixture",8*G,8*G,16*G,2*G,8*G,8*G,stamp,oldest_observation_at=stamp)
    base = sample(now-1)
    guard = ResourceGuard(base,ram_cap_bytes=8*G,vram_cap_bytes=12*G,
                          ram_reserve_bytes=4*G,vram_reserve_bytes=2*G)
    first = sample(now)
    guard.last_sample = first
    rt._resource_guard = guard
    return rt,guard,first


@pytest.mark.parametrize("change",["none","new_bad_sample","new_positive_sample","new_error",
    "monitor_retired","monitor_replaced","guard_replaced","owner_replaced","owner_creation_changed",
    "port_changed","ready_replaced"])
def test_resident_capacity_positive_requires_same_snapshot_after_evaluation(change,monkeypatch):
    from local_ai_hub import basalt_resource_guard,basalt_runtime
    rt,guard,first = _runtime()
    calls=[]
    original=guard.violation
    newer=replace(first,vram_free_bytes=G,commit_available_bytes=G,sampled_at=time.monotonic())
    def evaluate(old):
        calls.append(old)
        assert old is first
        if change=="new_bad_sample":
            guard.last_sample=newer
        elif change=="new_positive_sample":
            guard.last_sample=replace(first,sampled_at=time.monotonic())
        elif change=="new_error":
            guard.last_error="synthetic lost telemetry"
        elif change=="monitor_retired":
            rt._guard_stop.set()
        elif change=="monitor_replaced":
            rt._guard_stop=threading.Event()
        elif change=="guard_replaced":
            rt._resource_guard=ResourceGuard(guard.baseline,ram_cap_bytes=8*G,vram_cap_bytes=12*G,
                                               ram_reserve_bytes=4*G,vram_reserve_bytes=2*G)
        elif change=="owner_replaced":
            rt._process=SimpleNamespace(poll=lambda:None)
        elif change=="owner_creation_changed":
            rt._process_created_at+=1
        elif change=="port_changed":
            rt._port+=1
        elif change=="ready_replaced":
            rt._ready=SimpleNamespace(context=65536)
        return original(old)
    monkeypatch.setattr(guard,"violation",evaluate)
    def unexpected(*a,**k):
        pytest.fail("capacity proof cannot resample or contact a listener")
    monkeypatch.setattr(basalt_runtime,"sample_resources",unexpected)
    monkeypatch.setattr(basalt_resource_guard,"sample_resources",unexpected)
    monkeypatch.setattr(rt,"_owns_listener",unexpected)
    result=rt.resident_capacity_diagnostic(65536)
    assert result["reason"]==("native_capacity_available" if change=="none" else "native_guard_changed")
    assert result["native_vram_free_bytes"]==first.vram_free_bytes
    assert len(calls)==1
    if change=="new_bad_sample":
        assert original(guard.last_sample)=="system_commit_reserve_low"


@pytest.mark.parametrize("scenario,reason",[
    ("retired_before","native_guard_unavailable"),
    ("missing_monitor","native_guard_unavailable"),
    ("error_before","native_guard_telemetry_unavailable"),
    ("cold_baseline","native_guard_sample_stale"),
    ("stale","native_guard_sample_stale"),
    ("insufficient","device_vram_reserve_low"),
    ("wrong_context","native_context_unavailable"),
])
def test_existing_negative_resource_diagnostics_remain_precise(scenario,reason):
    rt,guard,first = _runtime()
    context=65536
    if scenario=="retired_before":
        rt._guard_stop.set()
    elif scenario=="missing_monitor":
        rt._guard_stop=None
    elif scenario=="error_before":
        guard.last_error="synthetic lost telemetry"
    elif scenario=="cold_baseline":
        guard.last_sample=guard.baseline
    elif scenario=="stale":
        stamp=time.monotonic()-5
        guard.last_sample=replace(first,sampled_at=stamp,oldest_observation_at=stamp)
    elif scenario=="insufficient":
        guard.last_sample=replace(first,vram_free_bytes=G)
    elif scenario=="wrong_context":
        context*=2
    assert rt.resident_capacity_diagnostic(context)["reason"]==reason
    assert not rt.resident_capacity_available(context)
