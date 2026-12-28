"""The actual registered repo tool has reversible feature-projected inputs."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_DRIVER=r'''
import asyncio
import inspect
import json
import os
from pathlib import Path
from typing import get_args
from unittest.mock import patch
from mcp import types
from local_ai_hub import mcp_server as m
m._STATIC_SURFACE_ATTEMPTED=True

async def main():
    root=str(Path.cwd())
    handler=m.mcp._mcp_server.request_handlers[types.ListToolsRequest]
    async def listing():
        reply=await handler(types.ListToolsRequest(params={}))
        return next(t for t in json.loads(reply.model_dump_json(by_alias=True,exclude_none=True))['tools'] if t['name']=='local_ai_repo')['inputSchema']
    calls=[]
    edits=[{'path':'fixture.py','old':'before','new':'after'}]
    args={'action':'batch_replace','root':root,'edits':edits,'dry_run':True,'owner':'execution-17','lease_id':'lease_0123456789abcdefabcd'}
    def post(path,payload,**kwargs):
        calls.append((path,payload));return {'success':True,'applied':False,'dry_run':True}
    async def step(enabled):
        schema=await listing();sig=inspect.signature(m.local_ai_repo);original=inspect.signature(inspect.unwrap(m.local_ai_repo))
        props=schema['properties'];actions=props['action']['enum']
        assert ('batch_replace' in actions)==enabled
        assert ('edits' in props)==enabled and ('dry_run' in props)==enabled
        assert ('batch_replace' in get_args(sig.parameters['action'].annotation))==enabled
        result=await m.mcp.call_tool('local_ai_repo',args)
        wire=result[1] if isinstance(result,tuple) else json.loads(result[0].text)
        if enabled:
            assert wire['success'] is True,wire
            assert calls[-1]==('/api/code/batch_replace',{'root':root,'edits':edits,'dry_run':True,'owner':'execution-17','lease_id':'lease_0123456789abcdefabcd'}),calls
        else:
            assert wire['success'] is False,wire
        return sig,original,schema
    with patch.object(m.CLIENT,'post',post),patch.object(m._ACCOUNTING_REPORTER,'record',lambda _event:None),patch.object(m.CONTEXT_LEDGER,'record',lambda **_kw:None):
        initial=os.environ['START_ENABLED']=='1'
        sequence=[initial,not initial,initial,not initial,True]
        observed=[];full=None
        # First establish actual wire dispatch/denial in every state, before
        # asserting the broken introspection round trip in the unpatched source.
        for enabled in sequence:
            m.CFG['features']['batch_replacement']=enabled
            before=len(calls);sig,original,schema=await step(enabled)
            assert len(calls)-before==int(enabled)
            observed.append((enabled,sig,original,schema,m._tool_catalog_schema_tokens()))
        print('dispatches',len(calls),'states',len(observed))
        estimates={}
        for enabled,sig,original,schema,estimate in observed:
            expected=[n for n in original.parameters if enabled or n not in {'edits','dry_run'}]
            assert list(sig.parameters)==expected,{'enabled':enabled,'missing':set(expected)-set(sig.parameters)}
            assert estimate>0
            assert estimates.setdefault(enabled,estimate)==estimate
            if enabled:
                bound=sig.bind(**args);assert bound.arguments['edits']==edits and bound.arguments['dry_run'] is True
                if full is None:full=str(sig)
                else:assert str(sig)==full
        print('repo signature roundtrip passed')
asyncio.run(main())
'''

@pytest.mark.parametrize('agent',['codex','opencode'])
@pytest.mark.parametrize('initial',[True,False])
def test_actual_repo_signature_and_dispatch_roundtrip(tmp_path,agent,initial):
    home=tmp_path/'home';home.mkdir()
    config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\nport=41997\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[features]\nbatch_replacement='+('true' if initial else 'false')+'\n[telemetry]\nmode="off"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None)
    root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT=agent,HOME=str(home),USERPROFILE=str(home),START_ENABLED='1' if initial else '0',PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stdout[-2000:]+result.stderr[-4000:]
    assert 'repo signature roundtrip passed' in result.stdout
