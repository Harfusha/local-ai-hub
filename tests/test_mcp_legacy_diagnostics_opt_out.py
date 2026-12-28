"""Persisted live opt-out fences legacy MCP diagnostics after dispatch and lock waits."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

_DRIVER=r'''
import asyncio, json, os, threading
from pathlib import Path
from unittest.mock import patch
from local_ai_hub import mcp_server as m, agent_telemetry as at
config=Path(os.environ['LOCAL_AI_CONFIG']);log=Path(os.environ['LOCAL_AI_TELEMETRY_LOG']);original=config.read_text()
assert m.detailed_diagnostics_enabled(m.CFG)
rec=at.get_agent_telemetry();assert rec.mode=='full'
def off():config.write_text(original.replace('mode="full"','mode="off"'))
def full():config.write_text(original)
def rows():return len(log.read_text().splitlines()) if log.exists() else 0
observed=[]
scenario=os.environ['LEGACY_DIAG_SCENARIO']
@m._instrumented_tool()
def local_ai_task(action):
    if action=='toggle_off':off()
    raise ConnectionError('synthetic unavailable')

def fail(action):
    try:local_ai_task(action)
    except ConnectionError:pass
    else:raise AssertionError('expected synthetic exception')

with patch.object(m,'configured_state_dir',lambda *a,**kw: Path(os.environ['LOCAL_AI_HOME'])),patch.object(m,'load_operational_mode',lambda _p:object()),patch.object(m,'_classify_mcp_operation',lambda *a:('task',False)),patch.object(m,'operational_mode_gate_error',lambda *a,**kw:None),patch.object(m,'ENDPOINT_STATS',None),patch.object(m.ADOPTION_METRICS,'_write_row',lambda *a,**kw:True),patch.object(m._ACCOUNTING_REPORTER,'record',lambda e:observed.append(e)),patch.object(m.CLIENT,'get',lambda *a,**kw:{'hub_online':True,'scheduler':{},'observability':{}}):
    if scenario=='direct_exception':
        fail('review');assert rows()==1
        fail('toggle_off');assert not m.detailed_diagnostics_enabled(m.CFG)
        assert rows()==1 and rec.summary()['total_events']==1,(rows(),rec.summary())
        full();fail('review');assert rows()==2
    elif scenario=='sdk_finalization':
        def call():return asyncio.run(m.mcp.call_tool('local_ai_status',{'detail':'brief'}))[1]
        assert call()['success'] is True and rows()==1
        budget=m._mcp_budget_payload
        def changed(*a,**kw):off();return budget(*a,**kw)
        with patch.object(m,'_mcp_budget_payload',changed):assert call()['success'] is True
        assert rows()==1 and rec.summary()['total_events']==1,(rows(),rec.summary())
        full();assert call()['success'] is True and rows()==2
        off()
        def enabled_during_dispatch(*a,**kw):full();return {'hub_online':True,'scheduler':{},'observability':{}}
        with patch.object(m.CLIENT,'get',enabled_during_dispatch):assert call()['success'] is True
        assert rows()==2
    elif scenario=='request_id':
        def account():m._record_tool_accounting(tool_name='local_ai_task',arguments={'action':'reason'},response={'success':True},measured={},metadata={},event_id='fixture-event',include_request_id=True,attribution_request_id='req_0123456789ab',record_agent_diagnostics=True)
        account();assert observed[-1]['request_id']=='req_0123456789ab' and rows()==1
        off();account();assert 'request_id' not in observed[-1] and rows()==1
        full();account();assert observed[-1]['request_id']=='req_0123456789ab' and rows()==2
    elif scenario=='writer_lock':
        class ObservedLock:
            def __init__(self):self.lock=threading.Lock();self.entered=threading.Event()
            def __enter__(self):self.entered.set();self.lock.acquire()
            def __exit__(self,*_a):self.lock.release()
        lock=ObservedLock();rec._lock=lock
        lock.lock.acquire();thread=threading.Thread(target=lambda:at.record_agent_event('fixture','local_ai_status',write_allowed=lambda:m.detailed_diagnostics_enabled(m.CFG)))
        thread.start()
        try:assert lock.entered.wait(3);off()
        finally:lock.lock.release();thread.join(3)
        assert not thread.is_alive() and rows()==0 and rec.summary()['total_events']==0
        full();at.record_agent_event('fixture','local_ai_status',write_allowed=lambda:m.detailed_diagnostics_enabled(m.CFG));assert rows()==1
    else:
        assert scenario=='scan_count'
        checker=m.detailed_diagnostics_enabled;calls=[]
        def counted(cfg):calls.append(1);return checker(cfg)
        # Observe only foreground layer scans, excluding the existing adoption
        # worker's independent live checks.
        with patch.object(m,'ADOPTION_METRICS',None),patch.object(m,'detailed_diagnostics_enabled',counted):
            value=asyncio.run(m.mcp.call_tool('local_ai_status',{'detail':'brief'}))[1]
            assert value['success'] is True and rows()==1,(value.get('success'),rows())
        print('ordinary foreground full-policy scans',len(calls));assert len(calls)==4,calls
    assert m._ADOPTION_REPORTER.wait_idle(3)
'''

@pytest.mark.parametrize('scenario',['direct_exception','sdk_finalization','request_id','writer_lock','scan_count'])
def test_live_opt_out_fences_legacy_mcp_diagnostics(tmp_path,scenario):
    home=tmp_path/'home';home.mkdir();config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="full"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None)
    root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='codex',HOME=str(home),USERPROFILE=str(home),LOCAL_AI_HOME=str(home),LOCAL_AI_TELEMETRY_LOG=str(tmp_path/'agents.jsonl'),LEGACY_DIAG_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=25)
    assert result.returncode==0,result.stdout+result.stderr[-3000:]
