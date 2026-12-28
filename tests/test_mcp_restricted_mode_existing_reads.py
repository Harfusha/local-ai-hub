"""MCP must not reject two existing read-only routes the actual gateway allows."""
import asyncio
from contextlib import closing
import json
from types import SimpleNamespace
import sqlite3

import pytest
from jsonschema import Draft202012Validator
from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import load_operational_mode, set_operational_mode
from local_ai_hub.operation_contracts import operation_actions
from local_ai_hub.service_eval import prompt_eval
from local_ai_hub.work_orchestrator import WorkOrchestrator
from local_ai_hub.client import HubClient
from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server, http_server, inprocess_transport

    root=tmp_path/'fixture-root'; root.mkdir()
    state=tmp_path/'state'
    config_path=tmp_path/'config.toml'
    config_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(state))
        +'\n[hardware]\nprofile="high"\nauto_tune=false\n[models]\nprimary="fixture-general"\nfast_code="fixture-general"\ngeneral="fixture-general"'
        +'\n[ollama]\nenabled=true\n[work_orchestrator]\nenabled=true\n[security]\nallowed_roots='+json.dumps([str(root)])
        +'\n[telemetry]\nmode="off"\n', encoding='utf-8')
    cfg=load_config(config_path,probe_hardware=False,include_capability_evidence=False)
    features=FeatureSet(cfg)
    assert {'get','status','wait','cancel','submit','continue'} <= set(operation_actions('local_ai_work',features))
    assert {'prompt_eval','reason'} <= set(operation_actions('local_ai_task',features))
    work=WorkOrchestrator(cfg,state,SimpleNamespace(),SimpleNamespace(),SimpleNamespace(),SimpleNamespace())
    try:
        with closing(sqlite3.connect(work.path)) as db,db:
            db.execute('INSERT INTO work_orders(work_id,root,task,state,payload_json,result_json,cancel_requested,created_at,updated_at) '
                       'VALUES(?,?,?,?,?,?,0,?,?)',('wo_fixture',str(root),'synthetic','complete',json.dumps({'mode':'bounded','response_profile':'compact'}),
                            json.dumps({'summary':'synthetic verified terminal result'}),1.,1.))
        dispatch=[]; original_get=work.get; original_status=work.status; original_wait=work.wait; original_cancel=work.cancel
        def counted(action, fn):
            def run(*args,**kwargs):
                dispatch.append(action);return fn(*args,**kwargs)
            return run
        def never(*args,**kwargs):
            pytest.fail('A new order or actual model must not be dispatched')
        for action,fn in [('get',original_get),('status',original_status),('wait',original_wait),('cancel',original_cancel)]:
            monkeypatch.setattr(work,action,counted('work_'+action,fn))
        monkeypatch.setattr(work,'submit',never);monkeypatch.setattr(work,'continue_work',never)
        pure=counted('prompt_eval',lambda payload:prompt_eval(None,payload))
        monkeypatch.setattr(http_server,'APP',SimpleNamespace(config=cfg,work_orchestrator=work,
                            services=SimpleNamespace(prompt_eval=pure),telemetry=None))
        monkeypatch.setattr(inprocess_transport,'load_config',lambda *args,**kwargs:cfg)
        transport=inprocess_transport.InProcessTransport(str(config_path))
        client=HubClient(auto_start=False,inprocess_transport=transport,_loaded_config=cfg)
        adapter=_MCPHubClientAdapter(client)
        old_features=mcp_server.FEATURES
        monkeypatch.setattr(mcp_server,'FEATURES',old_features)
        monkeypatch.setattr(mcp_server,'CFG',cfg);monkeypatch.setattr(mcp_server,'CLIENT',adapter)
        monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,'record',lambda _event:None)
        set_operational_mode(state,'active');mcp_server._reconcile_feature_catalog(features)
        try:
            catalog={tool.name:tool.inputSchema for tool in asyncio.run(mcp_server.mcp.list_tools())}
            assert {'local_ai_work','local_ai_task'}<=set(catalog)
            yield mcp_server,http_server,client,state,root,work,dispatch,catalog
        finally:
            mcp_server._reconcile_feature_catalog(old_features);client.close()
    finally:
        work.close()


def call(server, name, args):
    content,out=asyncio.run(server.mcp.call_tool(name,args))
    assert len(content)==1 and json.loads(content[0].text)==out
    return out


def row(work):
    with closing(sqlite3.connect(work.path)) as db:
        return db.execute('SELECT * FROM work_orders').fetchall()


@pytest.mark.parametrize('mode',['active','gaming','preprocessing'])
@pytest.mark.parametrize('kind',['work_get','prompt_eval'])
def test_restricted_reads_match_real_gateway_and_sdk(prepared,mode,kind):
    server,http,client,state,root,work,dispatch,catalog=prepared
    set_operational_mode(state,mode); before=row(work)
    if kind=='work_get':
        tool='local_ai_work';args={'action':'get','work_id':'wo_fixture'}
        body={'action':'get','work_id':'wo_fixture'};path='/api/work-orders';expected={'summary':'synthetic verified terminal result','status':'complete','work_id':'wo_fixture'}
    else:
        tool='local_ai_task';args={'action':'prompt_eval','prompt':'Hello {item}','candidate_data':{'item':'fixture'}}
        body={'template':'Hello {item}','variables':{'item':'fixture'}};path='/api/task/prompt_eval';expected={'rendered_prompt':'Hello fixture','token_estimate':4,'variables_applied':['item']}
    assert Draft202012Validator(catalog[tool]).is_valid(args)
    assert http._http_mode_gate_error('POST',path,body) is None
    direct=client.request(path,body,operational_action=args['action'],requires_heavy_work=False,timeout=2)
    assert direct['success'] is True and all(direct[key]==value for key,value in expected.items())
    assert dispatch==[kind]
    out=call(server,tool,args)
    assert out['success'] is True and all(out[key]==value for key,value in expected.items()),out
    assert dispatch==[kind,kind]   # One authorized existing backend call each.
    assert row(work)==before     # Read-only; no job creation or write.
    assert {tool.name:tool.inputSchema for tool in asyncio.run(server.mcp.list_tools())}==catalog


@pytest.mark.parametrize('mode',['gaming','preprocessing'])
def test_existing_other_controls_and_new_work_denial_unchanged(prepared,mode):
    server,http,client,state,root,work,dispatch,_catalog=prepared
    set_operational_mode(state,mode); before=row(work)
    for action,extras in [('status',{}),('wait',{'timeout_seconds':1}),('cancel',{})]:
        out=call(server,'local_ai_work',{'action':action,'work_id':'wo_fixture',**extras})
        assert out['success'] is True and out['status']=='complete',out
    assert dispatch==['work_status','work_wait','work_cancel'] and row(work)==before
    for tool,args in [('local_ai_work',{'action':'submit','root':str(root),'task':'synthetic','mode':'bounded'}),
                      ('local_ai_work',{'action':'continue','work_id':'wo_fixture','answer':'synthetic'}),
                      ('local_ai_task',{'action':'reason','problem':'synthetic only'})]:
        out=call(server,tool,args)
        assert out['success'] is False and out['error_code']=='operational_mode_blocked' and out['operation_not_started'] is True,out
        assert out['outcome_unknown'] is False
    assert dispatch==['work_status','work_wait','work_cancel'] and row(work)==before


@pytest.mark.parametrize('mode',['maintenance','degraded'])
def test_maintenance_and_unknown_mode_still_fail_closed(prepared,mode):
    server,http,client,state,root,work,dispatch,_catalog=prepared
    set_operational_mode(state,'maintenance')
    if mode=='degraded':
        (state/'operational_mode.json').write_text('{invalid',encoding='utf-8')
        assert load_operational_mode(state).degraded
    before=row(work)
    for name,args,path,body in [('local_ai_work',{'action':'get','work_id':'wo_fixture'},'/api/work-orders',{'action':'get','work_id':'wo_fixture'}),
                                ('local_ai_task',{'action':'prompt_eval','prompt':'Hello {item}'},'/api/task/prompt_eval',{'template':'Hello {item}'})]:
        assert http._http_mode_gate_error('POST',path,body) is not None
        out=call(server,name,args)
        assert out['success'] is False and out['operation_not_started'] is True and out['outcome_unknown'] is False,out
    assert dispatch==[] and row(work)==before
