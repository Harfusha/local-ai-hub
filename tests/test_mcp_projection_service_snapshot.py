"""One current service authority per synchronous bounded MCP projection."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

_DRIVER=r'''
import asyncio, copy, hashlib, json, math, os, sys, time, types
from pathlib import Path
from unittest.mock import patch
from local_ai_hub import mcp_server as m,mcp_instrumentation as ins
orig=ins._get_services_module;count=[0]
def counted():count[0]+=1;return orig()
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=True).encode()).hexdigest()
raw={'success':True,'items':[{'success':True,'error':'fixture','references':[{'path':'synthetic','line':i,'other':{'value':i}}], 'cancel':{'reason':'synthetic'},'retry_after_seconds':float('inf')} for i in range(1000)]}
projected={'success':True,'items':[{'success':False if i==0 else True,'error':'old','references':[{'path':'synthetic','line':i,'other':{'value':i}}]} for i in range(1000)]}
telemetry={'queue':[{'count':i,'label':'synthetic label','detail':{'error':'fixture'}} for i in range(1000)],'window':{'scope':'process'},'error_fingerprints':[{'component':'backend','operation':'synthetic','error_type':'TimeoutError'}],'detail':{'mode':'actual','omitted_sections':['error_text','unknown']}}
scenario=os.environ['PROJECTION_SCENARIO']
with patch.object(ins,'_get_services_module',counted):
    if scenario=='large':
        start=time.perf_counter();preserved=m._preserve_contract_state(raw,copy.deepcopy(projected));pcount=count[0];pms=(time.perf_counter()-start)*1000
        assert preserved['items'][0]['success'] is False and preserved['items'][1]['success'] is True
        assert preserved['items'][0]['error']=='fixture' and 'retry_after_seconds' not in preserved['items'][0]
        count[0]=0;start=time.perf_counter();sanitized=m._sanitize_telemetry_payload(telemetry);scount=count[0];sms=(time.perf_counter()-start)*1000
        assert sanitized['queue'][0]['label']=='Error details omitted' and sanitized['queue'][999]['count']==999
        print(json.dumps({'preserve_digest':digest(preserved),'sanitize_digest':digest(sanitized),'preserve_scans':pcount,'sanitize_scans':scount,'preserve_ms':pms,'sanitize_ms':sms},sort_keys=True),flush=True)
        assert pcount==scount==1
        assert digest(preserved)=='313abda8cc8c9b168d6c7b85158089afab0e2095c7b4cf0e9b36267b60d8d03b'
        assert digest(sanitized)=='85fad4b227e882ff6c80a5970d67ece52d472788661200caa10a0555f6873062'
    elif scenario=='authority':
        name='local_ai_hub._mcp_server_projection_fixture';alt=types.ModuleType(name)
        for key in ('_sanitize_telemetry_payload','_preserve_contract_state','_TELEMETRY_SENSITIVE_TEXT_FIELD_RE','_TELEMETRY_DETAIL_LABELS','_TELEMETRY_HOTSPOT_LABELS','_bound_context_json','MAX_EVIDENCE','math'):
            setattr(alt,key,getattr(m,key))
        alt._RELIABILITY_PROTECTED_KEYS={'fixture_protected','evidence_ids'};alt.MAX_EVIDENCE=1;alt._safe_error_metadata=lambda _value:'alternate-authority'
        source={'fixture_protected':1,'nested':{'fixture_protected':2},'evidence_ids':['id1','id2']}
        sys.modules[name]=alt
        try:
            p=ins._preserve_contract_state(source,{'nested':{}})
            assert p=={'fixture_protected':1,'nested':{'fixture_protected':2},'evidence_ids':['id1']}
            assert ins._sanitize_telemetry_payload({'label':'fixture'})=={'label':'alternate-authority'}
            alt._preserve_contract_state=lambda _r,_p:{'hook':'preserved'}
            assert ins._preserve_contract_state({'nested':{'x':1}},{'nested':{}})=={'nested':{'hook':'preserved'}}
            alt._sanitize_telemetry_payload=lambda _v,**_k:'custom hook'
            assert ins._sanitize_telemetry_payload({'label':'fixture'})=={'label':'custom hook'}
        finally:del sys.modules[name]
        p=ins._preserve_contract_state(source,{'nested':{}});assert 'fixture_protected' not in p and not p['nested']
        assert ins._sanitize_telemetry_payload({'label':'fixture'})!={'label':'alternate-authority'}
    else:
        assert scenario=='sdk'
        fixture_root=str(Path.cwd().resolve())
        context='Synthetic exact evidence fact. '*120
        calls=[]
        def post(path,payload,**_kw):
            calls.append(path);assert path=='/api/context/pack'
            return {'success':True,'root':fixture_root,'context':context,'context_id':'ctx_fixture','query':payload['query'],'complete':True}
        status={'hub_online':True,'scheduler':{},'observability':{},'version':'8.2.1','ollama_online':True,'hardware_profile':'high'}
        with patch.object(m.CLIENT,'get',lambda *_a,**_kw:status),patch.object(m.CLIENT,'post',post),patch.object(m._ACCOUNTING_REPORTER,'record',lambda _e:None),patch.object(m.CONTEXT_LEDGER,'record',lambda **_kw:None):
            rs=asyncio.run(m.mcp.call_tool('local_ai_status',{'detail':'brief'}));assert rs[1]['success'] is True
            rc=asyncio.run(m.mcp.call_tool('local_ai_repo',{'action':'context','root':fixture_root,'query':'fixture','max_response_tokens':4096}));assert rc[1]['success'] is True and rc[1]['context']==context
            assert calls==['/api/context/pack']
            assert json.loads(rs[0][0].text)==rs[1]
            # Actual context text mirror may deliberately omit response_budget.
            assert json.loads(rc[0][0].text)['context']==rc[1]['context']
            values=[rs[1],rc[1]];normalized=json.loads(json.dumps(values).replace(fixture_root,'<fixture-root>'))
            print('SDK digest',digest(normalized),'resolver scans',count[0],flush=True)
'''

@pytest.mark.parametrize('scenario',['large','authority','sdk'])
def test_projection_current_service_snapshot(tmp_path,scenario):
    home=tmp_path/'home';home.mkdir();config=tmp_path/'catalog.toml'
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="high"\nauto_tune=false\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[models]\nprimary="fixture-text"\n[ollama]\nenabled=true\n[telemetry]\nmode="off"\n',encoding='utf-8')
    env=dict(os.environ);env.pop('LOCAL_AI_TENANT',None);root=Path(__file__).resolve().parents[1]
    if (root/'src').is_dir():env['PYTHONPATH']=os.pathsep.join(value for value in (str(root/'src'),env.get('PYTHONPATH','')) if value)
    env.update(LOCAL_AI_CONFIG=str(config),LOCAL_AI_AGENT='codex',HOME=str(home),USERPROFILE=str(home),LOCAL_AI_HOME=str(home),PROJECTION_SCENARIO=scenario,PYTHONDONTWRITEBYTECODE='1')
    result=subprocess.run([sys.executable,'-B','-c',_DRIVER],cwd=tmp_path,env=env,capture_output=True,text=True,timeout=30)
    print(result.stdout,end='')
    assert result.returncode==0,result.stdout+result.stderr[-3000:]
