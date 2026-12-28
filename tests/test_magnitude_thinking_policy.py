"""Exact configured Magnitude reasoning policy and native wire controls; no model."""
import pytest
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.magnitude_transport import build_payload,validate_payload


def cfg():
    return {'magnitude':{'enabled':True,'model':'nemo95','context_tokens':65536},
        'models':{'general':'nemo95','heavy_code':'nemo95'},'model_execution':{
            'smart':{'thinking':True,'reasoning_effort':'high','thinking_budget_tokens':128,'context_tokens':65536,'max_context_tokens':65536},
            'fast':{'thinking':True,'reasoning_effort':'medium','thinking_budget_tokens':96,'context_tokens':4096,'max_context_tokens':4096},
            'generic':{'thinking':False,'reasoning_effort':'none','context_tokens':4096,'max_context_tokens':4096},
            'background':{'thinking':False,'context_tokens':4096,'max_context_tokens':4096}}}


def wire(config,*,model='nemo95',role='reasoning',strategy='smart',out=2048,extra=None,preserve=True,background=False):
    source={'model':model,'prompt':'Synthetic task','options':{'num_predict':out},**(extra or {})}
    payload,profile=ModelExecutionPolicy(config).apply_payload(model,source,role=role,task_strategy=strategy,
        input_tokens=32,output_tokens=out,vram_free_mb=16000,preserve_explicit_think=preserve,background=background)
    return payload,profile,build_payload('/api/generate',payload,alias='native',context=65536)


@pytest.mark.parametrize('role,strategy,out,extra,enabled,budget',[('reasoning','smart',2048,{},True,128),
    ('worker','smart',128,{},True,128),('reasoning','smart',128,{},False,None),
    ('reasoning','smart',128,{'think':True},True,128),('reasoning','smart',2048,{'think':False},False,None),
    ('worker','fast',128,{},True,96),('classify','fast',128,{},False,None),
    ('worker','generic',128,{},False,None),('file-card','background',128,{},False,None)])
def test_exact_magnitude_adaptive_bool_and_existing_budget(role,strategy,out,extra,enabled,budget):
    payload,profile,actual=wire(cfg(),role=role,strategy=strategy,out=out,extra=extra,background=strategy=='background')
    assert payload['think'] is profile.think is actual['enable_thinking'] is enabled
    assert actual.get('thinking_budget_tokens')==budget and 'reasoning_effort' not in actual
    if enabled and strategy=='smart':assert profile.reasoning_effort=='high' and 'Work through difficult dependencies' in payload['system']


def test_explicit_magnitude_none_is_exact_native_false_even_when_policy_thinks():
    for extra in ({'reasoning_effort':'none'},{'reasoning_effort':'none','think':False}):
        _,profile,actual=wire(cfg(),extra=extra)
        assert profile.think is False and profile.reasoning_effort=='none' and actual['enable_thinking'] is False
        assert 'reasoning_effort' not in actual and 'thinking_budget_tokens' not in actual
        assert build_payload('/api/generate',{'model':'nemo95','prompt':'Synthetic',**extra},alias='native',context=65536)['enable_thinking'] is False


@pytest.mark.parametrize('extra',[{'reasoning_effort':'low'},{'reasoning_effort':'medium'},{'reasoning_effort':'high'},
    {'reasoning_effort':'xhigh'},{'reasoning_effort':'max'},{'reasoning_effort':1},
    {'reasoning_effort':'none','think':True},{'reasoning_effort':'none','thinking_budget_tokens':64}])
def test_unqualified_named_or_conflicting_magnitude_effort_is_never_silent(extra):
    raw={'model':'nemo95','prompt':'Synthetic',**extra}
    with pytest.raises(ValueError):validate_payload('/api/generate',raw,context=65536)
    with pytest.raises(ValueError):build_payload('/api/generate',raw,alias='native',context=65536)
    with pytest.raises(ValueError):wire(cfg(),extra=extra)


def test_explicit_magnitude_budget_is_never_replaced_by_policy_limit():
    _,profile,actual=wire(cfg(),extra={'think':True,'thinking_budget_tokens':512})
    assert profile.think and actual['enable_thinking'] is True and actual['thinking_budget_tokens']==512


@pytest.mark.parametrize('disabled,model',[(True,'nemo95'),(False,'other-nemo95')])
def test_other_or_disabled_magnitude_alias_does_not_acquire_binary_capability(disabled,model):
    conf=cfg();conf['magnitude']['enabled']=not disabled
    payload,profile=ModelExecutionPolicy(conf).apply_payload(model,{'model':model,'prompt':'Synthetic'},
        role='reasoning',task_strategy='smart',output_tokens=2048,vram_free_mb=16000)
    assert profile.think is False and 'think' not in payload and 'thinking_budget_tokens' not in payload


def test_budget_only_native_contract_and_explicit_false_remain_exact():
    payload,profile,actual=wire(cfg(),role='worker',strategy='generic',out=128,extra={'thinking_budget_tokens':64})
    assert payload.get('think') is None and not profile.think
    assert 'enable_thinking' not in actual and actual['thinking_budget_tokens']==64
    payload,profile,actual=wire(cfg(),extra={'think':False},preserve=False)
    assert payload['think'] is profile.think is actual['enable_thinking'] is False
    assert 'thinking_budget_tokens' not in actual


from test_magnitude_abandoned_load import setup,route

@pytest.mark.parametrize('extra,enabled,expected_budget',[({},True,96),({'think':True},True,96),
    ({'think':False},False,None),({'reasoning_effort':'none'},False,None),
    ({'think':True,'thinking_budget_tokens':48},True,48)])
def test_actual_magnitude_proxy_policy_wire_and_receipt_agree(tmp_path,route,setup,monkeypatch,extra,enabled,expected_budget):
    from contextlib import contextmanager
    import time
    from local_ai_hub import magnitude_provider as native
    from local_ai_hub.scheduler import AffinityScheduler
    from test_proxy_execution_admission import proxy_service
    runtime,config,calls,loaded,finish,closed,state=setup
    config['model_execution']={'generic':{'thinking':True,'reasoning_effort':'medium','thinking_budget_tokens':96,
        'context_tokens':4096,'max_context_tokens':4096}}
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
        result=service.proxy_request('/api/generate',{'model':route.model,'prompt':'Synthetic task','options':{'num_predict':128},**extra},source='proxy:agent')
        assert result.get('done') is True and result['response']=='ok',result
        assert len(bodies)==calls.count('load')==calls.count('close')==1
        assert bodies[0]['enable_thinking'] is enabled and result['_local_ai_execution']['think'] is enabled
        assert bodies[0].get('thinking_budget_tokens')==expected_budget and 'reasoning_effort' not in bodies[0]
    finally:scheduler.close()


@pytest.mark.parametrize('extra',[{'reasoning_effort':'high'},{'reasoning_effort':'none','think':True}])
def test_explicit_unsupported_effort_uses_existing_early_native_gate(tmp_path,route,setup,monkeypatch,extra):
    from test_proxy_execution_admission import proxy_service
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,scheduler,_=proxy_service(tmp_path)
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    monkeypatch.setattr(service,'_available_vram_mb',lambda:pytest.fail('unsupported effort sampled device'))
    result=service.proxy_request('/api/generate',{'model':route.model,'prompt':'Synthetic task','options':{'num_predict':128},**extra},source='proxy:agent')
    assert result['error_code']=='magnitude_request_unsupported' and result['request_not_sent'] and not result['retryable']
    assert not calls and not scheduler.calls
