"""Final SDK accounting reuses only the exact already measured response."""
import asyncio
import json
from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub import token_accounting as acct
import pytest


@pytest.fixture
def prepared(tmp_path,monkeypatch):
    root=tmp_path/'fixture-repo';root.mkdir();path=root/'source.json'
    source='{"response_budget":{"returned_tokens":123},"ordinary":"synthetic data"}\n'
    path.write_text(source,encoding='utf-8')
    config_path=tmp_path/'config.toml'
    def config(mode):
        config_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[hardware]\nprofile="cpu"\nauto_tune=false\n[security]\nallowed_roots='+json.dumps([str(root)])+'\n[telemetry]\nmode='+json.dumps(mode)+'\n',encoding='utf-8')
        return load_config(config_path,probe_hardware=False,include_capability_evidence=False)
    from local_ai_hub import mcp_server as server,agent_telemetry
    cfg=config('full');set_operational_mode(cfg['server']['state_dir'],'active')
    monkeypatch.setattr(server,'CFG',cfg);old_features=server.FEATURES
    monkeypatch.setattr(server,'FEATURES',old_features);server._reconcile_feature_catalog(FeatureSet(cfg))
    monkeypatch.setattr(server,'ADOPTION_METRICS',None);monkeypatch.setattr(server,'ENDPOINT_STATS',None)
    monkeypatch.setattr(agent_telemetry,'record_agent_event',lambda **_kw:None)
    events=[];receipts=[];measures=[];calls=[]
    json_tokens=acct.json_tokens;finalize=server.finalize_tool_accounting
    def estimate(value):
        n=json_tokens(value)
        if isinstance(value,dict) and {'name','arguments'}<=value.keys():
            measures.append(('request',value,n))
        elif isinstance(value,dict) and {'content','structuredContent','isError'}<=value.keys():
            measures.append(('wire',value,n))
        return n
    def observe(**kwargs):
        observed=sum(entry[0]=='wire' and entry[1] is kwargs['response'] for entry in measures)
        receipts.append((kwargs,observed))
        return finalize(**kwargs)
    def backend(url,payload,**_kwargs):
        assert url=='/api/review/diff' and 'root' not in payload and payload['mode']=='ast'
        calls.append(payload['diff'])
        return {'success':True,'mode':'ast','review_scope_complete':True,
                'changed_files':[f'fixture_{i:03d}.py' for i in range(45)],
                'diff_facts':{'additions':900,'deletions':900,'hunks':90},
                'summary':'Synthetic AST summary. '*180,'regressions':[]}
    monkeypatch.setattr(acct,'json_tokens',estimate);monkeypatch.setattr(server,'json_tokens',estimate)
    monkeypatch.setattr(server,'finalize_tool_accounting',observe);monkeypatch.setattr(server._ACCOUNTING_REPORTER,'record',events.append)
    monkeypatch.setattr(server.CLIENT,'post',backend)
    try:
        yield server,config,root,source,json_tokens,events,receipts,measures,calls
    finally:
        server._reconcile_feature_catalog(old_features)


def call(server,tool,args):
    contents,out=asyncio.run(server.mcp.call_tool(tool,args))
    wire={'content':[item.model_dump(mode='json',exclude_none=True) for item in contents],
          'structuredContent':out,'isError':False}
    return contents,out,wire


def assert_exact_event(json_tokens, event, receipt, measures, wire):
    receipt,before=receipt
    emitted=receipt['response']
    assert emitted==wire and receipt['_wire_response_receipt'][0] is emitted
    count=receipt['_wire_response_receipt'][1]
    assert count==json_tokens(wire)==event['agent_tool_response_tokens_est']
    # The item arguments, not raw outer arguments or caller metadata, remain
    # the exact authoritative request-cost input.
    request=json_tokens({'name':receipt['tool_name'],'arguments':receipt['arguments']})
    assert event['agent_tool_request_tokens_est']==request
    assert event['agent_protocol_tokens_est']==request+count
    assert event['net_cloud_token_delta_est']==event['gross_cloud_tokens_avoided_est']-request-count
    assert event['projected_response_tokens_est']==count or receipt['measured']=={}
    assert 'protocol_tokens_est' not in receipt['metadata']
    exact=[entry for entry in measures if entry[0]=='wire' and entry[1] is emitted]
    assert len(exact)==before  # Accounting itself must not serialize the final wire again.
    return exact


@pytest.mark.parametrize('mode,profile,request_count,wire_count',[('off','compact',0,0),('full','compact',1,1),('full','debug',2,2)])
def test_actual_sdk_reuses_final_wire_without_outer_metadata_estimate(prepared,mode,profile,request_count,wire_count):
    server,config,_,_,json_tokens,events,receipts,measures,calls=prepared
    server.CFG=config(mode)
    values=[]
    for multiplier in (30,60):
        measures.clear();events.clear();receipts.clear()
        diff=('--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-'+'x'*180+'\n+'+'y'*180+'\n')*multiplier
        args={'action':'review_diff','mode':'ast','diff':diff,'max_response_tokens':8192,'response_profile':profile}
        content,out,wire=call(server,'local_ai_repo',args)
        assert out['success'] is True and json.loads(content[0].text)==out
        assert len([r for r in measures if r[0]=='request'])==request_count
        assert len(events)==len(receipts)==(0 if mode=='off' else 1)
        if mode=='full':
            actual=assert_exact_event(json_tokens,events[0],receipts[0],measures,wire)
            if profile=='debug':
                assert 2<=len(actual)<=3  # Digit stabilization can require one extra exact wire measure.
            else:
                assert len(actual)==wire_count
            if profile=='debug':
                assert out['response_budget']['returned_tokens']==json_tokens(wire)
            values.append(events[0]['agent_tool_request_tokens_est'])
    assert len(calls)==2 and len(calls[0])<len(calls[1])
    if values:assert values[1]>values[0]  # No cross-call request-count cache.


def test_before_dispatch_rejection_records_exact_wire_and_one_request(prepared):
    server,_,_,_,json_tokens,events,receipts,measures,calls=prepared
    _,out,wire=call(server,'local_ai_repo',{'action':'find_files','pattern':'*.py','max_response_tokens':4096})
    assert out['success'] is False and out['status_code']==400 and not calls
    assert len(events)==len(receipts)==1
    assert len([r for r in measures if r[0]=='request'])==1
    assert len(assert_exact_event(json_tokens,events[0],receipts[0],measures,wire))==1


def test_exact_source_json_content_is_not_modified_by_wire_estimate_reuse(prepared):
    server,_,root,source,json_tokens,events,receipts,measures,calls=prepared
    contents,out,wire=call(server,'local_ai_artifact',{'action':'source','root':str(root),'path':'source.json','max_chars':512,'max_response_tokens':4096,'response_profile':'debug'})
    assert out['success'] is True and out['text']==source and not calls
    assert contents[0].text==source or json.loads(contents[0].text)['text']==source
    assert len(events)==len(receipts)==1
    assert_exact_event(json_tokens,events[0],receipts[0],measures,wire)
    assert out['response_budget']['returned_tokens']==json_tokens(wire)


def test_direct_and_different_response_do_not_accept_wrong_measurement(monkeypatch):
    original=acct.tool_response_tokens;calls=[]
    def measured(value):calls.append(value);return original(value)
    monkeypatch.setattr(acct,'tool_response_tokens',measured)
    response={'success':True,'text':'synthetic α\n'}
    other={'success':True,'text':'different synthetic'}
    args={'tool_name':'local_ai_status','arguments':{'detail':'brief'},'response':response}
    direct=acct.finalize_tool_accounting(**args)
    assert calls==[response]
    same=acct.finalize_tool_accounting(**args,_wire_response_receipt=(response,original(response)))
    assert direct==same and calls==[response]
    different=acct.finalize_tool_accounting(**args,_wire_response_receipt=(other,123))
    invalid=acct.finalize_tool_accounting(**args,_wire_response_receipt=(response,-1))
    assert different==direct==invalid and calls==[response,response,response]
