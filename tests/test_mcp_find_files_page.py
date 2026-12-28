"""Whole paths and their delivered cursor are one actual MCP page receipt."""
import asyncio
import json

import pytest
from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.operation_contracts import validate_operation_output
from local_ai_hub.repo_tools import RepositoryTools


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    root = tmp_path / 'fixture-repo'
    root.mkdir()
    for i in range(90):
        (root / f'fixture_{i:03d}_longer_demo_source_name.py').write_text('pass\n', encoding='utf-8')
    cfg_path = tmp_path / 'config.toml'
    cfg_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='
        + json.dumps(str(tmp_path/'state'))
        + '\n[hardware]\nprofile="cpu"\nauto_tune=false\n[security]\nallowed_roots='
        + json.dumps([str(root)]) + '\n[telemetry]\nmode="off"\n', encoding='utf-8')
    cfg = load_config(cfg_path, probe_hardware=False, include_capability_evidence=False)
    set_operational_mode(cfg['server']['state_dir'], 'active')
    from local_ai_hub import mcp_server
    monkeypatch.setattr(mcp_server, 'CFG', cfg)
    original_features = mcp_server.FEATURES
    monkeypatch.setattr(mcp_server, 'FEATURES', original_features)
    mcp_server._reconcile_feature_catalog(FeatureSet(cfg))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, 'record', lambda _event: None)
    repo = RepositoryTools(cfg)
    calls=[]
    def backend(path, payload, **_kwargs):
        assert path == '/api/repo/find_files'
        result = repo.find_files(payload['root'], pattern=payload['pattern'], limit=payload['limit'], offset=payload['offset'])
        calls.append((payload, result))
        return result
    monkeypatch.setattr(mcp_server.CLIENT, 'post', backend)
    try:
        yield mcp_server, root, repo, calls
    finally:
        mcp_server._reconcile_feature_catalog(original_features)


def call(server, root, **kwargs):
    args = {'action':'find_files','root':str(root),'pattern':'*.py','limit':90,'offset':0,**kwargs}
    text, structured = asyncio.run(server.mcp.call_tool('local_ai_repo',args))
    assert len(text)==1 and json.loads(text[0].text)==structured
    return structured


@pytest.mark.parametrize('budget,profile',[(512,'compact'),(1024,'minimal'),(4096,'standard'),(8192,'delta')])
def test_actual_stable_inventory_pages_no_false_exhaustion(prepared, budget, profile):
    server, root, repo, calls = prepared
    expected = repo.find_files(str(root), pattern='*.py', limit=90, offset=0)['files']
    shown, offset = [], 0
    while True:
        out = call(server,root,offset=offset,max_response_tokens=budget,response_profile=profile)
        assert out['success'] is True, out
        assert validate_operation_output('local_ai_repo','find_files',out) is None
        assert out['count'] == len(out['files']) > 0
        assert out['offset'] == offset and out['limit'] == 90 and out['total_matches'] == len(expected)
        assert out['files'] == expected[offset:offset+out['count']]
        if budget >= 4096:
            assert len(out['files']) == 90  # No arbitrary 50-item ceiling.
        assert server.json_tokens(server._mcp_wire_view(out,structured=True)) <= budget
        assert out['truncated'] is (len(out['files']) < len(calls[-1][1]['files']))
        shown.extend(out['files'])
        assert out['has_more'] is (len(shown)<len(expected))
        if not out['has_more']:
            assert out['next_offset'] is None
            break
        next_offset=out['next_offset']
        assert next_offset==offset+out['count']
        offset=next_offset
        assert len(calls)<len(expected)
    assert shown==expected and len(shown)==len(set(shown))==90
    assert len(calls)==(1 if budget>=4096 else len({p['offset'] for p,_ in calls}))


def test_existing_backend_offset_limit_and_empty_page(prepared):
    server, root, _, calls=prepared
    out=call(server,root,offset=20,limit=15,max_response_tokens=4096)
    raw=calls[-1][1]
    assert out['files']==raw['files'] and out['count']==15 and out['total_matches']==90
    assert out['has_more'] is True and out['next_offset']==35 and out['truncated'] is False
    empty=call(server,root,offset=150,limit=10,max_response_tokens=4096)
    assert empty['success'] is True and empty['files']==[] and empty['count']==0
    assert empty['offset']==150 and empty['total_matches']==90 and empty['has_more'] is False and empty['next_offset'] is None
    assert len(calls)==2


def test_too_long_path_typed_budget_failure_and_gaming_remains_blocked(prepared):
    server, root, _, calls=prepared
    # One real path whose complete name cannot fit the minimum mirrored wire.
    (root/('z'*240+'.py')).write_text('pass\n',encoding='utf-8')
    out=call(server,root,pattern='z*.py',limit=1,max_response_tokens=128)
    assert out['success'] is False and out['status_code']==413 and out['retryable'] is False
    assert 'files' not in out and 'next_offset' not in out
    assert len(calls)==1 and calls[0][1]['count']==1
    assert server.json_tokens(server._mcp_wire_view(out,structured=True))<=128
    set_operational_mode(server.CFG['server']['state_dir'],'gaming')
    denied=call(server,root,max_response_tokens=4096)
    assert denied['success'] is False and denied['operation_not_started'] is True
    assert len(calls)==1


@pytest.mark.parametrize('field,replacement',[('count',91),('has_more',True),('total_matches',89),('offset',1),('root','/foreign-root')])
def test_unbound_or_invalid_inventory_receipt_rejected(prepared,monkeypatch,field,replacement):
    server,root,_,calls=prepared
    original=server.CLIENT.post
    def corrupt(*args,**kwargs):
        return {**original(*args,**kwargs),field:replacement}
    monkeypatch.setattr(server.CLIENT,'post',corrupt)
    out=call(server,root,max_response_tokens=4096)
    assert out['success'] is False and out['status_code']==502 and 'files' not in out
    assert len(calls)==1


def test_existing_offset_ceiling_reports_unavailable_continuation():
    from local_ai_hub.mcp_response_budget import file_page_prefix,valid_file_page
    page={'success':True,'root':'/fixture','pattern':'*.py','files':['last.py'],
          'offset':2047,'limit':1,'count':1,'total_matches':2050,'has_more':True}
    assert valid_file_page(page)
    result=file_page_prefix(page,1)
    assert result['has_more'] is True and result['next_offset'] is None
    assert result['continuation_reason']=='page_window_limit' and result['count']==1
