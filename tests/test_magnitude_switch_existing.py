"""Synthetic ordinary resident-to-explicit Magnitude switch through real scheduler/store."""
from dataclasses import replace
from threading import Event
import time
import pytest
from local_ai_hub.basalt_capacity import current_native_capacity_grant
from local_ai_hub.basalt_runtime import GIB
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
from local_ai_hub.scheduler import AffinityScheduler, SchedulerTimeoutError, SchedulerAdmissionTimeoutError
from test_magnitude_abandoned_load import setup,route


def switch_context(route,setup,monkeypatch,known_active,*,max_loaded=1,available_mb=None,drift=None):
    runtime,config,calls,loaded,finish,closed,state=setup
    config['ollama']['enabled']=True
    config['scheduler']['max_loaded_models']=max_loaded
    config['scheduler']['model_vram_estimates_bytes']={'ordinary':2*GIB}
    if available_mb is not None:
        render=runtime.resource_status
        monkeypatch.setattr(runtime,'resource_status',lambda **kw:{**render(**kw),'vram_available_mb':available_mb})
    old={'name':'ordinary','model':'ordinary','backend':'ollama','endpoint_id':'synthetic-ordinary',
         'digest':'a'*64,'context_length':131072,'size_bytes':2*GIB,'vram_bytes':2*GIB,
         'cpu_bytes':0,'placement_observed':True}
    resident=[old.copy()]; observations={}; injected=[]
    def inventory(**kwargs):
        n=runtime.magnitude.inventory()
        scheduler=state['scheduler']
        grant=current_native_capacity_grant(route.model)
        if scheduler is not None and grant is not None and runtime.magnitude._candidate is not None and not injected:
            digest=scheduler._owned_internal_gpu_digest()
            observations['digest']=digest
            store=scheduler._external_gpu_store
            if drift=='dependent':
                injected.append(store.acquire_capacity_lease(owner='foreign-dependent',requested_bytes=GIB,
                    total_bytes=24*GIB,available_bytes=20*GIB,expected_internal_digest=digest))
                assert injected[0] is not None
            elif drift=='owner':
                injected.append(scheduler._internal_gpu_digest)
                with scheduler._cond:scheduler._internal_gpu_digest='b'*64
            elif drift=='route':
                injected.append(runtime.magnitude.route)
                runtime.magnitude.route=replace(runtime.magnitude.route)
        return {'complete':n['complete'],'models':resident+n['models']}
    monkeypatch.setattr(runtime,'loaded_model_inventory',inventory)
    monkeypatch.setattr(runtime,'loaded_model_details',lambda **kwargs:inventory(**kwargs)['models'])
    monkeypatch.setattr(runtime,'loaded_models',lambda: [x['name'] for x in inventory()['models']])
    def unload(row,**kwargs):
        assert row==old and resident==[old]
        scheduler=state['scheduler'];store=scheduler._external_gpu_store
        digest=scheduler._owned_internal_gpu_digest()
        snap=store.capacity_snapshot(expected_internal_digest=digest)
        assert digest is not None and snap is not None and len(snap['leases'])==1
        lease=snap['leases'][0];assert lease['reservation_generation']==f'internal:{digest}'
        assert lease['owner'].startswith('scheduler-job:') and current_native_capacity_grant(route.model).valid()
        assert store.reserve('c'*64,owner='rival',owner_vram_budget_bytes=GIB) is None
        # A same-process helper cannot become a second dependency while the
        # old ordinary model is being evicted under the retained fence.
        assert scheduler.acquire_gpu_capacity_lease('laya-runtime:synthetic',GIB)=={
            'state':'rejected','reason':'foreground_model_preparing'}
        assert store.capacity_snapshot(expected_internal_digest=digest)==snap
        observations['lease']=lease;observations['digest']=digest
        resident.clear();calls.append('unload-ordinary');return True
    monkeypatch.setattr(runtime,'unload_inventory_model',unload)
    scheduler=AffinityScheduler(runtime,config);state['scheduler']=scheduler
    if known_active:
        with scheduler._cond:
            scheduler._active_model='ordinary'
            scheduler._verified_resident_model='ordinary'
            scheduler._active_since=time.monotonic()
    ran=Event()
    def execute():
        assert resident==[] and runtime.magnitude.grant is not None and runtime.magnitude.grant.valid()
        snap=scheduler._external_gpu_store.capacity_snapshot(expected_internal_digest=observations['digest'])
        assert snap and len(snap['leases'])==1 and snap['leases'][0]['lease_id']==observations['lease']['lease_id']
        ran.set();return {'success':True,'_lah_backend_completed':True}
    return scheduler,runtime,calls,resident,old,ran,execute,observations,injected


def wait_release(scheduler):
    end=time.monotonic()+2;store=scheduler._external_gpu_store
    while time.monotonic()<end:
        snapshot=store.capacity_snapshot()
        if snapshot is not None and snapshot['reservation'] is None and not snapshot['leases']:
            return
        time.sleep(.01)
    pytest.fail('exclusive fence or dependent lease not released after confirmed cleanup')


@pytest.mark.parametrize('known_active',[False,True])
def test_exact_ordinary_resident_to_native_magnitude(route,setup,monkeypatch,known_active):
    scheduler,runtime,calls,resident,old,ran,execute,obs,injected=switch_context(route,setup,monkeypatch,known_active)
    try:
        result=scheduler.submit(route.model,source='test-switch',execute=execute,wait_timeout=4)
        assert result.get('success') is True and ran.is_set(),(result,calls)
        assert calls.count('unload-ordinary')==1 and calls.count('load')==calls.count('close')==1
        assert resident==[] and runtime.magnitude.service is None
        wait_release(scheduler)
    finally:scheduler.close()


def test_exclusive_native_transition_preserves_no_unload_policy(route,setup,monkeypatch):
    scheduler,runtime,calls,resident,old,ran,execute,obs,injected=switch_context(route,setup,monkeypatch,True,max_loaded=2)
    try:
        result=scheduler.submit(route.model,source='test-switch',execute=execute,wait_timeout=4)
        assert result.get('success') is False and 'other_model_resident' in result['error']
        assert resident==[old] and not calls and not ran.is_set() and runtime.magnitude.service is None
        wait_release(scheduler)
    finally:scheduler.close()


@pytest.mark.parametrize('blocked',['foreign-reservation','foreign-dependent','insufficient-free'])
def test_exclusive_native_transition_never_evicts_to_create_unproved_budget(route,setup,monkeypatch,blocked):
    scheduler,runtime,calls,resident,old,ran,execute,obs,injected=switch_context(route,setup,monkeypatch,True,
        available_mb=99 if blocked=='insufficient-free' else None)
    store=scheduler._external_gpu_store;foreign=None;digest=None
    try:
        if blocked=='foreign-reservation':
            foreign=store.reserve('c'*64,owner='foreign-owner',owner_vram_budget_bytes=GIB)
            assert foreign is not None
        elif blocked=='foreign-dependent':
            with scheduler._cond:
                assert scheduler._claim_internal_gpu()
                digest=scheduler._owned_internal_gpu_digest();assert digest
                foreign=store.acquire_capacity_lease(owner='foreign-dependent',requested_bytes=GIB,
                    total_bytes=24*GIB,available_bytes=20*GIB,expected_internal_digest=digest)
                assert foreign is not None
        with pytest.raises((SchedulerTimeoutError,SchedulerAdmissionTimeoutError)):
            scheduler.submit(route.model,source='test-switch',execute=execute,wait_timeout=.5)
        assert resident==[old] and not calls and not ran.is_set() and runtime.magnitude.service is None
        if blocked=='foreign-reservation':assert store.read()['generation']==foreign['generation']
        elif blocked=='foreign-dependent':assert store.capacity_snapshot(expected_internal_digest=digest)['leases']==[foreign]
        else:wait_release(scheduler)
    finally:
        if blocked=='foreign-reservation' and foreign is not None:assert store.release('c'*64,foreign['generation'])
        elif blocked=='foreign-dependent' and foreign is not None:
            assert store.release_capacity_lease(foreign['lease_id'],foreign['owner'],foreign['generation'])
        scheduler.close()


@pytest.mark.parametrize('drift',['dependent','owner','route'])
def test_native_transition_refuses_unload_after_preflight_owner_drift(route,setup,monkeypatch,drift):
    scheduler,runtime,calls,resident,old,ran,execute,obs,injected=switch_context(route,setup,monkeypatch,True,drift=drift)
    store=scheduler._external_gpu_store
    try:
        result=scheduler.submit(route.model,source='test-switch',execute=execute,wait_timeout=4)
        assert result.get('success') is False and 'magnitude_capacity_owner_changed' in result['error']
        assert resident==[old] and not calls and not ran.is_set() and runtime.magnitude.service is None and len(injected)==1
        if drift=='dependent':
            foreign=injected[0]
            end=time.monotonic()+2
            while time.monotonic()<end:
                snap=store.capacity_snapshot(expected_internal_digest=obs['digest'])
                assert snap is not None and foreign in snap['leases']
                if snap['leases']==[foreign]:break
                time.sleep(.01)
            assert snap['leases']==[foreign]
        elif drift=='owner':
            assert store.owns_internal_fence(injected[0]) and store.read()['token_digest']==injected[0]
        else:
            assert runtime.magnitude.route is not injected[0]
            # A different route cannot prove cleanup of the captured generation.
            assert scheduler._internal_gpu_uncertain and store.owns_internal_fence(obs['digest'])
    finally:
        if injected and drift=='dependent':
            foreign=injected[0];assert store.release_capacity_lease(foreign['lease_id'],foreign['owner'],foreign['generation'])
        elif injected and drift=='owner':
            with scheduler._cond:scheduler._internal_gpu_digest=injected[0]
        scheduler.close()


def test_exclusive_native_cleanup_failure_retains_both_exact_fences(route,setup,monkeypatch):
    setup[-1]['fail_close']=True
    scheduler,runtime,calls,resident,old,ran,execute,obs,injected=switch_context(route,setup,monkeypatch,True)
    store=scheduler._external_gpu_store
    try:
        result=scheduler.submit(route.model,source='test-switch',execute=execute,wait_timeout=4)
        assert result['success'] is False and result['outcome_unknown'] is True and not result['retryable']
        assert ran.is_set() and calls.count('close')==1 and runtime.magnitude.service is not None
        digest=obs['digest'];snap=store.capacity_snapshot(expected_internal_digest=digest)
        assert store.owns_internal_fence(digest) and len(snap['leases'])==1
        assert snap['leases'][0]['lease_id']==obs['lease']['lease_id']
        assert store.reserve('c'*64,owner='rival',owner_vram_budget_bytes=GIB) is None
        assert not store.release_internal(digest)
    finally:scheduler.close()


def test_native_dependent_binder_requires_exact_original_internal_owner(tmp_path):
    store=ExternalGpuReservationStore(tmp_path/'gpu');digest='a'*64
    assert store.claim_internal(digest)
    grant=store.acquire_capacity_lease(owner='scheduler-job:1',requested_bytes=4*GIB,total_bytes=16*GIB,available_bytes=10*GIB,
        expected_internal_digest=digest,free_sample_timestamp=time.time())
    assert grant is not None
    args=dict(total_bytes=16*GIB,available_bytes=10*GIB,free_sample_timestamp=time.time())
    assert store.bind_scheduler_native_capacity_lease(grant,3*GIB,**args) is None
    assert store.bind_scheduler_native_capacity_lease(grant,3*GIB,expected_internal_digest='b'*64,**args) is None
    other=store.acquire_capacity_lease(owner='foreign-helper',requested_bytes=GIB,total_bytes=16*GIB,available_bytes=10*GIB,
        expected_internal_digest=digest)
    assert other is not None
    assert store.bind_scheduler_native_capacity_lease(grant,3*GIB,expected_internal_digest=digest,**args) is None
    assert store.capacity_snapshot(expected_internal_digest=digest)['leases']==[grant,other]
    assert store.release_capacity_lease(other['lease_id'],other['owner'],other['generation'])
    bound=store.bind_scheduler_native_capacity_lease(grant,3*GIB,expected_internal_digest=digest,**args)
    assert bound=={**grant,'requested_bytes':3*GIB}
    assert not store.release_internal(digest)
    assert store.release_capacity_lease(bound['lease_id'],bound['owner'],bound['generation'])
    assert store.release_internal(digest) and store.capacity_snapshot()['leases']==[]
