"""MCP caller-supplied labels never persist outside the authored registry."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from local_ai_hub.operation_contracts import mcp_accounting_labels


def test_authored_labels_and_canonical_accounting_sentinels():
    assert mcp_accounting_labels('local_ai_repo','source')==('local_ai_repo','source')
    assert mcp_accounting_labels('local_ai_artifact','source')==('local_ai_artifact','source')
    assert mcp_accounting_labels('local_ai_task','reason')==('local_ai_task','reason')
    assert mcp_accounting_labels('local_ai_repo','Search')==('local_ai_repo','invalid')
    assert mcp_accounting_labels('local_ai_repo','default')==('local_ai_repo','invalid')
    assert mcp_accounting_labels('local_ai_repo','default',recorded_labels=True)==('local_ai_repo','default')
    assert mcp_accounting_labels('local_ai_status',None)==('local_ai_status','default')
    assert mcp_accounting_labels('unknown-tool-sentinel','source')==('unknown','invalid')
    assert mcp_accounting_labels('unknown','default',recorded_labels=True)==('unknown','default')
    assert mcp_accounting_labels({'raw':'tool'},['raw','action'])==('unknown','invalid')

_DRIVER=r'''
import asyncio,json,os,sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from local_ai_hub import mcp_server as m,http_server
from local_ai_hub.http_admin import HTTPAdminMixin
from local_ai_hub.endpoint_stats import EndpointStatsStore
from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.token_accounting import tool_request_tokens
root=Path.cwd().resolve();event_root=str(root);events=[];ledger=[];metadata=[]
raw_action='synthetic-private-label-abc';raw_tool='synthetic-private-tool-xyz';scenario=os.environ['SAFE_MCP_LABEL_SCENARIO']
def no_raw(value):
    raw=str(value);assert raw_action not in raw and raw_tool not in raw,raw
class Handler(HTTPAdminMixin):
    def _send(self,code,body):self.receipt=(code,body)

def server_receipt(inputs):
    endpoint=EndpointStatsStore(root/'server-endpoints');telemetry=TelemetryStore(root/'server-telemetry',mode='full',flush_interval_seconds=.05)
    observed=[];original=telemetry.record_tool_accounting
    def record(event):
        if event.get('tool')!='local_ai_telemetry':observed.append(dict(event))
        return original(event)
    try:
        with patch.object(telemetry,'record_tool_accounting',record),patch.object(http_server,'APP',SimpleNamespace(telemetry=telemetry,endpoint_stats=endpoint)):
            h=Handler();assert h._handle_telemetry_post('/api/telemetry/tool-accounting',{'events':inputs})
        assert telemetry.flush(4)
        with sqlite3.connect(telemetry.path) as con:rows=con.execute("SELECT action,task_type,stage FROM events WHERE event_type='tool_accounting' ORDER BY rowid").fetchall()
        labels=[r['name'] for r in endpoint.get_stats(root=event_root,include_unused=False)['items']]
        return h.receipt,observed,rows,labels
    finally:telemetry.close();endpoint.close()

if scenario=='sdk':
    with patch.object(m,'ENDPOINT_STATS',None),patch.object(m._ACCOUNTING_REPORTER,'record',events.append),patch.object(m.CONTEXT_LEDGER,'record',lambda **kw:ledger.append(kw)):
        for tool,args in [('local_ai_task',{'action':raw_action,'root':event_root}),(raw_tool,{'action':raw_action,'root':event_root})]:
            value=asyncio.run(m.mcp.call_tool(tool,args))[1];assert value['success'] is False
            assert events[-1]['agent_tool_request_tokens_est']==tool_request_tokens(tool,args)
    assert [(e['tool'],e['operation']) for e in events]==[('local_ai_task','invalid'),('unknown','invalid')]
    assert [(e['tool'],e['operation']) for e in ledger]==[('local_ai_task','invalid'),('unknown','invalid')]
    no_raw(events);no_raw(ledger)
    receipt,observed,rows,labels=server_receipt(events)
    assert receipt[1]['accepted']==2 and receipt[1]['rejected']==0
    assert {r[0] for r in rows}=={'local_ai_task','unknown'} and set(labels)=={'local_ai_task:invalid','unknown:invalid'}
    no_raw(observed);no_raw(rows);no_raw(labels)
    assert m._ADOPTION_REPORTER.wait_idle(3);no_raw(m.ADOPTION_METRICS.report(include_activity=True))
elif scenario=='direct':
    original_meta=m.set_metadata
    def observe_meta(**kw):metadata.append(kw);return original_meta(**kw)
    with patch.object(m._ACCOUNTING_REPORTER,'record',events.append),patch.object(m.CONTEXT_LEDGER,'record',lambda **kw:ledger.append(kw)),patch.object(m,'set_metadata',observe_meta),patch.object(m,'_classify_mcp_operation',lambda *_a:('task',False)),patch.object(m,'operational_mode_gate_error',lambda *a,**kw:None),patch.object(m,'validate_operation_output',lambda *_a:None):
        @m._instrumented_tool()
        def local_ai_task(action):return {'success':False,'error':'synthetic fixture error'}
        assert local_ai_task(raw_action)['success'] is False
        args={'action':raw_action,'root':event_root}
        m._record_tool_accounting(tool_name=raw_tool,arguments=args,response={'success':False},measured={},metadata={},event_id='direct-unknown-fixture',call_success=False,record_agent_diagnostics=True)
        assert events[-1]['agent_tool_request_tokens_est']==tool_request_tokens(raw_tool,args)
    assert metadata[-1]['activity']=='local_ai_task:invalid'
    assert [(e['tool'],e['operation']) for e in events]==[('local_ai_task','invalid'),('unknown','invalid')]
    assert [(e['tool'],e['operation']) for e in ledger]==[('local_ai_task','invalid'),('unknown','invalid')]
    no_raw(events);no_raw(ledger);no_raw(metadata)
    log=Path(os.environ['LOCAL_AI_TELEMETRY_LOG']);records=[json.loads(line) for line in log.read_text().splitlines()]
    assert [(e['tool'],e['action']) for e in records]==[('local_ai_task','invalid'),('unknown','invalid')];no_raw(records)
    assert m._ADOPTION_REPORTER.wait_idle(3)
else:
    assert scenario=='server_ingress'
    inputs=[{'tool':'local_ai_task','operation':raw_action,'action':raw_action,'root':event_root,'event_id':'fixture-1','success':False},
            {'tool':raw_tool,'action':raw_action,'root':event_root,'event_id':'fixture-2','success':False},
            {'tool':'local_ai_artifact','operation':'source','root':event_root,'event_id':'fixture-3','success':True},
            {'tool':'local_ai_task','operation':'reason','operation_outcome':'used','root':event_root,'event_id':'fixture-4','request_id':'req_0123456789ab','success':True},
            {'tool':'local_ai_telemetry','operation':raw_action,'root':event_root,'event_id':'fixture-5','success':False}]
    receipt,observed,rows,labels=server_receipt(inputs)
    assert receipt[1]=={'success':True,'accepted':4,'rejected':1,'rejection_reasons':{'self_accounting':1}},receipt
    assert [(e['tool'],e['operation']) for e in observed]==[('local_ai_task','invalid'),('unknown','invalid'),('local_ai_artifact','source'),('local_ai_task','reason')]
    assert all('action' not in e for e in observed);no_raw(observed)
    assert set(labels)=={'local_ai_task:invalid','unknown:invalid','local_ai_artifact:source','local_ai_task:reason'},labels
    assert ('local_ai_task','reason','mcp_result_used') in rows and len(rows)==4;no_raw(rows)
    # Direct recorder ingress is independently guarded even without HTTP.
    telemetry=TelemetryStore(root/'direct-telemetry',mode='full',flush_interval_seconds=.05)
    try:
        assert telemetry.record_tool_accounting({'tool':raw_tool,'operation':raw_action}) is True
        assert telemetry.record_tool_accounting({'tool':'local_ai_telemetry','operation':raw_action}) is False
        assert telemetry.flush(4)
        with sqlite3.connect(telemetry.path) as con:direct=con.execute("SELECT action,task_type FROM events WHERE event_type='tool_accounting'").fetchall()
        assert direct==[('unknown','')],direct;no_raw(direct)
    finally:telemetry.close()
'''

@pytest.mark.parametrize('scenario',['sdk','direct','server_ingress'])
def test_actual_mcp_accounting_canonical_labels(tmp_path,scenario):
    home=tmp_path/'home';home.mkdir();config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="full"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None);root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='codex',HOME=str(home),USERPROFILE=str(home),LOCAL_AI_HOME=str(home),LOCAL_AI_TELEMETRY_LOG=str(tmp_path/'agents.jsonl'),SAFE_MCP_LABEL_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=35)
    assert result.returncode==0,result.stdout+result.stderr[-3000:]
