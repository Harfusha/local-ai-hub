"""Bounded context projection does not repeatedly rediscover its live service."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

_DRIVER=r'''
import hashlib,json,os,sys,time,types
from unittest.mock import patch
from local_ai_hub import mcp_server as m,mcp_response_budget as b
orig=b.get_mcp_server_module;c=[0]
def count():c[0]+=1;return orig()
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
scenario=os.environ['BOUND_PROJECTION_SCENARIO']
with patch.object(b,'get_mcp_server_module',count):
    if scenario=='large':
        raw={'cancel':{'items':[{'nested':[{'reason':'fixture','value':i} for i in range(64)]} for _ in range(64)]}}
        t=time.perf_counter();v=b._bound_context_json(raw);large_count=c[0];large_ms=(time.perf_counter()-t)*1000
        assert len(v['cancel']['items'])==64 and len(v['cancel']['items'][0]['nested'])==64
        assert v['cancel']['items'][0]['nested'][0]=={'reason':'[…depth…]','value':'[…depth…]'}
        c[0]=0;raw={'items':[{'cancel':{'reason':'fixture'},'success':True} for i in range(1000)]};p={'items':[{'success':True} for i in range(1000)]};t=time.perf_counter();ret=m._preserve_contract_state(raw,p);preserve_count=c[0];preserve_ms=(time.perf_counter()-t)*1000
        assert ret['items'][0]['cancel']=={'reason':'fixture'} and ret['items'][-1]['cancel']=={'reason':'fixture'}
        print(json.dumps({'large_digest':digest(v),'preserve_digest':digest(ret),'large_scans':large_count,'preserve_scans':preserve_count,'large_ms':large_ms,'preserve_ms':preserve_ms}),flush=True)
        assert large_count==1 and preserve_count==0
        assert digest(v)=='bcbc9fef8d3b604f8428ca71a388c6fcb4372ad252222195908c787506090b3b'
        assert digest(ret)=='b0106e512dd5c7a8a31ced861f9a3bea07af72a1693391d9ebf6e537f719d28f'
    elif scenario=='bounds':
        assert b._bound_context_json('x'*8000)=='x'*6000
        assert b._bound_context_json(['x'],depth=6)=='[…depth…]'
        assert b._bound_context_json(None) is None and b._bound_context_json(True) is True and b._bound_context_json(123)==123
        assert c[0]==0
        v=b._bound_context_json({str(i)+'x'*200:list(range(70)) for i in range(70)})
        assert len(v)==64 and all(len(k)<=160 and value==list(range(64)) for k,value in v.items()) and c[0]==1
        class Synthetic:
            def __str__(self):return 'y'*700
        assert b._bound_context_json(Synthetic())=='y'*600 and c[0]==1
    else:
        assert scenario=='authority'
        name='local_ai_hub._mcp_server_bounded_projection_fixture';alt=types.ModuleType(name)
        alt._bound_context_json=lambda value,depth=0:('fixture-alt',value,depth)
        sys.modules[name]=alt
        try:
            assert b._bound_context_json({'value':1})=={'value':('fixture-alt',1,1)}
        finally:del sys.modules[name]
        assert b._bound_context_json({'value':1})=={'value':1}
        with patch.object(m,'_bound_context_json',lambda value,depth=0:('explicit-root-hook',value,depth)):
            v=m._preserve_contract_state({'cancel':{'x':1}},{})
            assert v['cancel']==('explicit-root-hook',{'x':1},0)
        assert m._preserve_contract_state({'cancel':{'x':1}},{})['cancel']=={'x':1}
'''

@pytest.mark.parametrize('scenario',['large','bounds','authority'])
def test_bound_context_current_service_snapshot(tmp_path,scenario):
    home=tmp_path/'home';home.mkdir();config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="off"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None);root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='codex',HOME=str(home),USERPROFILE=str(home),LOCAL_AI_HOME=str(home),BOUND_PROJECTION_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=30)
    print(result.stdout,end='');assert result.returncode==0,result.stdout+result.stderr[-3000:]
