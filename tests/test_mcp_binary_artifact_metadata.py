"""Binary MCP requests return complete metadata, never binary payload bytes."""
import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.client import HubClient
from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.operation_contracts import validate_operation_output


@pytest.fixture
def prepared(tmp_path,monkeypatch):
    from local_ai_hub import mcp_server,http_server,inprocess_transport

    root=tmp_path/'fixture-root';root.mkdir();state=tmp_path/'state';state.mkdir()
    cfgpath=tmp_path/'config.toml';cfgpath.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(state))
        +'\n[hardware]\nprofile="cpu"\nauto_tune=false\n[security]\nallowed_roots='+json.dumps([str(root)])+'\n[telemetry]\nmode="off"\n',encoding='utf-8')
    cfg=load_config(cfgpath,probe_hardware=False,include_capability_evidence=False);set_operational_mode(state,'active')
    store=ArtifactStore(state);synthetic=b'owned synthetic byte fixture'; ids={
        'opaque':store.put_file_bytes(synthetic,kind='synthetic-opaque'),
        'image':store.put_bytes(b'\x89PNG\r\n\x1a\nsynthetic fixture only',kind='synthetic-image',mime_type='image/png'),
        'empty':store.put_file_bytes(b'',kind='synthetic-empty'),
    }
    metadata_calls=[];real_metadata=store.get_binary_metadata
    def metadata(aid):
        metadata_calls.append(aid);return real_metadata(aid)
    def no_payload(*args,**kwargs):
        pytest.fail('metadata-only MCP operation must not read binary payload or text')
    monkeypatch.setattr(store,'get_binary_metadata',metadata);monkeypatch.setattr(store,'get_binary',no_payload);monkeypatch.setattr(store,'get',no_payload)
    monkeypatch.setattr(http_server,'APP',SimpleNamespace(config=cfg,artifacts=store,telemetry=None))
    monkeypatch.setattr(inprocess_transport,'load_config',lambda *args,**kwargs:cfg)
    transport=inprocess_transport.InProcessTransport(str(cfgpath));client=HubClient(auto_start=False,inprocess_transport=transport,_loaded_config=cfg)
    monkeypatch.setattr(mcp_server,'CFG',cfg);monkeypatch.setattr(mcp_server,'CLIENT',_MCPHubClientAdapter(client))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,'record',lambda _event:None)
    old=mcp_server.FEATURES;monkeypatch.setattr(mcp_server,'FEATURES',old);mcp_server._reconcile_feature_catalog(FeatureSet(cfg))
    try:
        schema={t.name:t.inputSchema for t in asyncio.run(mcp_server.mcp.list_tools())}['local_ai_artifact']
        yield SimpleNamespace(server=mcp_server,store=store,client=client,ids=ids,calls=metadata_calls,schema=schema,synthetic=synthetic)
    finally:
        mcp_server._reconcile_feature_catalog(old);client.close()


def call(f,args):
    content,out=asyncio.run(f.server.mcp.call_tool('local_ai_artifact',args))
    assert len(content)==1
    visible=json.loads(content[0].text)
    assert visible==out
    return out


@pytest.mark.parametrize('kind',['opaque','image'])
@pytest.mark.parametrize('action',['get','slice'])
def test_exact_metadata_matches_direct_http_and_never_fetches_payload(prepared,kind,action):
    f=prepared;aid=f.ids[kind]
    direct=f.client.request('/api/artifact/get',{'artifact_id':aid,'binary':True,'metadata_only':True},
                           operational_action='get',requires_heavy_work=False,timeout=4)
    assert direct['success'] is True and direct['artifact_id']==aid and 'data_base64' not in direct
    args={'action':action,'artifact_id':aid,'binary':True,'max_chars':50000,'max_response_tokens':8192}
    assert Draft202012Validator(f.schema).is_valid(args)
    out=call(f,args)
    assert out['success'] is True,out
    assert all(out[key]==direct[key] for key in ('success','artifact_id','kind','mime_type','encoding','size_bytes','sha256','identity'))
    assert out['binary_payload']=='available through /api/artifact/get with binary=true'
    assert 'data_base64' not in out and 'text' not in out and 'slices' not in out
    assert 'effective_max_chars' not in out and f.calls==[aid,aid]
    assert validate_operation_output('local_ai_artifact',action,out) is None
    if kind=='opaque': assert out['sha256']==hashlib.sha256(f.synthetic).hexdigest()


def test_zero_length_metadata_is_verified_storage_not_missing_payload(prepared):
    f=prepared;aid=f.ids['empty'];out=call(f,{'action':'get','artifact_id':aid,'binary':True,'max_response_tokens':8192})
    assert out['success'] is True and out['size_bytes']==0 and out['identity']['size_bytes']==0
    assert out['sha256']==hashlib.sha256(b'').hexdigest() and f.calls==[aid]
    assert 'data_base64' not in out


@pytest.mark.parametrize('budget',[128,256,512,8192])
def test_whole_metadata_or_mirrored_typed_limit_default_action(prepared,budget):
    f=prepared;aid=f.ids['opaque']
    out=call(f,{'artifact_id':aid,'binary':True,'max_response_tokens':budget,'response_profile':'minimal'})
    assert f.calls==[aid]
    assert f.server.json_tokens(f.server._mcp_wire_view(out,structured=True))<=budget
    if budget>=512:
        assert out['success'] is True and out['identity']['artifact_id']==aid
        assert out['identity']['checksum']==out['sha256'] and out['size_bytes']==out['identity']['size_bytes']
    else:
        if out['success']:
            assert out['identity']['artifact_id']==aid and 'binary_payload' in out
        else:
            assert out['status_code']==413 and out['terminal'] is True and out['retryable'] is False
            assert 'identity' not in out and 'data_base64' not in out


@pytest.mark.parametrize('mutation',[
    lambda r:{**r,'artifact_id':'art_wrong'},
    lambda r:{**r,'sha256':'0'*64},
    lambda r:{**r,'size_bytes':True},
    lambda r:{**r,'encoding':'raw'},
    lambda r:{**r,'mime_type':'text/plain'},
    lambda r:{**r,'identity':{**r['identity'],'size_bytes':True}},
    lambda r:{**r,'identity':{'artifact_id':r['artifact_id']}},
    lambda r:{**r,'data_base64':'c3ludGhldGlj'},
])
def test_malformed_binary_metadata_fails_closed_without_inline_payload(prepared,monkeypatch,mutation):
    f=prepared;old=f.store.get_binary_metadata
    monkeypatch.setattr(f.store,'get_binary_metadata',lambda *a,**kw:mutation(old(*a,**kw)))
    out=call(f,{'action':'get','artifact_id':f.ids['opaque'],'binary':True,'max_response_tokens':8192})
    assert out['success'] is False and out['status_code']==502 and out['terminal'] is True and out['retryable'] is False,out
    assert 'data_base64' not in out and 'identity' not in out and len(f.calls)==1


def test_invalid_metadata_minimum_budget_stays_typed_in_both_channels(prepared,monkeypatch):
    f=prepared;old=f.store.get_binary_metadata
    monkeypatch.setattr(f.store,'get_binary_metadata',lambda *a,**kw:{**old(*a,**kw),'data_base64':'c3ludGhldGlj'})
    out=call(f,{'action':'get','artifact_id':f.ids['opaque'],'binary':True,'max_response_tokens':128})
    assert out['success'] is False and out['status_code']==502 and out['terminal'] is True and out['retryable'] is False
    assert 'data_base64' not in out and 'identity' not in out and len(f.calls)==1
    assert f.server.json_tokens(f.server._mcp_wire_view(out,structured=True))<=128


def test_only_exact_public_identity_fields_and_missing_artifact(prepared,monkeypatch):
    f=prepared;old=f.store.get_binary_metadata
    def add_unrecognized(*args,**kwargs):
        result=old(*args,**kwargs)
        if result.get('success') is not True: return result
        return {**result,'_private':'not public','identity':{**result['identity'],'_private':'not public'}}
    monkeypatch.setattr(f.store,'get_binary_metadata',add_unrecognized)
    out=call(f,{'action':'get','artifact_id':f.ids['opaque'],'binary':True,'max_response_tokens':8192})
    assert out['success'] is True and set(out['identity'])=={'artifact_id','kind','mime_type','encoding','size_bytes','checksum'}
    assert '_private' not in out and '_private' not in out['identity']
    missing=call(f,{'action':'get','artifact_id':'art_missing_fixture','binary':True,'max_response_tokens':8192})
    assert missing['success'] is False and 'identity' not in missing and 'data_base64' not in missing
    assert f.calls==[f.ids['opaque'],'art_missing_fixture']
