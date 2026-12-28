"""Bound complex model-backed mutation without hiding cheap operations or existing work."""
from pathlib import Path
import pytest
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_actions,operation_tool_input_schema
from local_ai_hub.generator import generate_mcp_tool_schemas,generate_antigravity_instructions,generate_global_policy
from local_ai_hub.http_server import _http_hardware_capability_error
from local_ai_hub.router import ModelRouter
from local_ai_hub.work_orchestrator import WorkOrchestrator
from test_work_orchestrator import FakeArtifacts,FakeLeases,FakeServices,config as base_config,init_repo

TASK='Implement and verify a cross-file database schema migration, distributed transaction rollback, concurrency race condition, security and breaking API contract. Refactor the protocol and add tests.'
EXISTING={'status','wait','get','cancel'}


def cfg(root,profile,mb,*,role=True,allowed=True,deferred=False):
    c=base_config(root)
    c['hardware']={'profile':profile};c['_hardware']={'profile':profile,'ram':{'total_gb':32}}
    if deferred:c['_hardware']['inventory_deferred']=True
    else:c['_hardware']['gpus']=[] if mb is None else [{'vendor':'nvidia','integrated':False,'vram_mb':mb}]
    c['ollama']={'enabled':True};c['models']={'fast_code':'local:fixture'} if role else {}
    c['features']={'bounded_local_work':allowed}
    return c


@pytest.mark.parametrize('profile,mb,effective,allowed',[
    ('low',4096,'low',False),('high',4096,'low',False),('max',4096,'low',False),
    ('balanced',6144,'balanced',True),('balanced',8192,'balanced',True),
    ('medium',10240,'medium',True),('high',15360,'high',True),('max',24576,'max',True),
    ('low',15360,'low',False),('cpu',None,'cpu',False),('unknown',15360,'low',False),
    ('high',None,'cpu',False)])
def test_exact_inventory_bounded_profile_all_surfaces(tmp_path,profile,mb,effective,allowed):
    c=cfg(tmp_path,profile,mb);fs=FeatureSet(c);assert fs.text_capability_profile==effective
    assert fs.bounded_work_enabled is allowed
    receipt=fs.capability_status()['bounded_local_work'];assert receipt['minimum_profile']=='balanced' and receipt['available'] is allowed
    assert receipt['reason']==(None if allowed else 'hardware_profile_below_minimum')
    actions=EXISTING|({'submit','continue'} if allowed else set())
    assert set(operation_actions('local_ai_work',fs))==actions
    for compact in (True,False):
        schema=operation_tool_input_schema('local_ai_work',fs,compact=compact)
        assert set(schema['properties']['action']['enum'])==actions
    generated=generate_mcp_tool_schemas(c)['local_ai_work']
    assert set(generated['parameters']['properties']['action']['enum'])==actions
    assert ('local_ai_work(action="submit", mode="bounded")' in generate_global_policy(c)) is allowed
    active=[line for line in generate_antigravity_instructions(c).splitlines() if line.startswith('- `local_ai_work`:')]
    assert len(active)==1 and ('`submit`' in active[0]) is allowed and ('`continue`' in active[0]) is allowed
    assert all(f'`{action}`' in active[0] for action in EXISTING)
    for action in ('submit','continue'):
        error=_http_hardware_capability_error('/api/work-orders',{'action':action,'mode':'bounded'},c)
        if allowed:assert error is None
        else:assert error['error_code']=='bounded_work_disabled' and error['reason']=='hardware_profile_below_minimum' and error['minimum_profile']=='balanced' and error['effective_profile']==effective and error['terminal'] and not error['retryable']
    for action in EXISTING:assert _http_hardware_capability_error('/api/work-orders',{'action':action},c) is None
    assert fs.operation_enabled('local_ai_task','prompt_eval') and fs.operation_enabled('local_ai_repo','search')
    assert fs.operation_enabled('local_ai_task','delegate') # configured cheap/advisory model route unchanged


@pytest.mark.parametrize('profile,role,enabled,expected',[('high',False,True,False),('high',True,False,False),('balanced',True,True,True),('low',True,True,False),('unknown',True,True,False)])
def test_portable_and_opt_out_profiles_are_configuration_not_readiness(tmp_path,profile,role,enabled,expected):
    f=FeatureSet(cfg(tmp_path,profile,None,role=role,allowed=enabled,deferred=True))
    assert f.bounded_work_enabled is expected
    assert set(f.supported_work_actions())==EXISTING|({'submit','continue'} if expected else set())
    assert f.capability_status()['bounded_local_work']['provider_readiness']=='not_checked'


@pytest.mark.parametrize('declared,mb,allowed',[('low',4096,False),('high',4096,False),('balanced',8192,True),('high',15360,True)])
def test_actual_heavy_work_order_sqlite_admission(tmp_path,declared,mb,allowed):
    root=init_repo(tmp_path);c=cfg(tmp_path,declared,mb);route=ModelRouter(c).classify(TASK)
    assert route['complexity']=='heavy' and route['complexity_score']>=5 and route['model']=='local:fixture'
    service=FakeServices('');wo=WorkOrchestrator(c,tmp_path/'state',service,None,FakeLeases(),FakeArtifacts())
    # Exercise actual admission and database row without launching work/model.
    wo._ensure_workers=lambda:None
    try:
        result=wo.submit({'root':str(root),'task':TASK,'mode':'bounded','work_id':'wo-fixture',
            'acceptance_criteria':['synthetic checks pass'],'allowed_paths':['a.txt'],
            'budget':{'max_steps':8,'max_llm_calls':8,'max_seconds':300},'permissions':{'edit':True,'tests':True}})
        assert result.get('success') is allowed,result
        row=wo._row('wo-fixture')
        if allowed:assert result['status']=='queued' and row['state']=='queued'
        else:
            assert row is None and result['error_code']=='bounded_work_disabled' and result['reason']=='hardware_profile_below_minimum'
            assert wo.continue_work('wo-fixture','answers')['reason']=='hardware_profile_below_minimum'
        assert not service.delegate_requests
    finally:wo.close()


def test_downgrade_preserves_existing_work_and_never_claims_queued_mutation(tmp_path):
    root=init_repo(tmp_path);state=tmp_path/'state';service=FakeServices('')
    high=WorkOrchestrator(cfg(tmp_path,'high',15360),state,service,None,FakeLeases(),FakeArtifacts())
    high._ensure_workers=lambda:None
    try:
        result=high.submit({'root':str(root),'task':TASK,'mode':'bounded','work_id':'wo-existing','allowed_paths':['a.txt'],'permissions':{'edit':True}})
        assert result['success'] and result['status']=='queued'
    finally:high.close()
    low=WorkOrchestrator(cfg(tmp_path,'high',4096),state,service,None,FakeLeases(),FakeArtifacts())
    try:
        assert low._next() is None and not low._workers
        assert low.status('wo-existing')['status']=='queued' and low.get('wo-existing')['work_id']=='wo-existing'
        denied=low.continue_work('wo-existing','answer');assert denied['reason']=='hardware_profile_below_minimum' and denied['work_id']=='wo-existing'
        assert low.cancel('wo-existing')['success'] and not service.delegate_requests
        assert low._next() is None
    finally:low.close()


@pytest.mark.parametrize('action',['submit','continue'])
def test_direct_mcp_stale_explicit_action_refuses_before_http(tmp_path,monkeypatch,action):
    from local_ai_hub import mcp_server,mcp_tools_work
    f=FeatureSet(cfg(tmp_path,'high',4096));monkeypatch.setattr(mcp_server,'FEATURES',f)
    monkeypatch.setattr(mcp_server.CLIENT,'post',lambda *a,**kw:pytest.fail('disabled bounded action reached HTTP'))
    result=mcp_tools_work.local_ai_work(action,mode='bounded')
    assert result['error_code']=='bounded_work_disabled' and result['reason']=='hardware_profile_below_minimum'
    assert result['minimum_profile']=='balanced' and result['effective_profile']=='low' and result['terminal'] and not result['retryable']
