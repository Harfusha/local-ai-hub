"""Exact agent service generation path, using real native scheduler with a fake owned service."""
import pytest
from local_ai_hub import magnitude_provider as native
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.scheduler import AffinityScheduler
from test_magnitude_abandoned_load import setup,route
from test_generation_execution_policy import _service

@pytest.mark.parametrize('dialect',[{'raw':True},{'format':{'type':'json_schema','json_schema':{'name':'bad'}}}])
@pytest.mark.parametrize('explicit',[False,True])
def test_exact_magnitude_agent_generation_rejects_unsupported_before_load(tmp_path,route,setup,monkeypatch,dialect,explicit):
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,_=_service(tmp_path)
    # Retain exact runtime state/model ownership, with ordinary service policy defaults.
    for key,value in service.config.items():config.setdefault(key,value)
    config['models']['fast_code']=route.model
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    service.semantic_cache.enabled=False;service._available_vram_mb=lambda:pytest.fail('unsupported dialect sampled resource')
    config['resilience'].update(max_model_fallbacks=1,model_fallbacks={route.model:['ordinary-raw-fallback']})
    monkeypatch.setattr(native.MagnitudeOwnedService,'stream_opener',lambda self:lambda *a,**kw:pytest.fail('unsupported native wire dispatch'),raising=False)
    scheduler=AffinityScheduler(runtime,config);state['scheduler']=scheduler;service.scheduler=scheduler
    try:
        from local_ai_hub.request_budget import ExecutionBudget,execution_budget_scope
        budget=ExecutionBudget.from_request(config,{'execution_budget':{'max_model_calls':2,'max_model_switches':1,'max_retries':1}})
        with execution_budget_scope(budget,independent=True):
            result=service._generate(route.model,'Synthetic code insertion','',64,0.0,
                source='delegate:worker',priority=5,route={'model_override':explicit,'complexity':'fast'},
                allow_model_fallback=not explicit,use_cache=False,**dialect)
        assert result.get('success') is False and result['error_code']=='magnitude_request_unsupported',result
        assert result['model']==result['requested_model']==route.model
        assert result['operation_not_started'] and result['request_not_sent'] and not result['outcome_unknown']
        assert result['terminal'] and not result['retryable']
        assert budget.snapshot()['usage']['model_calls']==0
        assert not calls and not loaded.is_set(),(result,calls)
    finally:scheduler.close()


@pytest.mark.parametrize('limit',[1,2])
def test_unsupported_native_candidate_is_not_dispatched_as_ordinary_raw_fallback(tmp_path,route,monkeypatch,limit):
    from test_generation_execution_policy import MODEL
    from test_magnitude_runtime_integration import _runtime
    from local_ai_hub.request_budget import ExecutionBudget,execution_budget_scope
    real=_runtime(route,monkeypatch)
    service,runtime,scheduler=_service(tmp_path)
    runtime.magnitude=real.magnitude;service.config['magnitude']=real.config['magnitude']
    fallback='ordinary-raw-fallback';service.config['models']['general']=fallback
    service.config['models']['heavy_code']=route.model
    service.config['resilience'].update(max_model_fallbacks=limit,model_fallbacks={MODEL:[route.model,fallback]})
    service.model_policy=ModelExecutionPolicy(service.config)
    runtime.behavior=lambda **kw:({'error':'connection refused'} if len(runtime.calls)==1 else runtime.completed())
    budget=ExecutionBudget.from_request(service.config,{'execution_budget':{'max_model_calls':2,'max_model_switches':1,'max_retries':1}})
    with execution_budget_scope(budget,independent=True):
        result=service._generate(MODEL,'Synthetic raw request','',64,0.0,source='delegate:worker',priority=5,
            raw=True,use_cache=False,route={'task_kind':'code_generation','purpose':'code_completion','complexity':'fast'})
    assert [call['model'] for call in scheduler.calls]==[MODEL,fallback],(result,[call['model'] for call in scheduler.calls])
    assert [call['payload']['model'] for call in runtime.calls]==[MODEL,fallback]
    assert budget.snapshot()['usage']['model_calls']==2 and result['success'] is True,result
    assert result['requested_model']==MODEL and result['model']==fallback and result['fallback_used']


@pytest.mark.parametrize('fmt,text',[(None,'ordinary answer'),('json','{"ok":true}'),({'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok']},'{"ok":true}')])
def test_exact_supported_magnitude_agent_result_keeps_real_owned_wire(tmp_path,route,setup,monkeypatch,fmt,text):
    from contextlib import contextmanager
    import json
    import time
    from local_ai_hub.request_budget import ExecutionBudget,execution_budget_scope
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,_=_service(tmp_path)
    for key,value in service.config.items():config.setdefault(key,value)
    config['models']['fast_code']=route.model
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    service.semantic_cache.enabled=False;service._available_vram_mb=lambda:16000
    bodies=[]
    def opener(self):
        @contextmanager
        def open_stream(path,body,*,on_dispatch,**kwargs):
            assert path=='/v1/chat/completions' and body['model']=='local:fixture'
            bodies.append(body);on_dispatch(time.monotonic())
            frames=[{'id':'owned-request','model':'local:fixture','choices':[{'index':0,'delta':{'content':text}}]},
                    {'id':'owned-request','model':'local:fixture','choices':[{'index':0,'delta':{},'finish_reason':'stop'}]},
                    {'id':'owned-request','model':'local:fixture','choices':[],'usage':{'prompt_tokens':3,'completion_tokens':1}}]
            yield iter([('data: '+json.dumps(frame)+'\n').encode() for frame in frames]+[b'data: [DONE]\n'])
        return open_stream
    monkeypatch.setattr(native.MagnitudeOwnedService,'stream_opener',opener,raising=False)
    scheduler=AffinityScheduler(runtime,config);state['scheduler']=scheduler;service.scheduler=scheduler
    budget=ExecutionBudget.from_request(config,{'execution_budget':{'max_model_calls':2,'max_model_switches':1,'max_retries':1}})
    try:
        with execution_budget_scope(budget,independent=True):
            result=service._generate(route.model,'Synthetic task','',64,0.0,source='delegate:worker',priority=5,
                route={'model_override':True,'complexity':'fast'},allow_model_fallback=False,use_cache=False,format=fmt,validate_output_schema=True)
        assert result.get('success') is True and result['text']==text,result
        assert result['model']==result['requested_model']==route.model and not result['fallback_used']
        assert len(bodies)==calls.count('load')==calls.count('close')==1
        assert budget.snapshot()['usage']['model_calls']==1
        if fmt is None:assert 'response_format' not in bodies[0]
        elif fmt=='json':assert bodies[0]['response_format']=={'type':'json_object'}
        else:assert bodies[0]['response_format']['json_schema']['schema']==fmt
    finally:scheduler.close()


@pytest.mark.parametrize('raw,limit,expected',[ (False,1,['small:1.5b','nemo95']), (True,0,['small:1.5b']) ])
def test_native_fallback_unchanged_for_supported_dialect_and_disabled_fallback(tmp_path,route,monkeypatch,raw,limit,expected):
    from test_generation_execution_policy import MODEL
    from test_magnitude_runtime_integration import _runtime
    real=_runtime(route,monkeypatch)
    service,runtime,scheduler=_service(tmp_path)
    runtime.magnitude=real.magnitude;service.config['magnitude']=real.config['magnitude']
    service.config['resilience'].update(max_model_fallbacks=limit,model_fallbacks={MODEL:[route.model]})
    service.config['models']['heavy_code']=route.model
    service.model_policy=ModelExecutionPolicy(service.config)
    runtime.behavior=lambda **kw:({'error':'connection refused'} if len(runtime.calls)==1 else runtime.completed())
    from local_ai_hub.request_budget import ExecutionBudget,execution_budget_scope
    budget=ExecutionBudget.from_request(service.config,{'execution_budget':{'max_model_calls':2,'max_model_switches':1,'max_retries':1}})
    with execution_budget_scope(budget,independent=True):
        result=service._generate(MODEL,'Synthetic task','',64,0.0,source='delegate:worker',priority=5,
            raw=raw,use_cache=False,route={'task_kind':'code_generation','purpose':'code_completion','complexity':'fast'})
    assert [call['model'] for call in scheduler.calls]==expected,result
    assert [call['payload']['model'] for call in runtime.calls]==expected,result
    assert result['success'] is (not raw),result


def test_late_exact_typed_native_refusal_is_not_replayed_or_charged_as_health_failure(tmp_path,route,monkeypatch):
    from test_magnitude_runtime_integration import _runtime
    from local_ai_hub.magnitude_transport import unsupported_request
    real=_runtime(route,monkeypatch)
    service,runtime,scheduler=_service(tmp_path)
    runtime.magnitude=real.magnitude;service.config['magnitude']=real.config['magnitude']
    service.config['models']['fast_code']=route.model
    service.config['resilience'].update(max_model_fallbacks=1,model_fallbacks={route.model:['ordinary-raw-fallback']})
    service.model_policy=ModelExecutionPolicy(service.config)
    runtime.behavior=lambda **kw:unsupported_request('Synthetic exact late provider refusal')
    monkeypatch.setattr(service.breakers,'failure',lambda *a,**kw:pytest.fail('confirmed capability refusal reported as model failure'))
    result=service._generate(route.model,'Synthetic task','',64,0.0,source='delegate:worker',priority=5,
        use_cache=False,route={'complexity':'fast'})
    assert result['error_code']=='magnitude_request_unsupported' and result['model']==result['requested_model']==route.model,result
    assert result['request_not_sent'] and result['operation_not_started'] and result['terminal'] and not result['retryable']
    assert len(runtime.calls)==len(scheduler.calls)==1
