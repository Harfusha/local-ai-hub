"""MCP protocol-accounting receipts distinguish known losses from unknown outcomes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

_DRIVER=r'''
import asyncio,json,os,queue,threading,time
from types import SimpleNamespace
from unittest.mock import patch
from local_ai_hub import mcp_server as m,http_server,mcp_accounting as accounting
from local_ai_hub.http_admin import HTTPAdminMixin

class Handler(HTTPAdminMixin):
    def _send(self,code,body):self.receipt=(code,body)
class ReceiptClient:
    def __init__(self):self.receipts=[];self.calls=[]
    def post(self,path,payload,**kw):
        assert path=='/api/telemetry/tool-accounting' and kw['timeout']==.25
        self.calls.append(payload);h=Handler();assert h._handle_telemetry_post(path,payload);assert h.receipt[0]==200
        self.receipts.append(h.receipt[1]);return h.receipt[1]
class AllAccepted:
    def __init__(self):self.calls=[]
    def post(self,path,payload,**kw):
        self.calls.append(payload);return {'success':True,'accepted':len(payload['events']),'rejected':0}
def wait(predicate,timeout=4):
    until=time.monotonic()+timeout
    while not predicate() and time.monotonic()<until:time.sleep(.01)
    assert predicate()
def stats(r):return r.diagnostic_snapshot(enabled=True)
def event(i=0):return {'tool':'local_ai_repo','fixture_id':i,'request_id':'req_0123456789ab'}
scenario=os.environ['ACCOUNTING_RECEIPT_SCENARIO'];mode={'value':'active'}
with patch.object(m,'CFG',{'telemetry':{'mode':'full'}}),patch.object(m,'load_operational_mode',lambda _p:m.OperationalModeSnapshot(mode['value'],0,None)),patch.object(m,'detailed_diagnostics_enabled',lambda cfg:True):
    if scenario=='receipt':
        reporter=m._ProtocolAccountingReporter();client=ReceiptClient()
        app=SimpleNamespace(telemetry=SimpleNamespace(enabled=True,record_tool_accounting=lambda e:e['tool']=='local_ai_repo'),endpoint_stats=None)
        with patch.object(http_server,'APP',app):reporter._send([event(),{'tool':'local_ai_task'}],client=client)
        assert client.receipts==[{'success':True,'accepted':1,'rejected':1,'rejection_reasons':{'queue_full':1}}]
        v=stats(reporter);assert (v['server_accepted_events'],v['server_rejected_events'],v['dropped_events'],v['outcome_unknown_events'])==(1,1,1,0),v
        assert v['inflight_events']==0 and len(client.calls)==1
        hidden=reporter.diagnostic_snapshot(enabled=False);assert all(hidden[k] is None for k in ('server_accepted_events','server_rejected_events','dropped_events','policy_discarded_events','outcome_unknown_events','inflight_events'))
    elif scenario=='unknown_policy':
        reporter=m._ProtocolAccountingReporter();calls=[]
        def timeout(*_args,**_kwargs):calls.append('timeout');raise TimeoutError('synthetic unknown')
        def receipt(body):return SimpleNamespace(post=lambda *_a,**_kw: (calls.append('receipt'),body)[1])
        reporter._send([event()],client=SimpleNamespace(post=timeout))
        for malformed in ({'success':True,'accepted':1,'rejected':1},{'success':True,'accepted':True,'rejected':0},{'success':False,'outcome_unknown':True},None):
            reporter._send([event()],client=receipt(malformed))
        reporter._send([event()],client=receipt({'success':False,'request_not_sent':True,'outcome_unknown':False}))
        reporter._send([event()],client=receipt({'success':False,'operation_not_started':True,'outcome_unknown':False}))
        mode['value']='gaming';reporter._send([event(),event(2)],client=receipt({}));mode['value']='active'
        with patch.object(m,'CFG',{'telemetry':{'mode':'off'}}):reporter._send([event()],client=receipt({}))
        with patch.object(m,'detailed_diagnostics_enabled',side_effect=OSError('synthetic pre-dispatch failure')):reporter._send([event()],client=receipt({}))
        v=stats(reporter);assert (v['server_accepted_events'],v['server_rejected_events'],v['dropped_events'],v['outcome_unknown_events'],v['policy_discarded_events'])==(0,0,3,5,3),v
        assert len(calls)==7 and v['inflight_events']==0
    elif scenario=='worker':
        reporter=m._ProtocolAccountingReporter();entered=threading.Event();release=threading.Event()
        class Blocking(AllAccepted):
            def post(self,path,payload,**kw):
                entered.set();assert release.wait(5);return super().post(path,payload,**kw)
        a=Blocking();b=AllAccepted()
        with patch.object(m,'CLIENT',a):
            t=time.monotonic();reporter.record(event(1));assert time.monotonic()-t<.5;assert entered.wait(3)
            reporter.record(event(2));assert stats(reporter)['inflight_events']==1 and stats(reporter)['queue_depth']==1
            with patch.object(m,'CLIENT',b):reporter.record(event(3))
        try:release.set();wait(lambda:stats(reporter)['server_accepted_events']==3)
        finally:release.set();reporter.close()
        assert [e['fixture_id'] for p in a.calls for e in p['events']]==[1,2]
        assert [e['fixture_id'] for p in b.calls for e in p['events']]==[3]
        assert stats(reporter)['inflight_events']==stats(reporter)['queue_depth']==stats(reporter)['dropped_events']==0
    elif scenario=='shutdown':
        a=AllAccepted();reporter=m._ProtocolAccountingReporter()
        with patch.object(m,'CLIENT',a),patch.object(reporter,'_ensure_worker',lambda:None):
            for i in range(100):reporter.record(event(i))
            assert stats(reporter)['queue_depth']==100;reporter.close()
            v=stats(reporter);assert v['server_accepted_events']==64 and v['dropped_events']==36 and v['queue_depth']==0,v
            reporter.close();assert stats(reporter)==v
            reporter.record(event(101));assert stats(reporter)['dropped_events']==37
        assert sum(len(x['events']) for x in a.calls)==64
        b=AllAccepted();r=m._ProtocolAccountingReporter();r._queue=queue.Queue(maxsize=2)
        with patch.object(m,'CLIENT',b),patch.object(r,'_ensure_worker',lambda:None):
            for i in range(4):r.record(event(i))
            assert stats(r)['dropped_events']==2;r.close()
            assert stats(r)['server_accepted_events']==2 and stats(r)['dropped_events']==2
    elif scenario=='close_inflight':
        reporter=m._ProtocolAccountingReporter();entered=threading.Event();release=threading.Event()
        class Blocking(AllAccepted):
            def post(self,path,payload,**kw):
                entered.set();assert release.wait(6);return super().post(path,payload,**kw)
        client=Blocking()
        with patch.object(m,'CLIENT',client):
            reporter.record(event(1));assert entered.wait(3)
            reporter.record(event(2));reporter.record(event(3))
            try:
                started=time.monotonic();reporter.close();assert time.monotonic()-started<3
                v=stats(reporter);assert (v['inflight_events'],v['queue_depth'],v['dropped_events'])==(1,0,2),v
            finally:release.set()
            wait(lambda:stats(reporter)['server_accepted_events']==1)
        assert len(client.calls)==1 and stats(reporter)['outcome_unknown_events']==0
    elif scenario=='start_failure':
        reporter=m._ProtocolAccountingReporter()
        class FailedThread:
            def __init__(self,**_kw):pass
            def start(self):raise RuntimeError('synthetic no thread')
        with patch.object(accounting.threading,'Thread',FailedThread):reporter.record(event())
        assert stats(reporter)['dropped_events']==1 and stats(reporter)['queue_depth']==0
        reporter.close()
    else:
        assert scenario=='privacy_debug'
        reporter=m._ProtocolAccountingReporter();client=AllAccepted()
        with patch.object(m,'detailed_diagnostics_enabled',lambda cfg:False):reporter._send([event()],client=client)
        assert 'request_id' not in client.calls[0]['events'][0] and client.calls[0]['events'][0]['fixture_id']==0
        assert stats(reporter)['server_accepted_events']==1
        policy={'enabled':True}
        def mode_then_opt_out(_p):policy['enabled']=False;return m.OperationalModeSnapshot('active',0,None)
        with patch.object(m,'detailed_diagnostics_enabled',lambda cfg:policy['enabled']),patch.object(m,'load_operational_mode',mode_then_opt_out):
            reporter._send([event(2)],client=client)
        assert 'request_id' not in client.calls[1]['events'][0] and stats(reporter)['server_accepted_events']==2
        # Observe the actual existing MCP debug status projection, not a second API.
        with patch.object(m,'_ACCOUNTING_REPORTER',reporter),patch.object(m,'_record_tool_accounting',lambda **_kw:None),patch.object(m.CLIENT,'get',lambda *_a,**_kw:{'hub_online':True,'scheduler':{},'observability':{}}),patch.object(m,'ENDPOINT_STATS',None):
            value=asyncio.run(m.mcp.call_tool('local_ai_status',{'detail':'brief','response_profile':'debug','max_response_tokens':4096}))[1]
            assert value['success'] is True and value['mcp_accounting']['server_accepted_events']==2,value
            assert value['mcp_accounting']['outcome_unknown_events']==0
        reporter.close()
'''

@pytest.mark.parametrize('scenario',['receipt','unknown_policy','worker','shutdown','close_inflight','start_failure','privacy_debug'])
def test_protocol_accounting_receipt_truth(tmp_path,scenario):
    home=tmp_path/'home';home.mkdir();config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="full"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None);root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='codex',HOME=str(home),USERPROFILE=str(home),LOCAL_AI_HOME=str(home),ACCOUNTING_RECEIPT_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stdout+result.stderr[-3000:]
