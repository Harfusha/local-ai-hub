import time
import threading
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import pytest
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.scheduler import AffinityScheduler,Job
from local_ai_hub.basalt_runtime import BasaltConfig,BasaltRuntime,GIB,MIB
from local_ai_hub.basalt_capacity import NativeCapacityGrant,scoped_native_capacity_grant,current_native_capacity_grant,NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES
from local_ai_hub.basalt_resource_guard import ResourceSample
from local_ai_hub.gpu_monitor import gpu_capacity_identity


def cfg():
    return BasaltConfig(Path('fake.exe'),Path('fake-python.exe'),Path('fake-pack'), 'native-model',context=262144,kv='nvfp4',vram_reserve_mib=2560)


def setup(tmp_path,*,has_resident=True,resident_uuid='GPU-12345678-1234'):
    store=ExternalGpuReservationStore(tmp_path/'gpu')
    if has_resident:
        # Only a resident lease proven on the same physical GPU contributes
        # existing allocation credit to the next measured capacity sample.
        identity=gpu_capacity_identity(resident_uuid) if resident_uuid is not None else None
        aux=store.acquire_capacity_lease(owner='preprocess-runtime:test',requested_bytes=5*GIB,total_bytes=16*GIB,available_bytes=14*GIB,capacity_gpu_identity=identity)
        aux=store.reconcile_preprocessing_capacity_lease(aux,3*GIB,time.time(),capacity_gpu_identity=identity);assert aux is not None
    else:aux=None
    s=AffinityScheduler.__new__(AffinityScheduler);s._external_gpu_store=store;s._internal_gpu_digest=None
    s._cpu_model_leases={};s._native_cold_shared_config=lambda job:cfg();s._cond=threading.Condition()
    s._admission=lambda **kw:{'state':'accepted','vram_admission':'adaptive','vram_estimate_source':'runner_adaptive_moe_fit','vram_budget_bytes':16*GIB,'vram_available_bytes':11*GIB if has_resident else 14*GIB,'vram_sample_timestamp':time.time(),'capacity_gpu_index':0,'capacity_gpu_identity':gpu_capacity_identity('GPU-12345678-1234')}
    j=Job(id=1,model='native-model',source='test',priority=3,execute=lambda:{'success':True})
    s._preparing_gpu_job=j;return s,j,store,aux

@pytest.mark.parametrize('has_resident',[False,True])
def test_native_planning_claim_then_exact_bind(tmp_path,has_resident):
    s,j,store,aux=setup(tmp_path,has_resident=has_resident)
    assert s._claim_job_capacity(j)
    expected=(10 if has_resident else 14)*GIB
    assert j.gpu_capacity_lease['requested_bytes']==expected
    grant=s._native_capacity_grant(j);assert grant.model_budget_bytes==expected-2560*MIB
    assert grant.context_tokens==262144 and grant.kv=='nvfp4'
    with scoped_native_capacity_grant(grant):assert current_native_capacity_grant('native-model') is grant
    assert current_native_capacity_grant() is None
    sample=ResourceSample(0,'GPU-12345678-1234',5*GIB,11*GIB,16*GIB,0,20*GIB,20*GIB,time.monotonic())
    assert grant.bind(7*GIB,sample)
    assert j.gpu_capacity_lease['requested_bytes']==7*GIB+2560*MIB
    if aux:assert aux in store.capacity_snapshot()['leases']
    assert store.capacity_snapshot()['reservation'] is None

@pytest.mark.parametrize("resident_uuid", [None, "GPU-87654321-4321"])
def test_legacy_or_foreign_gpu_residency_is_never_counted_for_native_fit(tmp_path,resident_uuid):
    s,j,store,aux=setup(tmp_path,resident_uuid=resident_uuid)
    assert s._claim_job_capacity(j)
    assert j.gpu_capacity_lease["requested_bytes"]==7*GIB
    grant=s._native_capacity_grant(j)
    assert grant.model_budget_bytes==7*GIB-2560*MIB
    before=store.capacity_snapshot()
    sample=ResourceSample(0,'GPU-12345678-1234',5*GIB,11*GIB,16*GIB,0,20*GIB,20*GIB,time.monotonic())
    assert not grant.bind(7*GIB,sample)
    assert store.capacity_snapshot()==before and aux in before["leases"]


def test_native_bind_refuses_new_pressure_or_stale_sample(tmp_path):
    s,j,store,aux=setup(tmp_path);assert s._claim_job_capacity(j)
    grant=s._native_capacity_grant(j);before=store.capacity_snapshot()
    sample=ResourceSample(0,'GPU-12345678-1234',10*GIB,6*GIB,16*GIB,0,20*GIB,20*GIB,time.monotonic())
    assert not grant.bind(7*GIB,sample);assert store.capacity_snapshot()==before
    assert not grant.bind(3*GIB,replace(sample,sampled_at=time.monotonic()-10));assert store.capacity_snapshot()==before
    assert not grant.bind(8*GIB,sample);assert store.capacity_snapshot()==before

def test_foreign_exclusive_cannot_bind(tmp_path):
    store=ExternalGpuReservationStore(tmp_path/'gpu');foreign=store.reserve('a'*64,owner='foreign',owner_vram_budget_bytes=16*GIB)
    assert foreign
    fake={'owner':'scheduler-job:1','lease_id':'fake','generation':'fake','requested_bytes':4*GIB,'reservation_generation':None}
    assert store.bind_scheduler_native_capacity_lease(fake,3*GIB,total_bytes=16*GIB,available_bytes=14*GIB,free_sample_timestamp=time.time()) is None
    assert store.read()['generation']==foreign['generation']


def test_native_plan_binds_before_spawn_and_preserves_context(tmp_path):
    rt=BasaltRuntime(cfg()); sample=ResourceSample(0,'GPU-12345678-1234',4*GIB,12*GIB,16*GIB,0,20*GIB,20*GIB,time.monotonic())
    guard=SimpleNamespace(baseline=sample)
    plan={'model':'native-pack','arch':'qwen4exp','cards':[{'visible':0,'smi':0}], 'memory':{'verdict':'ram','context':262144,'kv':'nvfp4','cards':[{'device':0,'used':7*GIB,'free':12*GIB,'experts':{'count':3000,'full':10601,'bytes':3*GIB},'kv':{'bytes':2*GIB,'full':2*GIB}}], 'host':{'expert_bytes':12*GIB,'pinned':500*MIB,'ple':0,'pageable':0,'available':20*GIB}}}
    events=[]
    def binder(required,s,*,startup_headroom_bytes):events.append(('bind',required,startup_headroom_bytes));assert s is sample;return False
    grant=NativeCapacityGrant('native-model',262144,'nvfp4',8*GIB,2560*MIB,'lease',binder)
    def fake_plan(*a,**kw):events.append(('plan',kw));return plan
    with patch.object(rt,'_validate_config'),patch('local_ai_hub.basalt_runtime.sample_resources',return_value=sample),patch.object(rt,'_plan',side_effect=fake_plan),patch.object(rt,'_prepare_resource_guard',return_value=guard),patch.object(rt,'_spawn') as spawn:
        with pytest.raises(RuntimeError):rt.start(timeout=10,capacity_grant=grant)
        spawn.assert_not_called()
    assert events==[('plan',{'reserve_mib':4608,'shared_model_budget':8*GIB-NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES,'elastic':True}),('bind',7*GIB,NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES)]


def test_device_identity_or_owner_drift_denies_native_bind(tmp_path):
    s,j,store,aux=setup(tmp_path);assert s._claim_job_capacity(j)
    grant=s._native_capacity_grant(j);before=store.capacity_snapshot()
    sample=ResourceSample(0,'GPU-87654321-4321',5*GIB,11*GIB,16*GIB,0,20*GIB,20*GIB,time.monotonic())
    assert not grant.bind(7*GIB,sample)
    s._preparing_gpu_job=None
    assert not grant.bind(7*GIB,replace(sample,gpu_uuid='GPU-12345678-1234'))
    assert store.capacity_snapshot()==before


def test_native_plan_replays_exact_expert_cap_elastic_and_context(tmp_path):
    rt=BasaltRuntime(cfg()); stamp=time.monotonic()
    sample=ResourceSample(0,'GPU-12345678-1234',4*GIB,12*GIB,16*GIB,0,20*GIB,20*GIB,stamp,oldest_observation_at=stamp)
    guard=SimpleNamespace(baseline=sample)
    plan={'model':'native-pack','arch':'qwen4exp','cards':[{'visible':0,'smi':0}], 'memory':{'verdict':'ram','context':262144,'kv':'nvfp4','cards':[{'device':0,'used':7*GIB,'free':12*GIB,'experts':{'count':3000,'full':10601,'bytes':3*GIB},'kv':{'bytes':2*GIB,'full':2*GIB}}], 'host':{'expert_bytes':12*GIB,'pinned':500*MIB,'ple':0,'pageable':0,'available':20*GIB}}}
    events=[]
    def binder(required,s,*,startup_headroom_bytes):events.append(('bind',required,startup_headroom_bytes));return True
    grant=NativeCapacityGrant('native-model',262144,'nvfp4',8*GIB,2560*MIB,'lease',binder)
    process=Mock(pid=1234);process.poll.return_value=None
    def spawn(args,output):
        events.append(('spawn',json.loads(Path(args[args.index('--config')+1]).read_text())['models'][0]));return process
    health={'service':'basalt','model':'native-model','loaded':True,'api_key':True,'max_context':262144}
    model={'id':'native-model','owned_by':'basalt','status':{'value':'loaded'},'context_length':262144,'basalt':{'gpu_ids':[0],'kv':'nvfp4'}}
    with patch.object(rt,'_validate_config'),patch('local_ai_hub.basalt_runtime.sample_resources',return_value=sample),patch.object(rt,'_plan',return_value=plan),patch.object(rt,'_prepare_resource_guard',return_value=guard),patch.object(rt,'_spawn',side_effect=spawn),patch.object(rt,'_capture_process_identity'),patch.object(rt,'_start_resource_guard'),patch.object(rt,'_owns_listener',return_value=True),patch.object(rt,'request_json',side_effect=[health,{'data':[model]}]),patch('local_ai_hub.basalt_runtime.terminate_tree',return_value=True):
        ready=rt.start(timeout=10,capacity_grant=grant);assert ready.context==262144 and rt._elastic_capacity_requested is True
        rt.close();assert rt._elastic_capacity_requested is False
    assert events[0]==('bind',7*GIB,NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES)
    entry=events[1][1]
    assert entry['expert-cache']==3000 and entry['vram-elastic'] is True and entry['max-context']==262144 and entry['kv']=='nvfp4'
    assert entry['vram-reserve-mib']==4608 and entry['resident-budget-gib']==cfg().resident_budget_gib


def test_gpu_monitor_identity_same_probe_not_raw(monkeypatch):
    from local_ai_hub import gpu_monitor as gm
    rows='RTX Test,12,2000,16384,40,55,14384,0,GPU-12345678-1234\nOther,0,100,8192,35,20,8092,1,GPU-87654321-4321\n'
    calls=[]
    monkeypatch.setattr(gm.shutil,'which',lambda name:'nvidia-smi')
    monkeypatch.setattr(gm.subprocess,'run',lambda cmd,**kw:calls.append(cmd) or SimpleNamespace(returncode=0,stdout=rows))
    first=gm._nvidia_live();assert len(calls)==1 and 'index,uuid' in calls[0][1]
    assert first['capacity_gpu_index']==0 and first['capacity_gpu_identity']==gpu_capacity_identity('GPU-12345678-1234')
    assert 'GPU-12345678-1234' not in str(first)
    rows=rows.replace('8092,1,','8092,0,')
    second=gm._nvidia_live();assert second['vram_available_mb']==14384.0 and 'capacity_gpu_identity' not in second

def test_cold_native_refit_ignores_only_historical_placement():
    from tests.test_resource_backpressure import _scheduler
    s=_scheduler(None,{'available':True,'telemetry_stale':False,'sample_age_seconds':0.0,'pressure_level':'nominal','context_budget_factor':1.0,'throttle_background':False,'vram_total_mb':16384,'vram_available_mb':8192},model_vram_estimates_bytes={'fast':12*GIB})
    s.runtime.adaptive_moe_fit_for_model=lambda *a,**kw:True
    s._model_vram_bytes['fast']=12*GIB
    try:
        s._native_cold_config_for_model=lambda model,background:cfg() if model=='fast' and not background else None
        cold=s._admission(background=False,model='fast',request_context_tokens=262144)
        assert cold['vram_admission']=='adaptive' and 'vram_incremental_required_bytes' not in cold
        too_long=s._admission(background=False,model='fast',request_context_tokens=262145)
        assert too_long['vram_admission']=='rejected' and too_long['vram_incremental_required_bytes']==12*GIB
        s._native_cold_config_for_model=lambda *a,**kw:None
        warm=s._admission(background=False,model='fast')
        assert warm['vram_admission']=='rejected' and warm['vram_incremental_required_bytes']==12*GIB
    finally:s.close()

@pytest.mark.parametrize('kind',['embedding','reranker'])
def test_new_preprocessing_cannot_attach_to_ordinary_exclusive(tmp_path,kind):
    store=ExternalGpuReservationStore(tmp_path/'gpu')
    record=store.reserve('a'*64,owner=f'{kind}:123:456',owner_vram_budget_bytes=16*GIB);assert record
    assert store.acquire_capacity_lease(owner='preprocess-runtime:test',requested_bytes=4*GIB,total_bytes=16*GIB,
        available_bytes=14*GIB,expected_reservation_generation=record['generation']) is None
    assert store.read()['generation']==record['generation'] and store.capacity_snapshot()['leases']==[]


def test_historic_idle_embedding_dependency_releases_only_exact_owner(tmp_path):
    now=[1000.0];store=ExternalGpuReservationStore(tmp_path/'gpu',clock=lambda:now[0])
    record=store.reserve('b'*64,owner='embedding:123:456',owner_vram_budget_bytes=16*GIB);assert record
    # Exact legacy schema from the historical embedding-bound/preprocessing-resident state.
    legacy={'lease_id':'legacy','generation':'legacy-generation','owner':'preprocess-runtime:test','requested_bytes':4*GIB,
        'resident_bytes':3*GIB,'resident_observed_at':now[0],'created_at':now[0],'reservation_generation':record['generation']}
    with store._locked():assert store._write_capacity_leases({'schema_version':1,'leases':[legacy]})
    assert store.renew(record['token_digest'],record['generation'],state='idle')
    now[0]+=120
    assert not store.reap_expired()
    assert not store.release_capacity_lease('legacy','other','legacy-generation')
    assert not store.release_capacity_lease('legacy','preprocess-runtime:test','other')
    assert store.acquire_capacity_lease(owner='preprocess-runtime:new',requested_bytes=GIB,total_bytes=16*GIB,
        available_bytes=12*GIB,expected_reservation_generation=record['generation']) is None
    assert store.capacity_snapshot()['leases']==[legacy]
    assert store.release_capacity_lease('legacy','preprocess-runtime:test','legacy-generation')
    assert store.read() is None and store.capacity_snapshot()['leases']==[]


def test_supported_opencode_preprocessing_attachment_unchanged(tmp_path):
    store=ExternalGpuReservationStore(tmp_path/'gpu')
    record=store.reserve('c'*64,owner='opencode:123:task',owner_vram_budget_bytes=16*GIB);assert record
    lease=store.acquire_capacity_lease(owner='preprocess-runtime:test',requested_bytes=4*GIB,total_bytes=16*GIB,
        available_bytes=14*GIB,expected_reservation_generation=record['generation'])
    assert lease and lease['reservation_generation']==record['generation']

@pytest.mark.parametrize('owns_fence',[False,True])
def test_unknown_device_identity_only_existing_owned_exclusive_fallback(tmp_path,owns_fence):
    s,j,store,aux=setup(tmp_path,has_resident=False)
    admission=s._admission();admission.pop('capacity_gpu_identity');s._admission=lambda **kw:dict(admission)
    s._claim_internal_gpu=lambda:True
    s._capacity_sharing_active=lambda:False
    # Native routes require an exact capacity grant and cannot use an exclusive fence.
    observations=[None, 'a'*64 if owns_fence else None]
    s._owned_internal_gpu_digest=lambda:observations.pop(0) if observations else None
    assert s._claim_job_capacity(j) is False
    assert j.gpu_capacity_lease is None

def test_native_bind_keeps_planned_and_startup_allowance_separate(tmp_path):
    s,j,store,aux=setup(tmp_path);assert s._claim_job_capacity(j)
    grant=s._native_capacity_grant(j);before=store.capacity_snapshot()
    sample=ResourceSample(0,'GPU-12345678-1234',5*GIB,11*GIB,16*GIB,0,20*GIB,20*GIB,time.monotonic())
    margin=NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES
    assert not grant.bind(grant.model_budget_bytes-margin+1,sample,startup_headroom_bytes=margin)
    assert not grant.bind(7*GIB,sample,startup_headroom_bytes=margin-1)
    assert store.capacity_snapshot()==before
    assert grant.bind(7*GIB,sample,startup_headroom_bytes=margin)
    assert j.gpu_capacity_lease['requested_bytes']==7*GIB+margin+2560*MIB
    assert j.admission['native_planned_vram_bytes']==7*GIB
    assert j.admission['native_startup_headroom_bytes']==margin
    assert j.admission['native_bound_vram_bytes']==7*GIB+margin
    assert aux in store.capacity_snapshot()['leases']


@pytest.mark.parametrize('free_delta',[0,-1,-1048575,-1048576,1048575])
def test_exact_old_negative_slack_and_new_bounded_launch(tmp_path,free_delta):
    # Actual old replay observation; corrected plan.used here is a synthetic
    # lower-count fixture, not a new native GPU measurement.
    free=14319906816; budget=10988197552; old_used=10784065792
    old_reserve=(free-old_used+MIB-1)//MIB
    assert old_reserve==3373 and free-old_reserve*MIB-old_used==-1005824
    margin=NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES; required=old_used-margin
    c=replace(cfg(),vram_cap_bytes=budget);rt=BasaltRuntime(c)
    stamp=time.monotonic()
    first=ResourceSample(0,'GPU-12345678-1234',16*GIB-free,free,16*GIB,0,20*GIB,20*GIB,stamp,oldest_observation_at=stamp)
    current=replace(first,vram_free_bytes=free+free_delta,vram_used_bytes=16*GIB-(free+free_delta))
    guard=SimpleNamespace(baseline=current)
    plan={'model':'native-pack','arch':'qwen4exp','cards':[{'visible':0,'smi':0}], 'memory':{'verdict':'ram','context':262144,'kv':'nvfp4','cards':[{'device':0,'used':required,'free':free,'experts':{'count':3900,'full':10601,'bytes':3*GIB},'kv':{'bytes':2*GIB,'full':2*GIB}}], 'host':{'expert_bytes':12*GIB,'pinned':500*MIB,'ple':0,'pageable':0,'available':20*GIB}}}
    events=[]
    def binder(used,sample,*,startup_headroom_bytes):
        events.append(('bind',used,startup_headroom_bytes,sample.vram_free_bytes));return True
    grant=NativeCapacityGrant('native-model',262144,'nvfp4',budget,2560*MIB,'lease',binder)
    def fake_plan(*a,**kw):events.append(('plan',kw));return plan
    process=Mock(pid=1234);process.poll.return_value=None
    def spawn(args,output):
        events.append(('spawn',json.loads(Path(args[args.index('--config')+1]).read_text())['models'][0],output));return process
    health={'service':'basalt','model':'native-model','loaded':True,'api_key':True,'max_context':262144}
    model={'id':'native-model','owned_by':'basalt','status':{'value':'loaded'},'context_length':262144,'basalt':{'gpu_ids':[0],'kv':'nvfp4'}}
    with patch.object(rt,'_validate_config'),patch('local_ai_hub.basalt_runtime.sample_resources',return_value=first),patch.object(rt,'_plan',side_effect=fake_plan),patch.object(rt,'_prepare_resource_guard',return_value=guard),patch.object(rt,'_spawn',side_effect=spawn),patch.object(rt,'_capture_process_identity'),patch.object(rt,'_start_resource_guard'),patch.object(rt,'_owns_listener',return_value=True),patch.object(rt,'request_json',side_effect=[health,{'data':[model]}]),patch('local_ai_hub.basalt_runtime.terminate_tree',return_value=True):
        assert rt.start(timeout=10,capacity_grant=grant).context==262144
        rt.close()
    assert events[0]==('plan',{'reserve_mib':3690,'shared_model_budget':budget-margin,'elastic':True})
    assert events[1]==('bind',required,margin,free+free_delta)
    entry=events[2][1];launch_cap=free+free_delta-entry['vram-reserve-mib']*MIB
    assert required+margin-(MIB-1)<=launch_cap<=required+margin<=budget
    assert entry['expert-cache']==3900 and entry['kv']=='nvfp4' and entry['max-context']==262144
    import subprocess
    assert events[2][2]==subprocess.PIPE


@pytest.mark.parametrize('drift',['one_byte_short','wrong_gpu','over_plan_budget'])
def test_shared_headroom_drift_fails_before_bind_or_launch(drift):
    rt=BasaltRuntime(cfg());margin=NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES
    first=ResourceSample(0,'GPU-12345678-1234',4*GIB,12*GIB,16*GIB,0,20*GIB,20*GIB,time.monotonic());required=7*GIB
    current=first
    if drift=='one_byte_short':
        new_free=required+margin+2560*MIB-1;current=replace(first,vram_free_bytes=new_free,vram_used_bytes=16*GIB-new_free)
    if drift=='wrong_gpu':current=replace(first,gpu_uuid='GPU-87654321-4321')
    if drift=='over_plan_budget':required=8*GIB-margin+1
    guard=SimpleNamespace(baseline=current)
    plan={'model':'native-pack','arch':'qwen4exp','cards':[{'visible':0,'smi':0}], 'memory':{'verdict':'ram','context':262144,'kv':'nvfp4','cards':[{'device':0,'used':required,'free':12*GIB,'experts':{'count':3000,'full':10601,'bytes':3*GIB},'kv':{'bytes':2*GIB,'full':2*GIB}}], 'host':{'expert_bytes':12*GIB,'pinned':500*MIB,'ple':0,'pageable':0,'available':20*GIB}}}
    binder=Mock(return_value=True);grant=NativeCapacityGrant('native-model',262144,'nvfp4',8*GIB,2560*MIB,'lease',binder)
    with patch.object(rt,'_validate_config'),patch('local_ai_hub.basalt_runtime.sample_resources',return_value=first),patch.object(rt,'_plan',return_value=plan),patch.object(rt,'_prepare_resource_guard',return_value=guard),patch.object(rt,'_spawn') as spawn:
        with pytest.raises(RuntimeError,match='native_shared_capacity_changed_before_launch'):rt.start(timeout=5,capacity_grant=grant)
        binder.assert_not_called();spawn.assert_not_called()


def test_startup_output_only_fixed_category_no_raw_or_after_ready():
    from local_ai_hub.basalt_runtime import _NativeStartupOutput
    import io
    import os
    secret=b'fixture-private-token-123'
    diagnostic=_NativeStartupOutput(io.BytesIO(b'prefix '+secret+b'\n'+b'expert-cache requested count does not fit '+secret+b'\n'))
    assert diagnostic.failure_detail()=='Basalt native expert cache capacity refused'
    assert diagnostic._tail==b'' and secret.decode() not in str(vars(diagnostic))
    diagnostic=_NativeStartupOutput(io.BytesIO(b'x'*_NativeStartupOutput._SCAN_LIMIT+b'CUDA out of memory\n'))
    assert diagnostic.failure_detail()=='Basalt owned server exited before readiness'
    reader,writer=os.pipe()
    reader=os.fdopen(reader,'rb',buffering=0);diagnostic=_NativeStartupOutput(reader)
    os.write(writer,secret);diagnostic.finish_startup();os.write(writer,b'CUDA out of memory '+secret+b'\n');os.close(writer)
    assert diagnostic.failure_detail()=='Basalt owned server exited before readiness'
    assert diagnostic._tail==b'' and secret.decode() not in str(vars(diagnostic))


@pytest.mark.parametrize("line,expected,reason", [
    (b"error: unknown option '--moe-cache-secret-path' private-value", "Basalt native launch option unsupported", "native_launch_option_unsupported"),
    (b"failed to load model /private/model-path private-value", "Basalt native model load failed", "native_model_load_failed"),
    (b"listen failed: address already in use private-value", "Basalt native listener bind failed", "native_listener_bind_failed"),
    (b"host allocation failed private-value", "Basalt native host allocation failed", "native_host_allocation_failed"),
])
def test_startup_output_classifies_common_owned_child_failures_without_raw_text(line, expected, reason):
    import io
    from local_ai_hub.basalt_runtime import _NativeStartupOutput, _safe_preparation_error

    diagnostic = _NativeStartupOutput(io.BytesIO(line + b"\n"))

    assert diagnostic.failure_detail() == expected
    assert _safe_preparation_error("native_readiness", RuntimeError(expected)).preparation_reason == reason
    assert b"private-value" not in diagnostic._tail
    assert "private-value" not in str(vars(diagnostic))


@pytest.mark.parametrize('delta',[0,-1,1])
def test_base_reserve_dominant_native_dry_replay_exact_low_free(delta):
    # Actual corrected native GPU-plan/replay measured on AdamPC (no serve):
    # 9494237184 free; dry reserve3072, used6272741632, expert count797;
    # replay reserve2561, exact count maintained, literal slack536092416.
    free=9494237184; budget=10988197552; required=6272741632; count=797
    margin=NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES;c=replace(cfg(),vram_cap_bytes=budget);rt=BasaltRuntime(c)
    stamp=time.monotonic()
    first=ResourceSample(0,'GPU-12345678-1234',16*GIB-free,free,16*GIB,0,20*GIB,20*GIB,stamp,oldest_observation_at=stamp)
    current=replace(first,vram_free_bytes=free+delta,vram_used_bytes=16*GIB-(free+delta));guard=SimpleNamespace(baseline=current)
    plan={'model':'native-pack','arch':'qwen4exp','cards':[{'visible':0,'smi':0}], 'memory':{'verdict':'ram','context':262144,'kv':'nvfp4','cards':[{'device':0,'used':required,'free':free,'experts':{'count':count,'full':10601,'bytes':3*GIB},'kv':{'bytes':2*GIB,'full':2*GIB}}], 'host':{'expert_bytes':12*GIB,'pinned':500*MIB,'ple':0,'pageable':0,'available':20*GIB}}}
    events=[]
    def binder(used,sample,*,startup_headroom_bytes):events.append(('bind',used,startup_headroom_bytes));return True
    grant=NativeCapacityGrant('native-model',262144,'nvfp4',budget,2560*MIB,'lease',binder)
    def fake_plan(*a,**kw):events.append(('plan',kw));return plan
    process=Mock(pid=1234);process.poll.return_value=None
    def spawn(args,output):events.append(('spawn',json.loads(Path(args[args.index('--config')+1]).read_text())['models'][0]));return process
    health={'service':'basalt','model':'native-model','loaded':True,'api_key':True,'max_context':262144}
    model={'id':'native-model','owned_by':'basalt','status':{'value':'loaded'},'context_length':262144,'basalt':{'gpu_ids':[0],'kv':'nvfp4'}}
    with patch.object(rt,'_validate_config'),patch('local_ai_hub.basalt_runtime.sample_resources',return_value=first),patch.object(rt,'_plan',side_effect=fake_plan),patch.object(rt,'_prepare_resource_guard',return_value=guard),patch.object(rt,'_spawn',side_effect=spawn),patch.object(rt,'_capture_process_identity'),patch.object(rt,'_start_resource_guard'),patch.object(rt,'_owns_listener',return_value=True),patch.object(rt,'request_json',side_effect=[health,{'data':[model]}]),patch('local_ai_hub.basalt_runtime.terminate_tree',return_value=True):
        assert rt.start(timeout=10,capacity_grant=grant).context==262144;rt.close()
    assert events[0]==('plan',{'reserve_mib':3072,'shared_model_budget':6273011712,'elastic':True})
    assert events[1]==('bind',required,margin)
    entry=events[2][1];cap=free+delta-entry['vram-reserve-mib']*MIB
    assert entry['expert-cache']==797 and entry['vram-reserve-mib']==2561
    assert cap-required==536092416+delta and cap<=required+margin<=free+delta-2560*MIB


@pytest.mark.parametrize('free_delta',[0,-1])
def test_native_plan_refuses_no_capacity_beyond_base_and_segment(free_delta):
    rt=BasaltRuntime(cfg());margin=NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES;free=2560*MIB+margin+free_delta
    sample=ResourceSample(0,'GPU-12345678-1234',16*GIB-free,free,16*GIB,0,20*GIB,20*GIB,time.monotonic())
    binder=Mock(return_value=True);grant=NativeCapacityGrant('native-model',262144,'nvfp4',8*GIB,2560*MIB,'lease',binder)
    with patch.object(rt,'_validate_config'),patch('local_ai_hub.basalt_runtime.sample_resources',return_value=sample),patch.object(rt,'_plan') as plan,patch.object(rt,'_spawn') as spawn:
        with pytest.raises(RuntimeError,match='native_shared_capacity_changed_before_launch'):rt.start(timeout=5,capacity_grant=grant)
        plan.assert_not_called();binder.assert_not_called();spawn.assert_not_called()
