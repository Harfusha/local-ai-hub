"""Actual proxy, native provider and scheduler with a synthetic service only."""
import pytest
from local_ai_hub import magnitude_provider as native
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.scheduler import AffinityScheduler
from test_magnitude_abandoned_load import setup,route
from test_proxy_execution_admission import proxy_service

@pytest.mark.parametrize('endpoint,extra',[('/api/generate',{'raw':True}),('/api/generate',{'tools':[]}),
    ('/api/chat',{'messages':[{'role':'user','content':'Synthetic','images':[]}]}),('/api/generate',{'think':'high'}),
    ('/api/generate',{'options':{'num_predict':64,'unknown':1}})])
def test_unsupported_magnitude_proxy_never_prepares_native_model(tmp_path,route,setup,monkeypatch,endpoint,extra):
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,_,_=proxy_service(tmp_path)
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    service.semantic_cache.enabled=False
    samples=[];monkeypatch.setattr(service,'_available_vram_mb',lambda:samples.append('sample') or 16000)
    def opener(self):
        calls.append('opener')
        return lambda *a,**kw:pytest.fail('unsupported native request reached physical opener')
    monkeypatch.setattr(native.MagnitudeOwnedService,'stream_opener',opener,raising=False)
    scheduler=AffinityScheduler(runtime,config);state['scheduler']=scheduler;service.scheduler=scheduler
    try:
        payload={'model':route.model,'prompt':'Synthetic request','options':{'num_predict':64},**extra}
        result=service.proxy_request(endpoint,payload,source='proxy:agent')
        assert result.get('success') is False and result.get('operation_not_started') is True,result
        assert not calls and not samples and not loaded.is_set(),(result,calls,samples)
    finally:scheduler.close()


def test_unsupported_direct_magnitude_never_claims_reserved_work_attempt(route,monkeypatch):
    from test_magnitude_runtime_integration import _runtime
    from local_ai_hub.work_contracts import _WORK_MODEL_ATTEMPT,WorkModelCallBudget
    runtime=_runtime(route,monkeypatch)
    budget=WorkModelCallBudget(2,initial_used=1);ctx={'base_pending':True,'budget':budget}
    token=_WORK_MODEL_ATTEMPT.set(ctx)
    try:
        result=runtime.request_stream('/api/generate',{'model':route.model,'prompt':'Synthetic','raw':True},None)
        assert result.get('operation_not_started') is True,result
        assert ctx['base_pending'] is True and budget.used==1,(result,ctx)
    finally:_WORK_MODEL_ATTEMPT.reset(token)


@pytest.mark.parametrize('method',['request','request_stream','request_interruptible'])
def test_unsupported_tiered_magnitude_does_not_unload_an_owned_peer(route,monkeypatch,method):
    from types import SimpleNamespace
    from test_magnitude_runtime_integration import _runtime
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime
    runtime=_runtime(route,monkeypatch)
    config=runtime.config;config['models']['heavy_code']='ordinary'
    row={'name':'ordinary','model':'ordinary','backend':'ollama','endpoint_id':'peer','digest':'a'*64}
    resident=[row];calls=[]
    def inventory(**kwargs):
        calls.append('inventory');return {'complete':True,'models':resident.copy(),'backends':{'ollama':{'complete':True,'endpoints':{'peer':'complete'}}}}
    def unload(target,**kwargs):
        assert target==row and resident==[row]
        resident.clear();calls.append('unload');return True
    peer=SimpleNamespace(loaded_model_inventory=inventory,owns_inventory_row=lambda target:target==row,unload_inventory_model=unload)
    tier=TieredOllamaRuntime(config,fast_runtime=runtime,smart_runtime=peer)
    payload={'model':route.model,'prompt':'Synthetic','raw':True}
    args=[] if method=='request' else [None] if method=='request_stream' else [lambda:False]
    result=getattr(tier,method)('/api/generate',payload,*args,timeout=2)
    assert resident==[row] and not calls,(result,calls)
    assert result.get('operation_not_started') is True,result


@pytest.mark.parametrize('implicit',[False,True])
@pytest.mark.parametrize('extra',[{}, {'format':'json','think':False},
    {'format':{'type':'object','properties':{'ok':{'type':'boolean'}}},'think':True,'thinking_budget_tokens':64}])
def test_qualified_proxy_native_text_json_and_boolean_thinking_still_dispatch_once(tmp_path,route,setup,monkeypatch,implicit,extra):
    from contextlib import contextmanager
    import time
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,_,_=proxy_service(tmp_path)
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    service.semantic_cache.enabled=False;service._available_vram_mb=lambda:16000
    bodies=[]
    def opener(self):
        @contextmanager
        def open_stream(path,body,*,on_dispatch,**kwargs):
            assert path=='/v1/chat/completions' and body['model']=='local:fixture'
            bodies.append(body);on_dispatch(time.monotonic())
            yield iter([b'data: {"id":"owned-request","model":"local:fixture","choices":[{"index":0,"delta":{"content":"ok"}}]}\n',
                        b'data: {"id":"owned-request","model":"local:fixture","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n',
                        b'data: {"id":"owned-request","model":"local:fixture","choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}}\n',b'data: [DONE]\n'])
        return open_stream
    monkeypatch.setattr(native.MagnitudeOwnedService,'stream_opener',opener,raising=False)
    scheduler=AffinityScheduler(runtime,config);state['scheduler']=scheduler;service.scheduler=scheduler
    try:
        payload={'prompt':'Synthetic request','options':{'num_predict':64},**extra}
        if not implicit:payload['model']=route.model
        result=service.proxy_request('/api/generate',payload,source='proxy:agent')
        assert result.get('done') is True and result['response']=='ok',result
        assert len(bodies)==calls.count('load')==calls.count('close')==1
        if extra.get('format')=='json':assert bodies[0]['response_format']=={'type':'json_object'}
        elif isinstance(extra.get('format'),dict):assert bodies[0]['response_format']['json_schema']['schema']==extra['format']
        if 'think' in extra:assert bodies[0]['enable_thinking'] is extra['think']
        if 'thinking_budget_tokens' in extra:assert bodies[0]['thinking_budget_tokens']==extra['thinking_budget_tokens']
        assert runtime.magnitude.service is None
    finally:scheduler.close()


@pytest.mark.parametrize('fields',[{'raw':True},{'format':'json','response_format':{'type':'text'}},
    {'response_format':{'type':'json_schema','json_schema':{'name':'bad'}}}])
def test_explicit_magnitude_capability_refusal_precedes_digest_and_device_sample(tmp_path,route,setup,monkeypatch,fields):
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,scheduler,_=proxy_service(tmp_path)
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    monkeypatch.setattr(runtime,'_recheck_expected_model_digest',lambda *a,**kw:pytest.fail('identity should not be read'))
    monkeypatch.setattr(service,'_available_vram_mb',lambda:pytest.fail('device should not be sampled'))
    from local_ai_hub.request_budget import ExecutionBudget,execution_budget_scope
    budget=ExecutionBudget.from_request(config,{'execution_budget':{'max_model_calls':1}})
    with execution_budget_scope(budget,independent=True):
        result=service.proxy_request('/api/generate',{'model':route.model,'prompt':'Synthetic','expected_model_digest':'a'*64,
            'options':{'num_predict':64},**fields},source='proxy:agent')
    assert result['error_code']=='magnitude_request_unsupported' and result['request_not_sent'] and not result['retryable']
    assert budget.snapshot()['usage']['model_calls']==0 and not calls and not scheduler.calls


def test_implicit_and_advisory_selected_magnitude_only_are_gated(tmp_path,route,setup,monkeypatch):
    from types import SimpleNamespace
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,scheduler,_=proxy_service(tmp_path)
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    monkeypatch.setattr(service,'_available_vram_mb',lambda:pytest.fail('unsupported dialect should not sample'))
    payload={'prompt':'Synthetic advisory request','options':{'num_predict':64},'raw':True}
    result=service.proxy_request('/api/generate',payload,source='proxy:agent')
    assert result['error_code']=='magnitude_request_unsupported'
    service.router=SimpleNamespace(classify=lambda *a:{})
    service._resolve_local_task_project=lambda root:(None,None,None,None)
    def select(*args,**kwargs):
        args[1]['model']=route.model;return args[1]
    service._request_laya_model_route=select
    result=service.proxy_request('/api/generate',{**payload,'model':'ordinary'},source='proxy:agent',
        repository_root=str(tmp_path),model_route_requested=True)
    assert result['error_code']=='magnitude_request_unsupported' and not scheduler.calls and not calls


def test_context_budget_has_existing_typed_rejection_not_native_dialect(tmp_path,route,setup):
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,scheduler,_=proxy_service(tmp_path)
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config);service._available_vram_mb=lambda:16000
    result=service.proxy_request('/api/generate',{'model':route.model,'prompt':'Synthetic','options':{'num_ctx':route.context+1,'num_predict':64}},source='proxy:agent')
    assert result['error_code']=='context_budget_exceeded' and result['request_not_sent']
    assert not scheduler.calls and not calls


def test_ordinary_and_advisory_away_from_magnitude_are_not_gated(tmp_path,route,monkeypatch):
    from types import SimpleNamespace
    from test_generation_execution_policy import MODEL
    from test_magnitude_runtime_integration import _runtime
    real=_runtime(route,monkeypatch)
    service,runtime,scheduler,_=proxy_service(tmp_path)
    runtime.magnitude=real.magnitude
    service.config['magnitude']=real.config['magnitude'];service.model_policy=ModelExecutionPolicy(service.config)
    request={'prompt':'Synthetic ordinary task','raw':True,'options':{'num_predict':64}}
    result=service.proxy_request('/api/generate',{**request,'model':MODEL},source='proxy:agent')
    assert result.get('response')=='ERROR' and scheduler.calls[-1]['model']==MODEL
    service.router=SimpleNamespace(classify=lambda *a:{})
    service._resolve_local_task_project=lambda root:(None,None,None,None)
    def select(*args,**kwargs):
        args[1]['model']=MODEL;return args[1]
    service._request_laya_model_route=select
    result=service.proxy_request('/api/generate',{**request,'model':route.model},source='proxy:agent',
        repository_root=str(tmp_path),model_route_requested=True)
    assert result.get('response')=='ERROR' and scheduler.calls[-1]['model']==MODEL
    assert len(scheduler.calls)==2 and len(runtime.calls)==2 and real.magnitude.service is None


@pytest.mark.parametrize('method',['request','request_stream','request_interruptible'])
def test_cancelled_invalid_tiered_request_keeps_cancellation_before_handoff(route,monkeypatch,method):
    from types import SimpleNamespace
    from test_magnitude_runtime_integration import _runtime
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime
    runtime=_runtime(route,monkeypatch)
    peer=SimpleNamespace(loaded_model_inventory=lambda **kw:pytest.fail('cancelled peer inventory'))
    tier=TieredOllamaRuntime(runtime.config,fast_runtime=runtime,smart_runtime=peer)
    payload={'model':route.model,'prompt':'Synthetic','raw':True}
    if method=='request_interruptible':result=tier.request_interruptible('/api/generate',payload,lambda:True,timeout=2)
    else:
        args=[] if method=='request' else [None]
        result=getattr(tier,method)('/api/generate',payload,*args,timeout=2,should_stop=lambda:True)
    assert result['preempted'] is True and 'cancelled' in result['error']
    assert result.get('error_code')!='magnitude_request_unsupported'


def test_explicit_magnitude_unload_keeps_existing_scheduler_release_path(tmp_path,route,monkeypatch):
    from test_magnitude_runtime_integration import _runtime
    real=_runtime(route,monkeypatch)
    service,runtime,scheduler,_=proxy_service(tmp_path)
    runtime.magnitude=real.magnitude
    released=[];scheduler.unload_idle_model=lambda model,**kw:released.append(model) or {'done':True}
    result=service.proxy_request('/api/generate',{'model':route.model,'prompt':'','keep_alive':0},source='proxy:agent')
    assert result=={'done':True} and released==[route.model] and not runtime.calls and not scheduler.calls


def test_direct_force_ordinary_refusal_still_owned_by_magnitude(route,monkeypatch):
    from test_magnitude_runtime_integration import _runtime
    runtime=_runtime(route,monkeypatch)
    result=runtime.request_stream('/api/generate',{'model':route.model,'prompt':'Synthetic','raw':True},None,force_ollama=True)
    assert result['request_not_sent'] and result['_lah_provider']=='magnitude'
    assert result['error']=='Magnitude route cannot fall back to Ollama'
    assert result.get('error_code')!='magnitude_request_unsupported'
