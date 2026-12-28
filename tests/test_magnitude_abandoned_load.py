"""Actual scheduler and durable capacity lease; no process starts or model weights."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
import time
from types import SimpleNamespace
import pytest
from local_ai_hub import magnitude_provider as native
from local_ai_hub.basalt_resource_guard import ResourceSample
from local_ai_hub.basalt_runtime import GIB
from local_ai_hub.gpu_monitor import gpu_capacity_identity
from local_ai_hub.scheduler import AffinityScheduler, SchedulerCancelledError
from tests.scheduler_fixture_support import fresh_gpu_resource
from test_magnitude_provider import route
from test_magnitude_runtime_integration import _runtime

UUID="GPU-12345678-1234-1234-1234-123456789abc"


@pytest.fixture
def setup(route, monkeypatch):
    runtime=_runtime(route,monkeypatch)
    config=runtime.config
    config["scheduler"]={"max_parallel":1,"max_queue":8,"switch_cooldown_seconds":0}
    def resource(**kw):
        return fresh_gpu_resource(vendor="nvidia",backend="cuda",timestamp=time.time(),
            capacity_gpu_index=0,capacity_gpu_identity=gpu_capacity_identity(UUID),
            host_ram_total_bytes=32*GIB,host_ram_available_bytes=24*GIB,
            host_ram_sample_timestamp=time.time())
    monkeypatch.setattr(runtime,"resource_status",resource,raising=False)
    calls=[];loaded=Event();finish_prepare=Event();finish_prepare.set();closed=Event()
    state={"fail_close":False,"scheduler":None,"service":None}
    class Guard:
        instance_id="fixture-owned"
        def __init__(self):self.valid=True
        def __call__(self,_peer):return self.valid
    class Service:
        def __init__(self,**kw):
            assert kw["admission_valid"]()
            self.guard=Guard();self.grant=None;state["service"]=self
            calls.append("construct")
        def start(self):calls.append("start")
        def wait_listener(self,**kw):pass
        def inspect_protocol(self,**kw):pass
        def find_local_model(self,*a,**kw):return "local:fixture"
        def configure_context(self,*a,**kw):pass
        def plan_load(self,*a,**kw):return "plan"
        def ensure_instance(self,plan,*,grant,**kw):
            sample=ResourceSample(0,UUID,4*GIB,20*GIB,24*GIB,0,24*GIB,24*GIB,time.monotonic())
            assert grant.bind(grant.model_budget_bytes,sample)
            self.grant=grant;calls.append("load")
            return {"id":"owned-instance","modelId":"local:fixture","lifecycle":{"_tag":"Ready",
                 "device":{"backend":"cuda","id":"cuda:fixture"},"allocation":{"contextWindowTokens":route.context}}}
        def close(self,*,timeout=10):
            calls.append("close")
            # Native close must not run while holding the scheduler condition:
            # other native guard callbacks may need it to inspect this lease.
            assert not state["scheduler"]._cond._is_owned()
            assert self.grant is not None and self.grant.valid(), "lease was released before owned child cleanup"
            if state["fail_close"]:raise RuntimeError("synthetic cleanup unconfirmed")
            self.guard.valid=False;closed.set()
    monkeypatch.setattr(native,"MagnitudeOwnedService",Service)
    monkeypatch.setattr(native,"inspect_magnitude_candidate",lambda *a,**k:{"model_bytes":8,"model_sha256":route.sha256,
                         "executable_sha256":"c"*64,"manifest_sha256":"d"*64})
    original=runtime.prepare_model
    def prepare(*args,**kwargs):
        result=original(*args,**kwargs)
        loaded.set()
        assert finish_prepare.wait(3)
        return result
    monkeypatch.setattr(runtime,"prepare_model",prepare)
    # Synthetic fresh GPU observation only; real scheduler and durable store
    # still claim, bind, dispatch and release the exact native capacity lease.
    return runtime,config,calls,loaded,finish_prepare,closed,state


def wait_cleaned(scheduler,closed,provider,*,failure=False):
    store=scheduler._external_gpu_store
    assert store is not None
    if failure:
        with scheduler._cond:
            assert scheduler._cond.wait_for(lambda: scheduler._internal_gpu_uncertain,timeout=2)
        assert not closed.is_set() and provider.service is not None
        assert len(store.capacity_snapshot()["leases"])==1
    else:
        assert closed.wait(2), "owned native child was never closed"
        end=time.monotonic()+2
        while time.monotonic()<end and store.capacity_snapshot()["leases"]:time.sleep(.01)
        assert provider.service is None and store.capacity_snapshot()["leases"]==[]


@pytest.mark.parametrize("fail_close", [False,True])
def test_executor_submission_failure_closes_owned_child_before_lease_release(route,setup,fail_close):
    runtime,config,calls,loaded,finish,closed,state=setup
    state["fail_close"]=fail_close
    pool=SimpleNamespace(category_limits={"inference":1},submit=lambda *a,**k:(_ for _ in ()).throw(RuntimeError("synthetic executor refused")))
    scheduler=AffinityScheduler(runtime,config,execution_pool=pool);state["scheduler"]=scheduler
    try:
        result=scheduler.submit(route.model,source="test",execute=lambda:pytest.fail("never dispatch"),wait_timeout=4)
        assert loaded.is_set() and "load" in calls, result
        assert result["success"] is False
        wait_cleaned(scheduler,closed,runtime.magnitude,failure=fail_close)
        assert calls.count("close")==1
    finally:
        finish.set();scheduler.close()


@pytest.mark.parametrize("fail_close", [False,True])
def test_caller_cancels_after_native_load_before_preparation_returns(route,setup,fail_close):
    runtime,config,calls,loaded,finish,closed,state=setup
    state["fail_close"]=fail_close;finish.clear();cancel=Event()
    scheduler=AffinityScheduler(runtime,config);state["scheduler"]=scheduler
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(scheduler.submit,route.model,source="test",execute=lambda:pytest.fail("never dispatch"),
                               wait_timeout=4,cancel_event=cancel)
            assert loaded.wait(3),repr(future.exception()) if future.done() else "load never reached"
            assert len(scheduler._external_gpu_store.capacity_snapshot()["leases"])==1
            cancel.set()
            with pytest.raises(SchedulerCancelledError):future.result(timeout=2)
            assert len(scheduler._external_gpu_store.capacity_snapshot()["leases"])==1
            finish.set()
            wait_cleaned(scheduler,closed,runtime.magnitude,failure=fail_close)
        assert calls.count("close")==1
    finally:
        finish.set();scheduler.close()


def test_two_same_model_calls_each_own_exact_load_and_never_overlap(route,setup):
    runtime,config,calls,loaded,finish,closed,state=setup
    config["scheduler"]["max_parallel"]=2
    config["model_execution"]={"generic":{"parallel":2}}
    scheduler=AffinityScheduler(runtime,config);state["scheduler"]=scheduler
    first=Event();release=Event();second=Event();leases=[]
    def run_first():
        leases.append(runtime.magnitude.grant.lease_id)
        first.set();assert release.wait(3)
        return {"success":True,"_lah_backend_completed":True}
    def run_second():
        leases.append(runtime.magnitude.grant.lease_id)
        second.set();return {"success":True,"_lah_backend_completed":True}
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(scheduler.submit,route.model,source="test-1",execute=run_first,wait_timeout=5)
            assert first.wait(3),repr(a.exception()) if a.done() else "first not dispatched"
            b=pool.submit(scheduler.submit,route.model,source="test-2",execute=run_second,wait_timeout=5)
            assert not second.wait(.2),"second job entered the first job's native generation"
            assert calls.count("load")==1 and len(scheduler._external_gpu_store.capacity_snapshot()["leases"])==1
            release.set()
            assert a.result(timeout=3)["success"] is True
            br=b.result(timeout=3);assert br["success"] is True, (br,calls,scheduler._external_gpu_store.capacity_snapshot())
        assert calls.count("load")==calls.count("close")==2 and len(set(leases))==2
        assert scheduler._external_gpu_store.capacity_snapshot()["leases"]==[] and runtime.magnitude.service is None
    finally:
        release.set();scheduler.close()


@pytest.mark.parametrize("drift", ["provider","service","grant","lease_generation"])
def test_executor_failure_with_replacement_never_closes_or_releases_old_owner(route,setup,drift):
    runtime,config,calls,loaded,finish,closed,state=setup
    original=runtime.magnitude; foreign=[]
    def executor_refused(_category,_fn,job):
        assert original.service is not None
        if drift=="provider":
            replacement=native.MagnitudeProvider(route);replacement.service=SimpleNamespace(close=lambda **kw:foreign.append("closed"))
            replacement.grant=replace(original.grant)
            runtime.magnitude=replacement
        elif drift=="service":
            original.service=SimpleNamespace(close=lambda **kw:foreign.append("closed"))
        elif drift=="grant":
            original.grant=replace(original.grant)
        else:
            job.gpu_capacity_lease={**job.gpu_capacity_lease,"generation":"foreign-generation"}
        raise RuntimeError("synthetic executor refused")
    scheduler=AffinityScheduler(runtime,config,execution_pool=SimpleNamespace(category_limits={"inference":1},submit=executor_refused));state["scheduler"]=scheduler
    try:
        result=scheduler.submit(route.model,source="test",execute=lambda:pytest.fail("never dispatch"),wait_timeout=4)
        assert loaded.is_set() and result["success"] is False and result["cleanup_unconfirmed"] is True
        assert result["outcome_unknown"] is True and result["retryable"] is False
        assert scheduler._internal_gpu_uncertain and len(scheduler._external_gpu_store.capacity_snapshot()["leases"])==1
        assert not foreign and "close" not in calls and not closed.is_set()
    finally:scheduler.close()


def test_exact_child_cleanup_but_release_failure_keeps_durable_lease(route,setup,monkeypatch):
    runtime,config,calls,loaded,finish,closed,state=setup
    pool=SimpleNamespace(category_limits={"inference":1},submit=lambda *a,**k:(_ for _ in ()).throw(RuntimeError("synthetic executor refused")))
    scheduler=AffinityScheduler(runtime,config,execution_pool=pool);state["scheduler"]=scheduler
    monkeypatch.setattr(scheduler,"release_gpu_capacity_lease",lambda *args:False)
    try:
        result=scheduler.submit(route.model,source="test",execute=lambda:pytest.fail("never dispatch"),wait_timeout=4)
        assert closed.is_set() and runtime.magnitude.service is None
        assert calls.count("close")==1 and len(scheduler._external_gpu_store.capacity_snapshot()["leases"])==1
        assert scheduler._internal_gpu_uncertain and result["cleanup_unconfirmed"] is True and not result["retryable"]
        assert scheduler.active_model() is None
    finally:scheduler.close()


def test_caller_cancels_prepared_pending_native_job(route,setup,monkeypatch):
    runtime,config,calls,loaded,finish,closed,state=setup
    scheduler=AffinityScheduler(runtime,config);state["scheduler"]=scheduler
    blocked=Event();cancel=Event();original=scheduler._claim_job_capacity
    def claim(job):
        if loaded.is_set() and job.gpu_capacity_lease is not None and scheduler._preparing_gpu_job is None:
            blocked.set();return False
        return original(job)
    monkeypatch.setattr(scheduler,"_claim_job_capacity",claim)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(scheduler.submit,route.model,source="test",execute=lambda:pytest.fail("never dispatch"),wait_timeout=4,cancel_event=cancel)
            assert blocked.wait(3),repr(future.exception()) if future.done() else "not prepared pending"
            cancel.set()
            with pytest.raises(SchedulerCancelledError):future.result(timeout=2)
            wait_cleaned(scheduler,closed,runtime.magnitude)
        assert calls.count("close")==1
    finally:scheduler.close()


def test_prepared_background_owner_cleans_up_to_admit_foreground(route,setup):
    runtime,config,calls,loaded,finish,closed,state=setup
    config["preprocessing"]={"idle_grace_seconds":0,"model_switch_idle_seconds":0}
    finish.clear();foreground=Event()
    scheduler=AffinityScheduler(runtime,config);state["scheduler"]=scheduler
    def execute_foreground():
        assert calls.count("close")==1, "foreground must own a separately prepared native generation"
        foreground.set();return {"success":True,"_lah_backend_completed":True}
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            bg=pool.submit(scheduler.submit,route.model,source="test-bg",background=True,execute=lambda:pytest.fail("displaced background dispatched"),wait_timeout=5)
            assert loaded.wait(3),repr(bg.exception()) if bg.done() else "background load missing"
            fg=pool.submit(scheduler.submit,route.model,source="test-fg",execute=execute_foreground,wait_timeout=5)
            with scheduler._cond:
                assert scheduler._cond.wait_for(lambda:any(not j.background for j in scheduler._pending),timeout=2)
            finish.set()
            br=bg.result(timeout=3);fr=fg.result(timeout=3)
            assert br["success"] is False and br["operation_not_started"] is True and fr["success"] is True, (br,fr,calls)
            assert foreground.is_set()
        assert calls.count("load")==calls.count("close")==2
        assert scheduler._external_gpu_store.capacity_snapshot()["leases"]==[]
    finally:finish.set();scheduler.close()


def test_actual_transport_refuses_same_alias_replacement_inside_owned_job(route,setup):
    runtime,config,calls,loaded,finish,closed,state=setup
    scheduler=AffinityScheduler(runtime,config);state["scheduler"]=scheduler
    old=runtime.magnitude;foreign=[]
    def execute():
        replacement=native.MagnitudeProvider(route)
        replacement.service=SimpleNamespace(stream_opener=lambda:pytest.fail("replacement physical stream"),close=lambda **kw:foreign.append("closed"))
        replacement.grant=replace(old.grant);replacement.native_id="local:foreign";replacement.instance={}
        runtime.magnitude=replacement
        return runtime.request_stream("/api/generate",{"model":route.model,"prompt":"Synthetic","options":{"num_predict":3}},lambda _s:None)
    try:
        result=scheduler.submit(route.model,source="test",execute=execute,wait_timeout=4)
        assert result["success"] is False and result["error_code"]=="magnitude_job_owner_changed",result
        assert result["outcome_unknown"] is True and result["cleanup_unconfirmed"] is True
        assert not foreign and calls.count("close")==0
        assert len(scheduler._external_gpu_store.capacity_snapshot()["leases"])==1
    finally:scheduler.close()


def test_scheduler_shutdown_after_owned_load_drains_before_release(route,setup):
    runtime,config,calls,loaded,finish,closed,state=setup
    finish.clear();scheduler=AffinityScheduler(runtime,config);state["scheduler"]=scheduler
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(scheduler.submit,route.model,source="test",execute=lambda:pytest.fail("never dispatch"),wait_timeout=5)
            assert loaded.wait(3),repr(future.exception()) if future.done() else "load never reached"
            scheduler.close()
            assert len(scheduler._external_gpu_store.capacity_snapshot()["leases"])==1
            finish.set()
            assert future.result(timeout=3)["success"] is False
            wait_cleaned(scheduler,closed,runtime.magnitude)
        assert calls.count("close")==1
    finally:finish.set();scheduler.close()


def test_actual_provider_transport_refuses_same_provider_replaced_service(route,setup):
    runtime,config,calls,loaded,finish,closed,state=setup
    scheduler=AffinityScheduler(runtime,config);state["scheduler"]=scheduler
    old=runtime.magnitude;foreign=[]
    def execute():
        old.service=SimpleNamespace(stream_opener=lambda:pytest.fail("replacement physical stream"),close=lambda **kw:foreign.append("closed"))
        return runtime.request_stream("/api/generate",{"model":route.model,"prompt":"Synthetic","options":{"num_predict":3}},lambda _s:None)
    try:
        result=scheduler.submit(route.model,source="test",execute=execute,wait_timeout=4)
        assert result["success"] is False and result["error_code"]=="magnitude_job_owner_changed",result
        assert result["outcome_unknown"] is True and result["cleanup_unconfirmed"] is True
        assert not foreign and calls.count("close")==0
        assert len(scheduler._external_gpu_store.capacity_snapshot()["leases"])==1
    finally:scheduler.close()
