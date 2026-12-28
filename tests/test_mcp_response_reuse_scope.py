"""Actual shared MCP sessions must not share response delta baselines."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

_DRIVER=r'''
import concurrent.futures
import gc
import inspect
import json
import os
import threading
import weakref
from pathlib import Path
from unittest.mock import patch
import httpx
from mcp.server.lowlevel.server import request_ctx
from local_ai_hub import mcp_server as m
from local_ai_hub.mcp_http import HTTPMCPService

def reuse_state(key,value):
    if 'task_kind' in inspect.signature(m._reuse_state).parameters:
        return m._reuse_state(key,value,task_kind='context')
    return m._reuse_state(key,value)

scenario=os.environ['REUSE_SCOPE_SCENARIO']
root_a=Path.cwd()/'a';root_b=Path.cwd()/'b';root_a.mkdir();root_b.mkdir()
roots=(str(root_a.resolve()),str(root_b.resolve()))
if scenario=='direct':
    m._REUSE_DIGESTS.clear();m._REUSE_VALUES.clear()
    def options(root,key='same',args=None):
        return {'tool':'local_ai_repo','action':'context','reuse_key':key,'arguments':args or {'action':'context','root':root,'query':'fixture'}}
    def put(root,key='same',args=None,value=None):
        token=m._CURRENT_RESPONSE_OPTIONS.set(options(root,key,args))
        try:return reuse_state(key,value or {'success':True,'context':'fixture'})
        finally:m._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert put(roots[0])==(False,None)
    assert put(roots[1])==(False,None)
    assert put(roots[0])[0] and put(roots[1])[0]
    token=m._CURRENT_RESPONSE_OPTIONS.set(options(roots[0]))
    try:m._context_delta_budget_error({'success':True,'root':roots[0]},128,'same')
    finally:m._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert put(roots[1])[0] and put(roots[0])==(False,None)
    initial={'success':True,'context':{'items':['original']},'request_id':'r1'}
    assert put(roots[0],key='mutable',value=initial)==(False,None)
    initial['context']['items'].append('later projection mutation')
    repeated,previous=put(roots[0],key='mutable',value={'success':True,'context':{'items':['new']},'request_id':'r2'})
    assert repeated is False and previous=={'success':True,'context':{'items':['original']},'request_id':'r1'}
    # Scope the actual selection, not just root/task/action. Large or non-JSON
    # values and oversized raw keys degrade truthfully without storing a key.
    before=len(m._REUSE_VALUES)
    assert put(roots[0],args={'action':'context','root':roots[0],'query':'x'*9000})==(False,None)
    assert put(roots[0],args={'action':'context','root':roots[0],'query':list(range(600))})==(False,None)
    assert len(m._REUSE_VALUES)==before
    token=m._CURRENT_RESPONSE_OPTIONS.set(options(roots[0],key='x'*161))
    try:assert reuse_state('x'*160,{'success':True})==(False,None)
    finally:m._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert len(m._REUSE_VALUES)==before
    # Missing SDK identity must never use the shared process as a session.
    m.prepare_shared_http_transport()
    assert put(roots[0])==(False,None)
    assert len(m._REUSE_VALUES)==before
    with patch('local_ai_hub.mcp_response_budget.get_mcp_server_module',side_effect=AssertionError('no-key lookup')):
        assert reuse_state('',{'success':True})==(False,None)
    print('reuse scope direct witness passed');raise SystemExit(0)

m.prepare_shared_http_transport();m._STATIC_SURFACE_ATTEMPTED=True
m._REUSE_DIGESTS.clear();m._REUSE_VALUES.clear()
seen_sessions=[];calls=[];content={'value':'Synthetic context fact: own response evidence only.'}
barrier=None

def post(path,payload,**kwargs):
    context=request_ctx.get()
    seen_sessions.append(weakref.ref(context.session))
    calls.append((path,payload.get('root'),payload.get('query')))
    if barrier is not None:barrier.wait(5)
    if path=='/api/context/pack':
        return {'success':True,'root':payload['root'],'context':content['value'],'context_id':'ctx_fixture','query':payload['query'],'complete':True}
    if path=='/api/repo/profile':return {'success':True,'root':payload['root'],'profile':'synthetic-profile'}
    raise AssertionError(path)

HEADERS={'Accept':'application/json, text/event-stream'}
INIT={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'synthetic-fixture','version':'1'}}}
with patch.object(m.CLIENT,'post',post),patch.object(m._ACCOUNTING_REPORTER,'record',lambda _event:None),patch.object(m.CONTEXT_LEDGER,'record',lambda **_kw:None):
    service=HTTPMCPService(port=0,server=m.mcp);service.start(timeout=5);url=f'http://127.0.0.1:{service.port}/mcp'
    try:
        with httpx.Client(timeout=5,trust_env=False) as client:
            def init():
                response=client.post(url,headers=HEADERS,json=INIT);assert response.status_code==200
                token=response.headers['mcp-session-id']
                assert client.post(url,headers={**HEADERS,'Mcp-Session-Id':token},json={'jsonrpc':'2.0','method':'notifications/initialized'}).status_code==202
                return token
            a,b=init(),init();assert a!=b
            def call(token,root,index,*,query='synthetic fact',key='same-key',action='context',extra=None):
                args={'action':action,'root':root,'reuse_key':key,'response_profile':'delta','max_response_tokens':2048}
                if action=='context':args['query']=query
                if extra:args.update(extra)
                response=client.post(url,headers={**HEADERS,'Mcp-Session-Id':token},json={'jsonrpc':'2.0','id':index,'method':'tools/call','params':{'name':'local_ai_repo','arguments':args}})
                assert response.status_code==200,response.text
                result=response.json()['result']['structuredContent'];assert result['success'] is True,result
                return result
            def full(value):assert value.get('context')==content['value'] and 'delta' not in value and value.get('unchanged') is not True,value
            def unchanged(value):assert value.get('unchanged') is True and value.get('delta')=={'changed':{},'added':{},'removed':[]},value
            if scenario=='authority':
                full(call(a,roots[0],2));unchanged(call(a,roots[0],3))
                full(call(b,roots[0],2));unchanged(call(b,roots[0],3))
                # A-B-A for roots and actual query selection.
                full(call(a,roots[1],4));unchanged(call(a,roots[0],5))
                full(call(a,roots[0],6,query='different selection'));unchanged(call(a,roots[0],7))
                full(call(a,roots[0],8,query='synthetic fact',extra={'workspace':'other'}))
                unchanged(call(a,roots[0],9))
                p=call(a,roots[0],10,action='profile');assert 'delta' not in p and p.get('unchanged') is not True,p
                unchanged(call(a,roots[0],11))
                content['value']='Synthetic changed context fact.'
                changed=call(a,roots[0],12);assert changed['delta']['changed']['context']==content['value'],changed
                changed_b=call(b,roots[0],4);assert changed_b['delta']['changed']['context']==content['value'],changed_b
                assert len(calls)==14,len(calls)
            elif scenario=='close_cap':
                m.RESPONSE_REUSE_LIMIT=3
                for i in range(4):full(call(a,roots[0],i+2,key='key-'+str(i)))
                assert len(m._REUSE_VALUES)==len(m._REUSE_DIGESTS)==3
                assert all(isinstance(k[0],weakref.ReferenceType) for k in m._REUSE_VALUES)
                full(call(a,roots[0],6,key='key-0'))  # oldest baseline evicted
                assert client.delete(url,headers={**HEADERS,'Mcp-Session-Id':a}).status_code in (200,204)
                c=init();assert c not in (a,b)
                full(call(c,roots[0],2,key='key-2'));unchanged(call(c,roots[0],3,key='key-2'))
                # Two oversized keys with the same echoed prefix can never alias.
                long='x'*160
                full(call(c,roots[0],4,key=long+'1'));full(call(c,roots[0],5,key=long+'2'))
                assert len(m._REUSE_VALUES)==len(m._REUSE_DIGESTS)==3
                assert len({ref for ref in seen_sessions})>=2
            else:
                assert scenario=='concurrent'
                barrier=threading.Barrier(2)
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    jobs=[pool.submit(call,token,roots[0],2) for token in (a,b)]
                    for job in jobs:full(job.result(timeout=10))
                barrier=None
                unchanged(call(a,roots[0],3));unchanged(call(b,roots[0],3))
                assert len(calls)==4
            assert len({ref for ref in seen_sessions})>=2
    finally:service.stop(timeout=5)
    # Cache keys own weak references only, not SDK session objects/transports.
    assert all(isinstance(k[0],weakref.ReferenceType) for k in m._REUSE_VALUES)
    gc.collect()
print('reuse scope wire witness passed')
'''

@pytest.mark.parametrize('scenario',['authority','close_cap','concurrent','direct'])
def test_response_reuse_scope(tmp_path,scenario):
    home=tmp_path/'home';home.mkdir()
    config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\nport=41997\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="off"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None)
    root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='generic_mcp',HOME=str(home),USERPROFILE=str(home),REUSE_SCOPE_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=45)
    assert result.returncode==0,result.stdout[-2000:]+result.stderr[-5000:]
    assert 'reuse scope' in result.stdout and 'witness passed' in result.stdout
