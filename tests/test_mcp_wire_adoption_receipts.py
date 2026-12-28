"""MCP adoption and endpoint outcomes follow the emitted wire receipt."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from local_ai_hub.adoption_metrics import AdoptionMetricsStore


def test_reserved_source_label_only_for_exact_registered_action(tmp_path):
    store=AdoptionMetricsStore(tmp_path)
    store.record('local_ai_repo','source','repository','used',client='codex',profile='high')
    store.record('local_ai_artifact','source','hub','failed',fallback_reason='validation',client='codex',profile='high')
    for tool,action,intent in [('local_ai_task','source','hub'),('arbitrary','source','hub'),('local_ai_repo','content','repository'),('local_ai_repo','search','source'),('source','search','repository')]:
        with pytest.raises(ValueError,match='safe normalized'):store.record(tool,action,intent,'used')
    with pytest.raises(ValueError,match='safe normalized'):store.record('local_ai_repo','source','repository','used',source='synthetic raw fixture')
    report=store.report(days=1,include_activity=True)
    assert report['totals']['used']==report['totals']['failed']==1
    assert {(row['tool'],row['action']) for row in report['mcp_activity']}=={('local_ai_repo','source'),('local_ai_artifact','source')}
    assert 'synthetic raw fixture' not in str(report)

_DRIVER=r'''
import asyncio, json, os, threading, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from local_ai_hub import mcp_server as m,http_server
from local_ai_hub.http_admin import HTTPAdminMixin
root=str(Path.cwd().resolve());source=Path(root)/'source.txt';source.write_text('line payload\n'*400)
scenario=os.environ['WIRE_ADOPTION_SCENARIO'];events=[];adoptions=[];original=m._record_adoption

def adoption(tool,args,result,duration,**kw):
    adoptions.append({'tool':tool,'result':result if isinstance(result,dict) else None,'event':kw.get('event_id'),'failed':kw.get('failed',False)})
    return original(tool,args,result,duration,**kw)
def call(tool,args):return asyncio.run(m.mcp.call_tool(tool,args))[1]
def settle():assert m._ADOPTION_REPORTER.wait_idle(4)
def totals():settle();return m.ADOPTION_METRICS.report(days=1)['totals']
def endpoint(name):
    items=m.ENDPOINT_STATS.get_stats(root=root,include_unused=False)['items']
    return next(row for row in items if row['name']==name)
def ids_match():assert len(events)==len(adoptions) and all(e['event_id']==a['event'] for e,a in zip(events,adoptions))

with patch.object(m,'_record_adoption',adoption),patch.object(m._ACCOUNTING_REPORTER,'record',lambda e:events.append(e)),patch.object(m.CONTEXT_LEDGER,'record',lambda **_kw:None):
    if scenario=='source_wire':
        args={'action':'source','root':root,'path':'source.txt','line_start':1,'line_end':200,'max_chars':2000}
        for budget in (128,256,512,1024):
            value=call('local_ai_artifact',{**args,'max_response_tokens':budget})
            assert value['success'] is (budget!=128)
            if budget==128:assert value['status_code']==413 and value['terminal'] is True
            else:assert value['truncated'] is True and value['next_offset']>0
        ids_match();assert [e['success'] for e in events]==[False,True,True,True]
        assert [e['operation_outcome'] for e in events]==['failed','used','used','used']
        assert totals()['used']==3 and totals()['failed']==1
        row=endpoint('local_ai_artifact:source');assert (row['calls'],row['success_calls'],row['fail_calls'])==(4,3,1)
    elif scenario=='direct':
        args={'action':'source','root':root,'path':'source.txt','line_start':1,'line_end':200,'max_chars':2000,'max_response_tokens':128}
        value=m.local_ai_artifact(**args);assert value['success'] is True
        ids_match();assert totals()['used']==1 and endpoint('local_ai_artifact:source')['success_calls']==1
    elif scenario=='pre_dispatch':
        # A true pre-dispatch operational refusal uses one event ID even
        # though the wrapper never appends ordinary pending accounting.
        args={'action':'reason','problem':'synthetic bounded question','complexity':'fast','root':root}
        assert m.validate_operation_call('local_ai_task',args,features=m.FEATURES) is None
        with patch.object(m,'load_operational_mode',lambda _p:m.OperationalModeSnapshot('gaming',0,None)),patch.object(m.CLIENT,'post',side_effect=AssertionError('unexpected dispatch')):
            value=call('local_ai_task',args)
        assert value['success'] is False and value.get('operation_not_started') is True,value
        assert totals()['blocked']==1
        assert len(events)==len(adoptions)==1,(len(events),len(adoptions))
        ids_match();assert events[0]['success'] is False
        # Apply the same actual endpoint receipt through the real HTTP handler;
        # it must deduplicate rather than count a second failed call.
        class Handler(HTTPAdminMixin):
            def _send(self,code,body):self.receipt=(code,body)
        app=SimpleNamespace(telemetry=SimpleNamespace(enabled=True,record_tool_accounting=lambda _e:True),endpoint_stats=m.ENDPOINT_STATS)
        with patch.object(http_server,'APP',app):
            h=Handler();assert h._handle_telemetry_post('/api/telemetry/tool-accounting',{'events':events});assert h.receipt[1]['accepted']==1
        row=endpoint('local_ai_task:reason');assert (row['calls'],row['fail_calls'])==(1,1),row
    elif scenario=='invalid':
        value=call('local_ai_task',{'action':'not_an_action_fixture','root':root});assert value['success'] is False
        ids_match();assert len(events)==1 and events[0]['success'] is False
        report=m.ADOPTION_METRICS.report(days=1);settle();report=m.ADOPTION_METRICS.report(days=1,include_activity=True)
        assert 'not_an_action_fixture' not in str(report)
        assert any(row['action']=='invalid' for row in report['mcp_activity'])
        assert totals()['failed']==1
    elif scenario=='unknown_inflight':
        # Actual SDK route with an authoritative unknown response and another
        # known in-progress response; never convert either into a success.
        results=[{'success':False,'outcome_unknown':True,'error':'synthetic unknown','terminal':False,'retryable':False},
                 {'success':True,'root':root,'context':'synthetic context','context_id':'ctx_fixture','query':'fixture','complete':False,'in_progress':True}]
        with patch.object(m.CLIENT,'post',side_effect=results):
            for i in range(2):
                value=call('local_ai_repo',{'action':'context','root':root,'query':'fixture','max_response_tokens':4096})
                assert value.get('outcome_unknown' if i==0 else 'in_progress') is True,value
        ids_match();assert [e['success'] for e in events]==[None,None] and [e['operation_outcome'] for e in events]==['outcome_unknown','in_progress']
        assert totals()['outcome_unknown']==totals()['in_progress']==1
        row=endpoint('local_ai_repo:context');assert (row['calls'],row['unknown_calls'])==(2,2),row
    elif scenario=='exception':
        # Read-only SDK transport exception retains the safe unavailable reason;
        # a mutation exception returns unknown, not a definite failure.
        with patch.object(m.CLIENT,'post',side_effect=ConnectionError('synthetic unavailable private text')):
            first=call('local_ai_repo',{'action':'context','root':root,'query':'fixture','max_response_tokens':4096})
            second=call('local_ai_coord',{'action':'claim','root':root,'paths':['source.txt'],'owner':'fixture','purpose':'synthetic','max_response_tokens':4096})
        assert first['success'] is False and second.get('outcome_unknown') is True,(first,second)
        ids_match();assert [e['success'] for e in events]==[False,None]
        report=m.ADOPTION_METRICS.report(days=1);settle();report=m.ADOPTION_METRICS.report(days=1)
        assert report['totals']['failed']==1 and report['totals']['outcome_unknown']==1
        assert any(row['reason']=='unavailable' for row in report['terminal_failures']) and 'private text' not in str(report)
    else:
        assert scenario=='cancel'
        entered=threading.Event();release=threading.Event();finished=threading.Event()
        def post(path,payload,**_kw):
            entered.set();assert release.wait(5)
            try:return {'success':True,'root':root,'context':'synthetic late context','context_id':'ctx_fixture','query':'fixture','complete':True}
            finally:finished.set()
        async def run():
            task=asyncio.create_task(m.mcp.call_tool('local_ai_repo',{'action':'context','root':root,'query':'fixture','max_response_tokens':4096}))
            try:
                assert await asyncio.to_thread(entered.wait,3);task.cancel()
                try:await task
                except asyncio.CancelledError:pass
                else:raise AssertionError('expected cancellation')
            finally:release.set()
        with patch.object(m.CLIENT,'post',post):asyncio.run(run())
        assert finished.wait(2);settle()
        assert len(adoptions)==1 and not events,(len(adoptions),len(events))
        assert totals()['outcome_unknown']==1 and totals()['used']==0
        row=endpoint('local_ai_repo:context');assert (row['calls'],row['unknown_calls'])==(1,1)
'''

@pytest.mark.parametrize('scenario',['source_wire','direct','pre_dispatch','invalid','unknown_inflight','exception','cancel'])
def test_actual_mcp_wire_receipt_adoption(tmp_path,scenario):
    home=tmp_path/'home';home.mkdir();config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="full"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None);root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='codex',HOME=str(home),USERPROFILE=str(home),LOCAL_AI_HOME=str(home),WIRE_ADOPTION_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=35)
    assert result.returncode==0,result.stdout+result.stderr[-3000:]
