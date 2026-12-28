import json
import time
import threading
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from local_ai_hub.basalt_runtime import BasaltConfig,BasaltRuntime,GIB,MIB
from local_ai_hub.basalt_resource_guard import ResourceSample
from local_ai_hub import basalt_resource_guard, gpu_monitor
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.scheduler import AffinityScheduler,Job
from local_ai_hub.gpu_sharing import claim_shared_capacity


def config():return BasaltConfig(Path('fake.exe'),Path('fake-python.exe'),Path('fake-pack'), 'native-model',context=262144,kv='nvfp4',vram_reserve_mib=2560)


def native_runtime(monkeypatch, replies):
    runtime=BasaltRuntime(config());runtime._ready=object();runtime._process=Mock();runtime._process.poll.return_value=None;runtime._process_created_at=1.;runtime._port=12345
    runtime._elastic_capacity_requested=True;runtime._elastic_start_reserve_mib=2560
    calls=[]
    @contextmanager
    def opening(path,body,deadline,stopped,on_dispatch=None,owner_guard=None):
        assert owner_guard and owner_guard() and not stopped()
        calls.append((path,body));code,result=replies.pop(0)
        if on_dispatch:on_dispatch(time.monotonic())
        yield SimpleNamespace(status=code,read=lambda n:json.dumps(result).encode())
    monkeypatch.setattr(runtime,'_open',opening)
    return runtime,calls


def ok():return {'status':'ok','vram_free_mib':5120,'expert_cache_mib':2048.0,'expert_cache_full_mib':8000.0,'expert_slots':2000}

def applied(reserve=4608):return {'vram':{'pending':None,'error':None,'applied':{'reserve_mib':reserve,'at':123}}}

@pytest.mark.parametrize('bad',[(202,{'status':'pending'}),(200,{'status':'asleep'}),(200,{'status':'ok'}),(200,{'status':'not loaded'})])
def test_native_unconfirmed_control_never_retries_or_claims(monkeypatch,bad):
    runtime,calls=native_runtime(monkeypatch,[bad]); deadline=time.monotonic()+2
    assert runtime.request_elastic_vram_reserve(4608,observed_free_bytes=3*GIB,deadline=deadline,idle_guard=lambda:True) is None
    assert calls==[('/v1/vram',{'reserve_mib':4608})]
    assert runtime.request_elastic_vram_reserve(5120,observed_free_bytes=2*GIB,deadline=deadline,idle_guard=lambda:True) is None
    assert len(calls)==1

@pytest.mark.parametrize('status',[{'vram':{'pending':{},'error':None,'applied':{'reserve_mib':4608}}},applied(4096),{'vram':{'pending':None,'error':'failed','applied':{'reserve_mib':4608}}}])
def test_native_requires_exact_applied_status(monkeypatch,status):
    runtime,calls=native_runtime(monkeypatch,[(200,ok()),(200,status)])
    assert runtime.request_elastic_vram_reserve(4608,observed_free_bytes=3*GIB,deadline=time.monotonic()+2,idle_guard=lambda:True) is None
    assert calls==[('/v1/vram',{'reserve_mib':4608}),('/v1/status',None)]


def test_native_only_exact_idle_and_confirmed_receipt(monkeypatch):
    runtime,calls=native_runtime(monkeypatch,[(200,ok()),(200,applied())]); deadline=time.monotonic()+2
    assert runtime.request_elastic_vram_reserve(4608,observed_free_bytes=3*GIB,deadline=deadline,idle_guard=lambda:False) is None
    assert calls==[]
    result=runtime.request_elastic_vram_reserve(4608,observed_free_bytes=3*GIB,deadline=deadline,idle_guard=lambda:True)
    assert result['status']=='applied' and result['reserve_mib']==4608 and 'reclaimed_bytes' not in result
    assert runtime.request_elastic_vram_reserve(4608,observed_free_bytes=3*GIB,deadline=deadline,idle_guard=lambda:True) is None
    assert len(calls)==2


def scheduler(tmp_path,monkeypatch,*,after_free=5*GIB,after_uuid='GPU-12345678-1234',response=True):
    store=ExternalGpuReservationStore(tmp_path/'gpu')
    aux=store.acquire_capacity_lease(owner='preprocess-runtime:test',requested_bytes=5*GIB,total_bytes=16*GIB,available_bytes=14*GIB)
    aux=store.reconcile_preprocessing_capacity_lease(aux,3*GIB,time.time());assert aux
    runtime=SimpleNamespace(ready=object(),_elastic_capacity_requested=True,_elastic_start_reserve_mib=2560,_elastic_last_applied_reserve_mib=0,resident_capacity_available=lambda context:True,_resource_guard=SimpleNamespace(baseline=ResourceSample(0,'GPU-12345678-1234',13*GIB,3*GIB,16*GIB,0,20*GIB,20*GIB,time.monotonic())))
    provider=SimpleNamespace(route=SimpleNamespace(logical_model='native-model',native=config()),runtime=runtime)
    s=AffinityScheduler.__new__(AffinityScheduler);s._external_gpu_store=store;s._cond=threading.Condition();s._ready_native_provider=lambda:provider
    s._inflight=0;s._switching=False;s._gpu_prepare_in_progress=False;s._background_gpu_lease=False;s._internal_gpu_digest=None;s._internal_gpu_uncertain=False;s._running=True
    s._active_model='native-model';s._active_since=1.;s._foreground_generation=1;s._pending=[];s._inflight_jobs={};s._preparing_gpu_job=None
    controls=[];samples=[]
    def control(reserve,**kwargs):
        assert kwargs['idle_guard']() and s._gpu_prepare_in_progress
        controls.append(reserve)
        return {'status':'applied','reserve_mib':reserve} if response else None
    runtime.request_elastic_vram_reserve=control
    def sample(index):
        samples.append(index);before=len(samples)==1;free=3*GIB if before else after_free
        return ResourceSample(0,'GPU-12345678-1234' if before else after_uuid,16*GIB-free,free,16*GIB,0,20*GIB,20*GIB,time.monotonic())
    monkeypatch.setattr(basalt_resource_guard,'sample_resources',sample)
    return s,store,aux,controls,samples


def test_native_idle_reclaim_physical_sample_then_one_atomic_aux_claim(tmp_path,monkeypatch):
    s,store,aux,controls,samples=scheduler(tmp_path,monkeypatch)
    telemetry=[]
    monkeypatch.setattr(gpu_monitor,'get_gpu_telemetry',lambda **kw:telemetry.append(kw) or {'available':True,'timestamp':time.time(),'vendor':'nvidia','vram_total_mb':16384,'vram_available_mb':3072,'capacity_gpu_index':0,'capacity_gpu_identity':gpu_monitor.gpu_capacity_identity('GPU-12345678-1234')})
    claim=claim_shared_capacity(store,GIB,{},'embedding',ordinary_cuda=True,native_floor=s.native_auxiliary_capacity_floor,native_reclaim=s.prepare_native_auxiliary_capacity)
    assert isinstance(claim,tuple) and claim[0].startswith('capacity:')
    # Base2.5GiB + new1GiB + existing unallocated1GiB, NOT existing resident3GiB.
    assert controls==[4608] and samples==[0,0] and len(telemetry)==1
    assert aux in store.capacity_snapshot()['leases'] and len(store.capacity_snapshot()['leases'])==2
    assert not s._gpu_prepare_in_progress

@pytest.mark.parametrize('params',[{'after_free':4*GIB},{'after_uuid':'GPU-87654321-4321'},{'response':False}])
def test_native_idle_control_no_claim_on_unconfirmed_physical_fit(tmp_path,monkeypatch,params):
    s,store,aux,controls,samples=scheduler(tmp_path,monkeypatch,**params)
    monkeypatch.setattr(gpu_monitor,'get_gpu_telemetry',lambda **kw:{'available':True,'timestamp':time.time(),'vram_total_mb':16384,'vram_available_mb':3072,'capacity_gpu_index':0,'capacity_gpu_identity':gpu_monitor.gpu_capacity_identity('GPU-12345678-1234')})
    assert claim_shared_capacity(store,GIB,{},'embedding',ordinary_cuda=True,native_floor=s.native_auxiliary_capacity_floor,native_reclaim=s.prepare_native_auxiliary_capacity) is False
    assert controls==[4608] and store.capacity_snapshot()['leases']==[aux] and not s._gpu_prepare_in_progress


def test_active_generation_never_native_resize_and_protected_floor_once(tmp_path,monkeypatch):
    s,store,aux,controls,samples=scheduler(tmp_path,monkeypatch);s._inflight=1
    assert s.prepare_native_auxiliary_capacity(GIB) is None and not controls and not samples
    assert s.native_auxiliary_capacity_floor()==2560*MIB
    j=Job(id=1,model='native-model',source='test',priority=3,execute=lambda:{'success':True})
    j.gpu_capacity_lease={'lease_id':'test'};j.admission={'native_reserved_free_bytes':2560*MIB};s._inflight_jobs={1:j}
    assert s.native_auxiliary_capacity_floor()==0


def test_floor_does_not_inflate_measured_resident_credit(tmp_path):
    store=ExternalGpuReservationStore(tmp_path/'gpu')
    aux=store.acquire_capacity_lease(owner='preprocess-runtime:test',requested_bytes=5*GIB,total_bytes=16*GIB,available_bytes=14*GIB)
    aux=store.reconcile_preprocessing_capacity_lease(aux,3*GIB,time.time());assert aux
    # 3 GiB credit is inconsistent with real occupied2GiB, even with separate reserve2GiB.
    assert store.acquire_capacity_lease(owner='auxiliary-share:embedding:test',requested_bytes=9*GIB,total_bytes=16*GIB,
      available_bytes=14*GIB,protected_free_bytes=2*GIB,free_sample_timestamp=time.time(),require_unreserved=True) is None
    assert store.capacity_snapshot()['leases']==[aux]

def test_private_native_control_uses_exact_owned_transport(monkeypatch):
    runtime=BasaltRuntime(config());runtime._ready=object();runtime._process=Mock();runtime._process.poll.return_value=None
    runtime._process_created_at=1.0;runtime._port=12345;runtime._key='synthetic-key';runtime._elastic_capacity_requested=True;runtime._elastic_start_reserve_mib=2560
    monkeypatch.setattr(runtime,'_owns_listener',lambda:True)
    calls=[]
    @contextmanager
    def transport(request,deadline,stopped,before_send,on_dispatch=None):
        path=request.full_url.rsplit('/',1)[1];before_send(request.full_url,('127.0.0.1',12345))
        if on_dispatch:on_dispatch(time.monotonic())
        calls.append((path,json.loads(request.data) if request.data else None))
        yield SimpleNamespace(status=200,read=lambda n:json.dumps(ok() if path=='vram' else applied()).encode())
    @contextmanager
    def no_cancel(*args):yield
    monkeypatch.setattr('local_ai_hub.basalt_runtime._open_interruptible_response',transport)
    monkeypatch.setattr('local_ai_hub.basalt_runtime._cancel_response_on_stop',no_cancel)
    with pytest.raises(ValueError):runtime.request_json('/v1/status')
    with pytest.raises(ValueError):runtime.request_json('/v1/vram',{'reserve_mib':4608})
    assert calls==[]
    result=runtime.request_elastic_vram_reserve(4608,observed_free_bytes=3*GIB,deadline=time.monotonic()+2,idle_guard=lambda:True)
    assert result and calls==[('vram',{'reserve_mib':4608}),('status',None)]

def test_wired_auxiliary_wrong_device_never_claims_or_controls(tmp_path,monkeypatch):
    s,store,aux,controls,samples=scheduler(tmp_path,monkeypatch)
    monkeypatch.setattr(gpu_monitor,'get_gpu_telemetry',lambda **kw:{'available':True,'timestamp':time.time(),'vram_total_mb':16384,'vram_available_mb':12000,'capacity_gpu_index':1,'capacity_gpu_identity':gpu_monitor.gpu_capacity_identity('GPU-87654321-4321')})
    assert claim_shared_capacity(store,GIB,{},'embedding',ordinary_cuda=True,native_floor=s.native_auxiliary_capacity_floor,native_reclaim=s.prepare_native_auxiliary_capacity) is False
    assert not controls and not samples and store.capacity_snapshot()['leases']==[aux]


def test_native_guard_device_replacement_and_foreground_drift_no_claim(tmp_path,monkeypatch):
    s,store,aux,controls,samples=scheduler(tmp_path,monkeypatch)
    runtime=s._ready_native_provider().runtime
    runtime._resource_guard.baseline=replace(runtime._resource_guard.baseline,gpu_uuid='GPU-87654321-4321')
    assert s.prepare_native_auxiliary_capacity(GIB) is None and not controls and samples==[0]
    runtime._resource_guard.baseline=replace(runtime._resource_guard.baseline,gpu_uuid='GPU-12345678-1234')
    samples.clear()
    runtime.request_elastic_vram_reserve=lambda reserve,**kw: (setattr(s,'_foreground_generation',2) or {'status':'applied','reserve_mib':reserve})
    assert s.prepare_native_auxiliary_capacity(GIB) is None and samples==[0]
    assert store.capacity_snapshot()['leases']==[aux] and not s._gpu_prepare_in_progress


def test_native_resize_marker_blocks_exclusive_background_start(tmp_path,monkeypatch):
    s,store,aux,controls,samples=scheduler(tmp_path,monkeypatch)
    s._external_gpu_reserved=lambda:False;s._capacity_sharing_active=lambda:False;s._native_resize_owner=object()
    s._claim_internal_gpu=lambda:pytest.fail('no exclusive background admission during native resize')
    assert s.acquire_background_gpu(0) is False
