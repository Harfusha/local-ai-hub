"""Published catalog estimate follows real configured authority, not a process cache."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

_DRIVER=r'''
import asyncio
import copy
import json
import os
import threading
from pathlib import Path
from unittest.mock import patch
from mcp import types
from local_ai_hub import mcp_server as m
from local_ai_hub.mcp_accounting import tool_catalog_schema_tokens
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.static_capability_surface import build_static_capability_surface

m._STATIC_SURFACE_ATTEMPTED=True

async def main():
    handler=m.mcp._mcp_server.request_handlers[types.ListToolsRequest]
    async def listing():
        return json.loads((await handler(types.ListToolsRequest(params={}))).model_dump_json(by_alias=True,exclude_none=True))['tools']
    def actions(tools,name):
        return next(t['inputSchema']['properties']['action']['enum'] for t in tools if t['name']==name)
    def fresh_estimate():
        return tool_catalog_schema_tokens(m._all_desc_map,set(m.FEATURES.disabled_tools),m.__dict__)
    events=[]
    def accounting():
        m._record_tool_accounting(tool_name='local_ai_status',arguments={},response={'success':True},measured={},metadata={})
        return events[-1]['tool_schema_tokens_est']
    with patch.object(m._ACCOUNTING_REPORTER,'record',events.append),patch.object(m.CONTEXT_LEDGER,'record',lambda **_kw:None),patch.object(m.CLIENT._client,'read_static_capability_surface',side_effect=AssertionError('unexpected network discovery')):
        initial=await listing();assert 'reason' in actions(initial,'local_ai_task')
        expected=fresh_estimate();assert accounting()==expected>0
        scenario=os.environ['CATALOG_ACCOUNTING_SCENARIO']
        if scenario=='authority':
            m.CFG['features']['batch_replacement']=False
            narrowed=await listing();assert 'batch_replace' not in actions(narrowed,'local_ai_repo')
            next_expected=fresh_estimate();assert next_expected!=expected
            assert accounting()==next_expected
            server=copy.deepcopy(m.CFG);server['_hardware']={'profile':'high','platform':'win32','os':'windows','arch':'AMD64','ram':{'total_gb':32,'available_gb':10},'gpus':[{'vendor':'nvidia','integrated':False,'name':'fixture','vram_mb':4096}],'openvino_devices':[],'npus':[]}
            code,receipt=build_static_capability_surface(server);assert code==200 and receipt['text_capability_profile']=='low'
            assert m._adopt_static_surface(receipt)
            low=await listing();assert 'reason' not in actions(low,'local_ai_task')
            final=fresh_estimate();assert final<next_expected
            assert accounting()==final
            m.CFG['_static_capability_config_revision']='b'*64
            recovered=await listing();assert 'reason' in actions(recovered,'local_ai_task')
            assert accounting()==fresh_estimate()==next_expected
        elif scenario=='reuse':
            # Unchanged tools/list, mode changes and every tool accounting event
            # use the existing immutable estimate and never render descriptions.
            with patch.dict(m._all_desc_map,{name:lambda: (_ for _ in ()).throw(AssertionError('unexpected description build')) for name in m._all_desc_map}):
                for mode in ('gaming','preprocessing','active'):
                    set_operational_mode(Path(m.CFG['server']['state_dir']),mode)
                    assert await listing()==initial
                    assert accounting()==expected
            counts={name:0 for name in m._all_desc_map}
            def counted(name,fn):
                def call():
                    counts[name]+=1;return fn()
                return call
            with patch.dict(m._all_desc_map,{name:counted(name,fn) for name,fn in m._all_desc_map.items()}):
                m.CFG['features']['batch_replacement']=False
                narrowed=await listing();assert 'batch_replace' not in actions(narrowed,'local_ai_repo')
                assert all(n==1 for n in counts.values()),counts
                value=accounting();assert value!=expected
                assert accounting()==value
                assert all(n==1 for n in counts.values()),counts
        else:
            assert scenario=='race'
            entered=threading.Event();recorded=threading.Event();observations=[]
            old=m._all_desc_map['local_ai_repo']
            def block():
                entered.set();assert recorded.wait(5);return old()
            def worker():
                assert entered.wait(5);observations.append(accounting());recorded.set()
            thread=threading.Thread(target=worker,daemon=True);thread.start()
            with patch.dict(m._all_desc_map,{'local_ai_repo':block}):
                m.CFG['features']['batch_replacement']=False
                narrowed=await listing();assert 'batch_replace' not in actions(narrowed,'local_ai_repo')
            thread.join(5);assert not thread.is_alive();assert observations==[expected],observations
            changed=fresh_estimate();assert changed!=expected and accounting()==changed
            # Failed description build must not publish the uninstalled generation.
            m.CFG['features']['batch_replacement']=True
            with patch.dict(m._all_desc_map,{'local_ai_repo':lambda: (_ for _ in ()).throw(RuntimeError('fixture descriptor error'))}):
                try:await listing()
                except RuntimeError:pass
                else:raise AssertionError('expected failed descriptor reconciliation')
            assert accounting()==changed
            assert await listing()==initial
            # The estimator intentionally retains its existing descriptor/signature
            # formula. Compare the freshly published descriptors themselves;
            # a separate legacy signature-restoration defect is not masked here.
            assert accounting()==fresh_estimate()
    print('accounting generation witness passed')
asyncio.run(main())
'''

@pytest.mark.parametrize('agent',['codex','opencode'])
@pytest.mark.parametrize('scenario',['authority','reuse','race'])
def test_catalog_accounting_generation(tmp_path,agent,scenario):
    home=tmp_path/'home';home.mkdir()
    config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\nport=41997\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="minimal"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None)
    root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT=agent,HOME=str(home),USERPROFILE=str(home),CATALOG_ACCOUNTING_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stderr[-5000:]
    assert 'accounting generation witness passed' in result.stdout
