"""Actual cold native launch boundary using fake clock, socket, owner and spawn only."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from local_ai_hub import basalt_runtime as br, basalt_resource_guard as rg
from local_ai_hub.basalt_capacity import NativeCapacityGrant, NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES

G=1024**3
M=1024**2


class FakeSocket:
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def bind(self,*args):pass
    def getsockname(self):return ("127.0.0.1",1234)


@pytest.mark.parametrize("shared,delay,timeout,cancel,reason",[
    (False,.5,20,False,"unclassified_failure"),(False,3.,20,False,"unclassified_failure"),
    (False,3.01,20,False,"resource_telemetry_unavailable"),
    (False,4.,20,False,"resource_telemetry_unavailable"),
    (False,.5,.5,False,"deadline_expired"),(False,.5,20,True,"cancelled"),
    (True,.5,20,False,"unclassified_failure"),(True,2.,20,False,"unclassified_failure"),
    (True,2.01,20,False,"resource_telemetry_unavailable"),
    (True,2.5,20,False,"resource_telemetry_unavailable"),
    (True,.5,.5,False,"deadline_expired"),(True,.5,20,True,"cancelled"),
])
def test_actual_final_spawn_uses_same_admitted_sample_and_final_deadline(monkeypatch,shared,delay,timeout,cancel,reason):
    cfg=br.BasaltConfig(Path("fake.exe"),Path("fake.py"),Path("fake.pack"),"fixture",
                        context=262144,kv="nvfp4",vram_reserve_mib=2560)
    rt=br.BasaltRuntime(cfg);now=[100.];events=[];samples=[];cancelled=[False]
    actual=rg.ResourceSample(0,"GPU-fixture",4*G,12*G,16*G,0,20*G,20*G,100.,oldest_observation_at=100.)
    def sample(index):samples.append(index);return actual
    monkeypatch.setattr(br,"time",SimpleNamespace(monotonic=lambda:now[0]))
    monkeypatch.setattr(rg,"time",SimpleNamespace(monotonic=lambda:now[0]))
    monkeypatch.setattr(br,"sample_resources",sample)
    monkeypatch.setattr(br,"socket",SimpleNamespace(socket=FakeSocket))
    monkeypatch.setattr(rt,"_validate_config",lambda:None)
    plan={"memory":{"cards":[{"used":7*G,"experts":{"count":3000,"full":10601,"bytes":3*G},
                                "kv":{"bytes":2*G,"full":2*G}}]}}
    monkeypatch.setattr(rt,"_plan",lambda *a,**k:plan)
    def entry(*a,**kw):
        events.append("entry");now[0]+=delay;cancelled[0]=cancel
        return {"alias":"fixture"}
    monkeypatch.setattr(rt,"_entry",entry)
    def spawn(*a,**kw):events.append("synthetic_spawn_boundary");raise RuntimeError("synthetic boundary only")
    monkeypatch.setattr(rt,"_spawn",spawn)
    def bind(required,receipt,*,startup_headroom_bytes):
        assert receipt is actual and required==7*G and startup_headroom_bytes==NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES
        events.append("bind")
        return True
    grant=NativeCapacityGrant("fixture",cfg.context,cfg.kv,8*G,2560*M,"synthetic",bind) if shared else None
    with pytest.raises((RuntimeError,TimeoutError,InterruptedError)) as caught:
        rt.start(cancelled=lambda:cancelled[0],timeout=timeout,capacity_grant=grant)
    assert caught.value.preparation_reason==reason
    expected=(["bind"] if shared else [])+["entry"]
    if reason=="unclassified_failure":expected.append("synthetic_spawn_boundary")
    assert events==expected and samples==[0]*(2 if shared else 1)
    assert rt._temp is None and rt._process is None and rt._guard_stop is None
    assert rt.ready is None and rt._port is None and rt._key is None
    assert rt.resident_capacity_diagnostic(cfg.context)["reason"]=="native_context_unavailable"


@pytest.mark.parametrize("replacement_valid",[False,True])
def test_invalid_or_replaced_baseline_at_final_boundary_never_starts(monkeypatch,replacement_valid):
    cfg=br.BasaltConfig(Path("fake.exe"),Path("fake.py"),Path("fake.pack"),"fixture")
    rt=br.BasaltRuntime(cfg);now=100.
    actual=rg.ResourceSample(0,"GPU-fixture",4*G,12*G,16*G,0,20*G,20*G,now,oldest_observation_at=now)
    monkeypatch.setattr(br,"time",SimpleNamespace(monotonic=lambda:now))
    monkeypatch.setattr(rg,"time",SimpleNamespace(monotonic=lambda:now))
    monkeypatch.setattr(br,"sample_resources",lambda *_:actual)
    monkeypatch.setattr(br,"socket",SimpleNamespace(socket=FakeSocket))
    monkeypatch.setattr(rt,"_validate_config",lambda:None)
    monkeypatch.setattr(rt,"_plan",lambda *a,**k:{})
    def entry(*a,**kw):
        from dataclasses import replace
        rt._resource_guard.baseline=(replace(actual) if replacement_valid
                                     else replace(actual,oldest_observation_at=None))
        return {}
    monkeypatch.setattr(rt,"_entry",entry)
    monkeypatch.setattr(rt,"_spawn",lambda *_:pytest.fail("unknown final baseline cannot launch"))
    with pytest.raises(RuntimeError,match="resource_telemetry_unavailable"):
        rt.start(timeout=10.)
    assert rt._process is None


@pytest.mark.parametrize("state", ["zero", "child_alive", "missing_handle", "planner_child_alive"])
def test_shared_native_exit_only_carries_grant_after_exact_empty_jobs(monkeypatch, state):
    import json
    from unittest.mock import Mock
    cfg = br.BasaltConfig(Path("fake.exe"), Path("fake.py"), Path("fake.pack"), "fixture",
                          context=32768, kv="int8")
    rt = br.BasaltRuntime(cfg)
    now = 100.0
    actual = rg.ResourceSample(0, "GPU-fixture", 4*G, 12*G, 16*G, 0, 20*G, 20*G,
                               now, oldest_observation_at=now)
    monkeypatch.setattr(br, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(rg, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(br, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(br, "sample_resources", lambda _: actual)
    monkeypatch.setattr(br, "socket", SimpleNamespace(socket=FakeSocket))
    monkeypatch.setattr(br.psutil, "virtual_memory", lambda: SimpleNamespace(available=20*G))
    monkeypatch.setattr(rt, "_validate_config", lambda: None)
    monkeypatch.setattr(rt, "_entry", lambda *a, **k: {"model": "fixture"})
    monkeypatch.setattr(rt, "_capture_process_identity", lambda: None)
    monkeypatch.setattr(rt, "_start_resource_guard", lambda _: None)
    native = {"model": "fixture", "arch": "qwen4exp", "cards": [{"visible": 0, "smi": 0}],
              "memory": {"verdict": "ram", "context": cfg.context, "kv": cfg.kv,
                         "cards": [{"device": 0, "used": 7*G, "free": 12*G,
                                    "experts": {"count": 3000, "full": 10601, "bytes": 3*G},
                                    "kv": {"bytes": 2*G, "full": 2*G}}],
                         "host": {"expert_bytes": 3*G, "pinned": 0, "ple": 0,
                                  "pageable": 0, "available": 20*G}}}
    planner_handle, server_handle = object(), object()
    planner = SimpleNamespace(pid=31, poll=lambda: 0, returncode=0, _local_ai_job_handle=planner_handle)
    server = SimpleNamespace(pid=32, poll=lambda: 1, returncode=1, stdout=None,
                             _local_ai_job_handle=None if state == "missing_handle" else server_handle)
    spawned = []
    def spawn(args, output):
        if "--gpu-plan" in args:
            output.write(json.dumps(native).encode())
            spawned.append(planner)
            return planner
        spawned.append(server)
        return server
    monkeypatch.setattr(rt, "_spawn", spawn)
    empty = Mock(side_effect=lambda handle, **_: not (
        state == "child_alive" and handle is server_handle
        or state == "planner_child_alive" and handle is planner_handle))
    monkeypatch.setattr(br, "wait_job_object_empty", empty)
    closed = []
    def close_owned(pid, *, process_handle, grace_seconds):
        assert pid == process_handle.pid and process_handle is rt._process
        closed.append(process_handle)
        process_handle._local_ai_job_handle = None
        return True
    monkeypatch.setattr(br, "terminate_tree", close_owned)
    grant = NativeCapacityGrant("fixture", cfg.context, cfg.kv, 8*G, 2048*M, "lease",
                                lambda *a, **k: True)
    try:
        with pytest.raises(RuntimeError) as caught:
            rt.start(timeout=10, capacity_grant=grant)
        err = caught.value
        assert not getattr(err, "operation_not_started", False)
        assert getattr(err, "native_cleanup_grant", None) is (grant if state == "zero" else None)
        assert closed == ([planner, server] if state == "zero" else [] if state == "planner_child_alive" else [planner])
        assert spawned == ([planner] if state == "planner_child_alive" else [planner, server])
        if state in {"child_alive", "planner_child_alive"}:
            assert rt._process is (planner if state == "planner_child_alive" else server)
            assert err.preparation_reason == "owned_cleanup_unconfirmed"
        else:
            assert rt._process is None and err.preparation_reason == "owned_server_exited"
    finally:
        if rt._temp is not None:
            rt._temp.cleanup()  # synthetic temporary files only; no native process was started
