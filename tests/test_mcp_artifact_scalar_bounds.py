"""Schema-valid scalar artifact maxima retain bounded, exact range receipts."""
import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.client import HubClient
from local_ai_hub.config import load_config
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.features import FeatureSet
from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.operation_contracts import operation_input_schema, validate_operation_output


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server,http_server,inprocess_transport

    root=tmp_path/'fixture-root';root.mkdir();state=tmp_path/'state';state.mkdir()
    document='\n'.join(f'alpha {i:04d} synthetic fixture Č {i%17} entry content.' for i in range(500))
    source=root/'source.txt';source.write_text(document,encoding='utf-8')
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    cfgpath=tmp_path/'config.toml';cfgpath.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(state))
        +'\n[hardware]\nprofile="cpu"\nauto_tune=false\n[mcp]\ncompact_max_text_chars=6000\n[security]\nallowed_roots='+json.dumps([str(root)])
        +'\n[telemetry]\nmode="off"\n',encoding='utf-8')
    cfg=load_config(cfgpath,probe_hardware=False,include_capability_evidence=False);set_operational_mode(state,'active')
    store=ArtifactStore(state);evidence=EvidenceStore(state)
    aid=store.put(document,kind='synthetic');sect_id=store.put_json({'payload':document,'other':'fixture'},kind='synthetic')
    short_id=store.put('short exact fixture',kind='synthetic')
    binary_id=store.put_file_bytes(b'isolated bytes fixture',kind='synthetic')
    eid=evidence.put(str(root),{'path':'source.txt','text':document,'file_sha256':digest,'start_line':1,'end_line':500})
    foreign=tmp_path/'excluded';foreign.mkdir();(foreign/'source.txt').write_text('excluded synthetic',encoding='utf-8')
    foreign_id=evidence.put(str(foreign),{'path':'source.txt','text':'excluded synthetic','file_sha256':hashlib.sha256((foreign/'source.txt').read_bytes()).hexdigest(),'start_line':1,'end_line':1})
    assert eid and foreign_id
    calls=[]; olda,olde=store.get,evidence.get
    def a(*args,**kwargs):
        calls.append(('artifact',kwargs));return olda(*args,**kwargs)
    def e(*args,**kwargs):
        calls.append(('evidence',kwargs));return olde(*args,**kwargs)
    monkeypatch.setattr(store,'get',a);monkeypatch.setattr(evidence,'get',e)
    monkeypatch.setattr(http_server,'APP',SimpleNamespace(config=cfg,artifacts=store,evidence=evidence,telemetry=None))
    monkeypatch.setattr(inprocess_transport,'load_config',lambda *args,**kwargs:cfg)
    transport=inprocess_transport.InProcessTransport(str(cfgpath));client=HubClient(auto_start=False,inprocess_transport=transport,_loaded_config=cfg)
    monkeypatch.setattr(mcp_server,'CFG',cfg);monkeypatch.setattr(mcp_server,'CLIENT',_MCPHubClientAdapter(client))
    monkeypatch.setattr(mcp_server,'MAX_TEXT',6000);monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,'record',lambda _event:None)
    old=mcp_server.FEATURES;monkeypatch.setattr(mcp_server,'FEATURES',old);mcp_server._reconcile_feature_catalog(FeatureSet(cfg))
    try:
        schema={t.name:t.inputSchema for t in asyncio.run(mcp_server.mcp.list_tools())}['local_ai_artifact']
        yield SimpleNamespace(server=mcp_server,store=store,evidence=evidence,client=client,root=root,source=source,text=document,digest=digest,
                              aid=aid,eid=eid,foreign_id=foreign_id,sect_id=sect_id,short_id=short_id,binary_id=binary_id,calls=calls,schema=schema)
    finally:
        mcp_server._reconcile_feature_catalog(old);client.close()


def call(fixture,args,*,mirror=True):
    content,out=asyncio.run(fixture.server.mcp.call_tool('local_ai_artifact',args))
    assert len(content)==1
    visible=json.loads(content[0].text)
    if mirror:
        assert visible==out
    return out,visible


@pytest.mark.parametrize('kind',['artifact','evidence'])
@pytest.mark.parametrize('action',['get','slice'])
def test_large_scalar_range_is_admitted_once_and_returns_exact_cursor(prepared,kind,action):
    f=prepared;identity=f.aid if kind=='artifact' else f.eid
    args={'action':action,'artifact_id':identity,'offset':13,'max_chars':8000,'max_response_tokens':8192}
    assert Draft202012Validator(f.schema).is_valid(args)
    focused=operation_input_schema('local_ai_artifact',action)
    assert Draft202012Validator(focused).is_valid(args)
    assert 'effective_max_chars' in focused['properties']['max_chars']['description']
    assert 'effective_max_chars' in f.schema['properties']['max_chars']['description']
    direct=f.client.request('/api/artifact/get' if kind=='artifact' else '/api/evidence/get',
        {'artifact_id':identity,'offset':13,'max_chars':8000} if kind=='artifact' else {'evidence_id':identity,'verify':True,'offset':13,'max_chars':8000},
        operational_action='get',requires_heavy_work=False,timeout=4)
    assert direct['success'] is True and direct['text']==f.text[13:8013] and direct['next_offset']==8013
    assert len(f.calls)==1
    out,_=call(f,args)
    assert len(f.calls)==2 and out['success'] is True,out
    assert out['requested_max_chars']==8000 and out['effective_max_chars']==6000
    assert out['offset']==13 and out['total_chars']==len(f.text) and 0<len(out['text'])<=6000
    assert out['text']==f.text[13:13+len(out['text'])] and out['next_offset']==13+len(out['text'])
    assert out['budget_limited'] is True and out['truncated'] is True
    assert out['artifact_id' if kind=='artifact' else 'evidence_id']==identity
    if kind=='artifact':
        assert f.calls[-1]==('artifact',{'offset':13,'max_chars':6000,'section':''})
    else:
        assert out['source_verified'] is True and out['stale'] is False and out['file_sha256']==f.digest
        assert f.calls[-1][0]=='evidence' and f.calls[-1][1]['verify'] is True
    assert validate_operation_output('local_ai_artifact',action,out) is None


@pytest.mark.parametrize('kind',['artifact','evidence'])
def test_default_argument_on_smaller_valid_config_and_true_tail(prepared,monkeypatch,kind):
    f=prepared;monkeypatch.setattr(f.server,'MAX_TEXT',2000)
    # This is the handler's effective configured limit; no file/daemon change.
    identity=f.aid if kind=='artifact' else f.eid
    first,_=call(f,{'artifact_id':identity,'offset':13,'max_response_tokens':8192})
    assert first['success'] is True and first['requested_max_chars']==4000 and first['effective_max_chars']==2000
    assert first['text']==f.text[13:2013] and first['next_offset']==2013
    # The cap is a maximum, not a forced continuation when the true tail fits.
    tail,_=call(f,{'action':'slice','artifact_id':identity,'offset':len(f.text)-17,'max_chars':8000,'max_response_tokens':8192})
    assert tail['success'] is True and tail['text']==f.text[-17:] and tail['next_offset'] is None
    assert tail['effective_max_chars']==2000 and tail.get('budget_limited') is not True
    assert len(f.calls)==2


@pytest.mark.parametrize('action',['get','slice'])
@pytest.mark.parametrize('budget',[128,256,384,512,8192])
def test_section_relative_low_budget_preserves_identity_or_returns_typed_limit(prepared,action,budget):
    f=prepared;args={'action':action,'artifact_id':f.sect_id,'section':'json:payload','offset':13,'max_chars':8000,'max_response_tokens':budget}
    out,visible=call(f,args)
    assert len(f.calls)==1 and f.calls[-1][1]['max_chars']==6000
    assert f.server.json_tokens(f.server._mcp_wire_view(out,structured=True))<=budget
    if out['success']:
        assert visible==out and out['section']=='json:payload' and out['artifact_id']==f.sect_id
        assert out['requested_max_chars']==8000 and out['effective_max_chars']==6000
        assert out['offset']==13 and out['text']==f.text[13:13+len(out['text'])]
        assert out['next_offset']==13+len(out['text']) and out['has_more'] is True and out['complete'] is False
    else:
        assert out['status_code']==413 and out['terminal'] is True and out['retryable'] is False
        assert 'text' not in out and 'next_offset' not in out
        assert budget<=384
    if budget>=512: assert out['success'] is True


@pytest.mark.parametrize('budget',[128,512])
def test_capped_evidence_low_wire_budget_has_exact_authority_or_typed_limit(prepared,budget):
    f=prepared;out,visible=call(f,{'action':'slice','artifact_id':f.eid,'offset':13,'max_chars':8000,'max_response_tokens':budget})
    assert len(f.calls)==1 and f.server.json_tokens(f.server._mcp_wire_view(out,structured=True))<=budget
    if budget==128:
        assert out['success'] is False and out['status_code']==413 and out['terminal'] is True
        assert 'text' not in out and 'next_offset' not in out
    else:
        assert out['success'] is True and visible==out and out['source_verified'] is True and out['file_sha256']==f.digest
        assert out['effective_max_chars']==6000 and out['requested_max_chars']==8000
        assert out['text']==f.text[13:13+len(out['text'])] and out['next_offset']==13+len(out['text'])


@pytest.mark.parametrize('mutate',[
    lambda r:{**r,'artifact_id':'foreign-fixture'},lambda r:{**r,'offset':1},
    lambda r:{**r,'text':r['text'][:-1]}, lambda r:{**r,'next_offset':99999},
    lambda r:{**r,'section':'json:wrong'},
])
def test_capped_scalar_rejects_mismatched_backend_receipt(prepared,monkeypatch,mutate):
    f=prepared;old=f.store.get;monkeypatch.setattr(f.store,'get',lambda *a,**kw: mutate(old(*a,**kw)))
    out,_=call(f,{'action':'get','artifact_id':f.aid,'offset':13,'max_chars':8000,'max_response_tokens':8192})
    assert len(f.calls)==1 and out['success'] is False and out['status_code']==502
    assert 'text' not in out and 'next_offset' not in out


def test_small_ranges_multi_slice_binary_and_source_are_unchanged(prepared,monkeypatch):
    f=prepared
    normal,_=call(f,{'action':'get','artifact_id':f.aid,'offset':13,'max_chars':1000,'max_response_tokens':8192})
    assert normal['success'] is True and normal['text']==f.text[13:1013] and normal['next_offset']==1013
    assert 'effective_max_chars' not in normal
    multi,_=call(f,{'action':'get','artifact_id':f.aid,'slices':[{'offset':13,'max_chars':100},{'offset':500,'max_chars':100}],'max_response_tokens':8192})
    assert multi['success'] is True and [r['text'] for r in multi['slices']]==[f.text[13:113],f.text[500:600]]
    rejected,_=call(f,{'action':'slice','artifact_id':f.aid,'slices':[{'offset':13,'max_chars':4000},{'offset':500,'max_chars':4000}],'max_response_tokens':8192})
    assert rejected['success'] is False and 'combined slice' in rejected['error']
    assert len(f.calls)==1  # Other scalar store reads not needed for multi or binary.
    # Binary metadata dispatch has its existing independent wire behavior.
    # Exercise the actual tool wrapper here; the scalar cap must not touch it.
    binary=f.server.local_ai_artifact(action='get',artifact_id=f.binary_id,binary=True,max_chars=50000,max_response_tokens=8192)
    assert binary['success'] is True and 'binary_payload' in binary and 'data_base64' not in binary and 'effective_max_chars' not in binary,binary
    source,_=call(f,{'action':'source','path':'source.txt','root':str(f.root),'max_chars':8000,'max_response_tokens':8192},mirror=False)
    assert source['success'] is True and source['file_sha256']==f.digest and 'effective_max_chars' not in source
    for max_chars in (0,50001):
        bad,_=call(f,{'action':'get','artifact_id':f.aid,'max_chars':max_chars})
        assert bad['success'] is False and bad['status_code']==400
    assert len(f.calls)==1


def test_exact_evidence_scope_and_stale_verification_remain_authoritative(prepared):
    f=prepared;f.source.write_text('changed synthetic source',encoding='utf-8')
    stale,_=call(f,{'action':'slice','artifact_id':f.eid,'max_chars':8000,'max_response_tokens':8192})
    assert stale['success'] is True and stale['source_verified'] is False and stale['stale'] is True
    assert stale['file_sha256']==f.digest and stale['effective_max_chars']==6000
    foreign,_=call(f,{'action':'get','artifact_id':f.foreign_id,'max_chars':8000,'max_response_tokens':8192})
    assert foreign['success'] is False and 'text' not in foreign and 'path' not in foreign
    assert len(f.calls)==2
