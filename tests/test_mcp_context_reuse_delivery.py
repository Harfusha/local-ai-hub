"""A context baseline is not established by a failed/truncated wire result."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

_DRIVER=r'''
import concurrent.futures
import json
import os
import threading
from pathlib import Path
from unittest.mock import patch
import httpx
from local_ai_hub import mcp_server as m
from local_ai_hub.mcp_http import HTTPMCPService
m.prepare_shared_http_transport();m._STATIC_SURFACE_ATTEMPTED=True
m._REUSE_DIGESTS.clear();m._REUSE_VALUES.clear()
root=str(Path.cwd().resolve());text={'value':'SYNTHETIC bounded context line. '*40};calls=[]
headers={'Accept':'application/json, text/event-stream'}
init={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'synthetic-fixture','version':'1'}}}

def post(path,payload,**kwargs):
    assert path=='/api/context/pack';calls.append(payload['query'])
    return {'success':True,'root':root,'context':text['value'],'context_id':'ctx_fixture','query':payload['query'],'complete':True}

def full(value):assert value.get('success') is True and value.get('context')==text['value'] and 'delta' not in value and value.get('unchanged') is not True,value

def unchanged(value):assert value.get('success') is True and value.get('unchanged') is True and value.get('delta')=={'changed':{},'added':{},'removed':[]},value

with patch.object(m.CLIENT,'post',post),patch.object(m._ACCOUNTING_REPORTER,'record',lambda _event:None),patch.object(m.CONTEXT_LEDGER,'record',lambda **_kw:None):
    service=HTTPMCPService(port=0,server=m.mcp);service.start(timeout=5);url=f'http://127.0.0.1:{service.port}/mcp'
    try:
        with httpx.Client(timeout=8,trust_env=False) as client:
            token=client.post(url,headers=headers,json=init).headers['mcp-session-id'];h={**headers,'Mcp-Session-Id':token}
            assert client.post(url,headers=h,json={'jsonrpc':'2.0','method':'notifications/initialized'}).status_code==202
            def call(key,budget,index):
                p={'jsonrpc':'2.0','id':index,'method':'tools/call','params':{'name':'local_ai_repo','arguments':{'action':'context','root':root,'query':'synthetic fact','reuse_key':key,'response_profile':'delta','max_response_tokens':budget}}}
                r=client.post(url,headers=h,json=p);assert r.status_code==200,r.text
                return r.json()['result']['structuredContent']
            scenario=os.environ['ACK_SCENARIO']
            if scenario=='initial_small':
                for i,b in enumerate((128,256,512)):
                    key='fixture-'+str(i);first=call(key,b,2+i*3)
                    assert first.get('success') is False or (first.get('truncated') is True and len(first.get('context',''))<len(text['value'])),first
                    full(call(key,2048,3+i*3))
                    unchanged(call(key,2048,4+i*3))
                assert len(calls)==9
            elif scenario=='changed_small':
                full(call('fixture',2048,2));unchanged(call('fixture',2048,3))
                text['value']='SYNTHETIC changed context line. '*40
                first=call('fixture',128,4);assert first.get('success') is False,first
                full(call('fixture',2048,5));unchanged(call('fixture',2048,6))
                text['value']='SYNTHETIC next change. '*30
                changed=call('fixture',2048,7);assert changed.get('delta',{}).get('changed',{}).get('context')==text['value'],changed
                unchanged(call('fixture',2048,8));assert len(calls)==7
            else:
                assert scenario=='pending'
                # Let the first worker finish _compact but block before its
                # result enters final wire projection. A second same-key call
                # must still get full context, since first has no wire receipt.
                entered=threading.Event();release=threading.Event();original=m._context_pack_projection;lock=threading.Lock();
                def blocked(*args,**kwargs):
                    value=original(*args,**kwargs)
                    with lock:
                        block=not entered.is_set()
                        if block:entered.set()
                    if block:assert release.wait(5)
                    return value
                with patch.object(m,'_context_pack_projection',blocked),concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    a=pool.submit(call,'fixture',2048,2)
                    try:
                        assert entered.wait(5)
                        full(pool.submit(call,'fixture',2048,3).result(timeout=6))
                    finally:release.set()
                    full(a.result(timeout=6))
                unchanged(call('fixture',2048,4));assert len(calls)==3
    finally:service.stop(timeout=5)
print('context reuse delivery witness passed')
'''

@pytest.mark.parametrize('scenario',['initial_small','changed_small','pending'])
def test_actual_context_baseline_requires_complete_wire_receipt(tmp_path,scenario):
    home=tmp_path/'home';home.mkdir()
    config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\nport=41997\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="off"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None)
    root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='generic_mcp',HOME=str(home),USERPROFILE=str(home),ACK_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=45)
    assert result.returncode==0,result.stdout[-2000:]+result.stderr[-5000:]
    assert 'context reuse delivery witness passed' in result.stdout
