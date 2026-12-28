"""Real tool-aware agent with owned fake native Magnitude service; no real inference."""
from contextlib import contextmanager
from types import SimpleNamespace
import time
import pytest
from local_ai_hub import magnitude_provider as native
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.tool_agent import ToolAwareLocalAgent
from local_ai_hub.request_budget import ExecutionBudget,execution_budget_scope
from test_magnitude_abandoned_load import setup,route
from test_generation_execution_policy import _service


@pytest.mark.parametrize('observation',[...,True,None])
@pytest.mark.parametrize('role',['explorer','worker'])
def test_exact_owned_plain_native_agent_never_dispatches_tool_schema(tmp_path,route,setup,monkeypatch,observation,role):
    runtime,config,calls,loaded,finish,closed,state=setup
    service,_,_=_service(tmp_path)
    for key,value in service.config.items():config.setdefault(key,value)
    config['models']['fast_code']=route.model
    config['local_tools']={'enabled':True,'bootstrap_deterministic_tools':False}
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    service.semantic_cache.enabled=False;service._available_vram_mb=lambda:16000
    service.repo_tools=SimpleNamespace(_root=lambda root:root)
    pre=SimpleNamespace(touch_if_registered=lambda root:None,context_revision=lambda root:'fixture',compact_context=lambda *args:'')
    agent=ToolAwareLocalAgent(config,service,pre,SimpleNamespace(workspace_id=lambda root:'fixture'))
    bodies=[];requests=[];real_request=runtime.request
    def request(endpoint,payload=None,**kwargs):
        requests.append(endpoint)
        return real_request(endpoint,payload,**kwargs)
    monkeypatch.setattr(runtime,'request',request)
    def opener(self):
        @contextmanager
        def open_stream(path,body,*,on_dispatch,**kwargs):
            assert path=='/v1/chat/completions' and body['model']=='local:fixture'
            assert 'tools' not in body and 'tool_choice' not in body
            bodies.append(body);on_dispatch(time.monotonic())
            yield iter([b'data: {"id":"owned-request","model":"local:fixture","choices":[{"index":0,"delta":{"content":"grounded answer"}}]}\n',
                        b'data: {"id":"owned-request","model":"local:fixture","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n',
                        b'data: {"id":"owned-request","model":"local:fixture","choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n',b'data: [DONE]\n'])
        return open_stream
    monkeypatch.setattr(native.MagnitudeOwnedService,'stream_opener',opener,raising=False)
    scheduler=AffinityScheduler(runtime,config);state['scheduler']=scheduler;service.scheduler=scheduler
    budget=ExecutionBudget.from_request(config,{'execution_budget':{'max_model_calls':2,'max_model_switches':1,'max_retries':1}})
    try:
        with execution_budget_scope(budget,independent=True):
            result=agent.run(route.model,role,'Explain synthetic evidence',str(tmp_path),64,5,adaptive_output=True,
                bootstrap={'deterministic':{'direct_answer':False,'confidence':0.1}},seed_context='Synthetic verified evidence',
                tool_capability_observation=observation)
        assert result.get('success') is True,result
        assert result['model']==route.model and result['text']=='grounded answer'
        assert result['tool_agent']['tool_capability'] is False and result['tool_agent']['tool_fallback'] is True
        assert result['tool_agent']['tool_calls']==0 and result['tool_agent']['steps']==1
        assert len(bodies)==calls.count('load')==calls.count('close')==1
        assert requests.count('/api/show')==0
        assert budget.snapshot()['usage']['model_calls']==1
    finally:scheduler.close()


def test_exact_current_native_negative_precedes_metadata_and_other_alias_remains_unknown(route,monkeypatch):
    from test_magnitude_runtime_integration import _runtime
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime
    runtime=_runtime(route,monkeypatch)
    calls=[]
    def metadata(endpoint,payload,**kwargs):
        calls.append((endpoint,payload))
        return {'capabilities_complete':False}
    monkeypatch.setattr(runtime,'request',metadata)
    assert ToolAwareLocalAgent._tool_capability(runtime,route.model) is False
    assert calls==[]
    assert ToolAwareLocalAgent._tool_capability(runtime,'ordinary-otheralias') is None
    assert calls==[('/api/show',{'name':'ordinary-otheralias'})]
    tiered=TieredOllamaRuntime(runtime.config,fast_runtime=runtime,smart_runtime=SimpleNamespace())
    monkeypatch.setattr(tiered,'request',lambda *a,**kw:pytest.fail('known negative queried metadata'))
    assert ToolAwareLocalAgent._tool_capability(tiered,route.model,task_strategy='smart') is False


def test_bounded_work_skips_exact_native_tool_exploration_before_attempt_budget(tmp_path,route,monkeypatch):
    import json
    from test_magnitude_runtime_integration import _runtime
    from test_work_orchestrator import FakeArtifacts,FakeLeases,FakeServices,config as base_config,init_repo,wait_terminal
    from local_ai_hub.work_orchestrator import WorkOrchestrator
    runtime=_runtime(route,monkeypatch);metadata=[];calls=[]
    monkeypatch.setattr(runtime,'request',lambda *a,**kw:(metadata.append(a) or {'capabilities_complete':False}))
    class Agent:
        max_steps=3
        _tool_capability=staticmethod(ToolAwareLocalAgent._tool_capability)
        def run(self,*a,**kw):
            calls.append(a);return {'success':False,'error_code':'magnitude_request_unsupported','terminal':True,'retryable':False}
    class Services(FakeServices):
        def delegate_repo(self,args,**kwargs):return super().delegate_repo(args)
        def second_opinion(self,args,**kwargs):return super().second_opinion(args)
    root=init_repo(tmp_path)
    services=Services('--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n')
    services.runtime,services.tool_agent=runtime,Agent();cfg=base_config(tmp_path)
    cfg['_hardware']={'profile':'high'};cfg['work_orchestrator']['tool_exploration']={'enabled':True,'model':route.model}
    artifacts=FakeArtifacts();wo=WorkOrchestrator(cfg,tmp_path/'work-state',services,None,FakeLeases(),artifacts)
    try:
        submitted=wo.submit({'root':str(root),'task':'replace old with new','mode':'bounded','acceptance_criteria':['a.txt contains new'],
            'allowed_paths':['a.txt'],'approved_commands':['git diff --check'],'budget':{'max_steps':8,'max_seconds':60,'max_llm_calls':8},
            'permissions':{'edit':True,'tests':True,'build':True}})
        result=wait_terminal(wo,submitted['work_id'],timeout=30)
        assert result['status']=='needs_agent',result
        report=json.loads(artifacts.data[result['artifact_id']]['text']);inspection=next(step for step in report['steps'] if step['kind']=='inspect')
        assert inspection['local_exploration']=={'status':'skipped','reason':'tool_capability_unavailable'},inspection
        assert calls==metadata==[]
        assert result['local_exploration_status']=='skipped'
    finally:wo.close()


def test_actual_preparation_and_worker_each_use_one_plain_selected_native_call(tmp_path,route,setup,monkeypatch):
    import json
    from test_preparation_fallback_budget import _pipeline
    runtime,config,calls,loaded,finish,closed,state=setup
    pipeline=_pipeline(tmp_path)
    service,_,_=_service(tmp_path/'actual-service')
    for key,value in service.config.items():config.setdefault(key,value)
    config['models'].update(fast_code=route.model,heavy_code=route.model,general=route.model,reasoning=route.model)
    config['local_tools']={'enabled':True,'bootstrap_deterministic_tools':False}
    service.config=config;service.runtime=runtime;service.model_policy=ModelExecutionPolicy(config)
    service.semantic_cache.enabled=False;service._available_vram_mb=lambda:16000
    service.repo_tools=SimpleNamespace(_root=lambda root:root)
    pre=SimpleNamespace(touch_if_registered=lambda root:None,context_revision=lambda root:'fixture',compact_context=lambda *args:'')
    agent=ToolAwareLocalAgent(config,service,pre,SimpleNamespace(workspace_id=lambda root:'fixture'))
    pipeline.tool_agent=agent;pipeline.config['models']=config['models'];pipeline.same_model_worker_passes=1
    pipeline.services._generate=lambda *a,**kw:pytest.fail('unsupported tool attempt caused extra plain retry')
    bodies=[]
    def opener(self):
        @contextmanager
        def open_stream(path,body,*,on_dispatch,**kwargs):
            assert path=='/v1/chat/completions' and body['model']=='local:fixture' and 'tools' not in body
            bodies.append(body);on_dispatch(time.monotonic())
            content='Plan exact checks' if len(bodies)==1 else 'Final grounded answer'
            frames=[{'id':'owned-request','model':'local:fixture','choices':[{'index':0,'delta':{'content':content}}]},
                    {'id':'owned-request','model':'local:fixture','choices':[{'index':0,'delta':{},'finish_reason':'stop'}]},
                    {'id':'owned-request','model':'local:fixture','choices':[],'usage':{'prompt_tokens':3,'completion_tokens':2}}]
            yield iter([('data: '+json.dumps(frame)+'\n').encode() for frame in frames]+[b'data: [DONE]\n'])
        return open_stream
    monkeypatch.setattr(native.MagnitudeOwnedService,'stream_opener',opener,raising=False)
    scheduler=AffinityScheduler(runtime,config);state['scheduler']=scheduler;service.scheduler=scheduler
    try:
        result=pipeline.solve_repo({'root':str(tmp_path),'task':'explain the source','mode':'quality','max_tokens':128,
            'execution_budget':{'max_output_tokens':2048,'max_model_calls':2}})
        assert result.get('success') and not result['pipeline']['degraded'],result
        assert result['canonical']['plan']['preparation'] and result['pipeline']['stages']==['explorer','worker']
        assert result['canonical']['explorer']['model']==result['canonical']['worker']['model']==route.model
        assert result['text']=='Final grounded answer' and len(bodies)==calls.count('load')==calls.count('close')==2
        assert any('Do not solve the task yet' in m['content'] for m in bodies[0]['messages'])
        assert any('Plan exact checks' in m['content'] for m in bodies[1]['messages'])
    finally:scheduler.close()
