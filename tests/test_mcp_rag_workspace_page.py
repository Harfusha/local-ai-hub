"""The real HTTP workspace inventory and SDK page must have the same identities."""
import asyncio
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.http_api_get import HttpGetMixin
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.operation_contracts import operation_output_schema, validate_operation_output
from local_ai_hub.rag_workspaces import RAGWorkspaceMixin


class Store(RAGWorkspaceMixin):
    def __init__(self, path):
        self.path = path

    def _connect(self):
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        return con


class Handler(HttpGetMixin):
    def _send(self, status, payload):
        self.receipt = status, payload


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server, http_server

    root = tmp_path / 'fixture-root'
    root.mkdir()
    store = Store(tmp_path / 'rag.sqlite')
    registry = Store(tmp_path / 'registry.sqlite')
    names = [f'fixture-workspace-{i:03d}-stable-ref' for i in range(90)]
    with closing(store._connect()) as con, con:
        con.executescript('CREATE TABLE chunks(workspace TEXT,path TEXT); '
                          'CREATE TABLE files(workspace TEXT,path TEXT,chunk_count INTEGER);')
        con.executemany('INSERT INTO chunks VALUES (?,?)', [(n,'synthetic.py') for n in names])
        con.executemany('INSERT INTO files VALUES (?,?,?)', [(n,'synthetic.py',1) for n in names])
    with closing(registry._connect()) as con, con:
        con.execute('CREATE TABLE projects(workspace TEXT,root TEXT,status TEXT,phase TEXT,updated_at REAL)')
        con.executemany('INSERT INTO projects VALUES (?,?,?,?,?)', [(n,str(root),'complete','ready',1.0) for n in names[::2]])
        # Two registrations are ambiguous, not a navigation target.
        con.execute('INSERT INTO projects VALUES (?,?,?,?,?)', (names[1],str(root),'complete','ready',1.0))
        con.execute('INSERT INTO projects VALUES (?,?,?,?,?)', (names[1],str(root/'other'),'complete','ready',1.0))
        # A registered project is not necessarily physically accessible.
        con.execute('UPDATE projects SET root=? WHERE workspace=?', (str(root/'missing'),names[2]))
    cfg_path = tmp_path/'config.toml'
    cfg_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))
        +'\n[hardware]\nprofile="cpu"\nauto_tune=false\n[security]\nallowed_roots='+json.dumps([str(root)])
        +'\n[telemetry]\nmode="off"\n', encoding='utf-8')
    cfg = load_config(cfg_path, probe_hardware=False, include_capability_evidence=False)
    set_operational_mode(cfg['server']['state_dir'], 'active')
    monkeypatch.setattr(mcp_server, 'CFG', cfg)
    old_features = mcp_server.FEATURES
    monkeypatch.setattr(mcp_server, 'FEATURES', old_features)
    mcp_server._reconcile_feature_catalog(FeatureSet(cfg))
    monkeypatch.setattr(http_server, 'APP', SimpleNamespace(rag=store,preprocessor=registry))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, 'record', lambda _event: None)
    calls=[]
    def get(path, **_kwargs):
        assert urlsplit(path).path == '/api/rag/workspaces'
        h=Handler();h._handle_get_rag_workspaces(parse_qs(urlsplit(path).query))
        status,payload=h.receipt; calls.append((status,payload)); return payload
    monkeypatch.setattr(mcp_server.CLIENT,'get',get)
    try:
        yield mcp_server, store, registry, names, calls
    finally:
        mcp_server._reconcile_feature_catalog(old_features)


def call(server, **kwargs):
    args={'action':'list','limit':90,'offset':0, **kwargs}
    content, out=asyncio.run(server.mcp.call_tool('local_ai_rag',args))
    assert len(content)==1 and json.loads(content[0].text)==out
    return out


@pytest.mark.parametrize('budget,profile',[(512,'compact'),(1024,'minimal'),(4096,'standard'),(8192,'delta')])
def test_actual_workspace_page_traversal(prepared,budget,profile):
    server,store,_registry,names,calls=prepared
    shown=[]; offset=0
    while True:
        n=len(calls)
        out=call(server,offset=offset,max_response_tokens=budget,response_profile=profile)
        assert len(calls)==n+1 and calls[-1][0]==200
        raw=calls[-1][1]
        assert out['success'] is True and validate_operation_output('local_ai_rag','list',out) is None
        assert out['total']==90 and out['limit']==90 and out['offset']==offset
        assert 0<out['count']==len(out['workspaces'])<=len(raw['workspaces'])
        assert out['workspaces']==raw['workspaces'][:out['count']]
        assert out['truncated'] is (out['count']<len(raw['workspaces']))
        assert server.json_tokens(server._mcp_wire_view(out,structured=True))<=budget
        shown.extend(row['workspace_id'] for row in out['workspaces'])
        assert out['has_more'] is (len(shown)<len(names))
        if not out['has_more']:
            assert out['next_offset'] is None
            break
        assert out['next_offset']==offset+out['count']
        offset=out['next_offset']
        assert len(calls)<len(names)
    assert shown==names and len(set(shown))==90
    if budget==8192:
        assert len(calls)==2  # whole rows, no unexplained 50-row ceiling


def test_empty_and_existing_backend_limit_with_actual_registration_states(prepared):
    server,_store,_registry,names,calls=prepared
    out=call(server,limit=4,max_response_tokens=4096)
    assert out['workspaces']==calls[-1][1]['workspaces'] and out['count']==4
    assert out['has_more'] is True and out['next_offset']==4 and out['truncated'] is False
    assert out['workspaces'][0]['registration_status']=='registered'
    assert out['workspaces'][0]['root_available'] is True
    assert out['workspaces'][1]['registration_status']=='unknown' and 'root' not in out['workspaces'][1]
    assert out['workspaces'][2]['root_available'] is False
    assert out['workspaces'][3]['registration_status']=='unregistered' and 'root' not in out['workspaces'][3]
    empty=call(server,limit=4,offset=150,max_response_tokens=4096)
    assert empty['success'] is True and empty['workspaces']==[] and empty['count']==0
    assert empty['offset']==150 and empty['total']==90
    assert empty['has_more'] is False and empty['next_offset'] is None and empty['truncated'] is False
    assert len(calls)==2


def test_direct_tool_preserves_actual_backend_paging_without_wire_clipping(prepared):
    server,*_,calls=prepared
    out=server.local_ai_rag(action='list', limit=4, offset=0)
    assert len(calls)==1 and out['workspaces']==calls[-1][1]['workspaces']
    assert out['count']==4 and out['has_more'] is True and out['next_offset']==4
    assert out['truncated'] is False


def test_minimum_budget_is_typed_failure_not_false_empty(prepared):
    server,*_,calls=prepared
    out=call(server,max_response_tokens=128)
    assert len(calls)==1 and len(calls[0][1]['workspaces'])==90
    assert out['success'] is False and out['status_code']==413 and out['terminal'] is True and out['retryable'] is False
    assert 'workspaces' not in out and 'next_offset' not in out
    assert server.json_tokens(server._mcp_wire_view(out,structured=True))<=128


@pytest.mark.parametrize('mutation',[
    lambda value:{**value,'total':89},
    lambda value:{**value,'limit':89},
    lambda value:{**value,'offset':1},
    lambda value:{**value,'workspaces':value['workspaces'][:-1]},
    lambda value:{**value,'workspaces':[value['workspaces'][0]]*90},
    lambda value:{**value,'workspaces':[{**value['workspaces'][0],'workspace_id':''},*value['workspaces'][1:]]},
    lambda value:{**value,'workspaces':[{**value['workspaces'][0],'registration_status':'unknown'},*value['workspaces'][1:]]},
])
def test_invalid_receipt_never_advances_cursor(prepared,monkeypatch,mutation):
    server,*_,calls=prepared
    get=server.CLIENT.get
    monkeypatch.setattr(server.CLIENT,'get',lambda *args,**kwargs:mutation(get(*args,**kwargs)))
    out=call(server,max_response_tokens=4096)
    assert len(calls)==1 and out['success'] is False and out['status_code']==502
    assert 'workspaces' not in out and 'next_offset' not in out


def test_structural_unknown_counts_and_private_fields_do_not_become_zero_or_public(prepared,monkeypatch):
    server,*_,calls=prepared
    # The current active-structural router explicitly supplies nullable counts
    # when route metadata is unavailable. Use that exact documented shape.
    get=server.CLIENT.get
    def structural(*args,**kwargs):
        raw=get(*args,**kwargs)
        row={**raw['workspaces'][0], 'chunks':None,'files':None,'coverage_unknown':True,
             'route_status':'unavailable','active_profile':'structural_e5','route_epoch':7,
             'root_available':None, '_private':'never public',
             'preprocessing':{**raw['workspaces'][0]['preprocessing'],'_private':'never public'}}
        return {**raw, 'workspaces':[row,*raw['workspaces'][1:]]}
    monkeypatch.setattr(server.CLIENT,'get',structural)
    out=call(server,limit=2,max_response_tokens=4096)
    row=out['workspaces'][0]
    assert out['success'] is True and len(calls)==1 and row['chunks'] is None and row['files'] is None
    assert row['root_available'] is None and row['coverage_unknown'] is True and row['route_status']=='unavailable'
    assert row['active_profile']=='structural_e5' and row['route_epoch']==7
    assert '_private' not in row and '_private' not in row['preprocessing']
    assert validate_operation_output('local_ai_rag','list',out) is None
    assert 'workspace_id' in operation_output_schema('local_ai_rag','list')['properties']['workspaces']['items']['required']


def test_page_offset_cap_is_truthful_not_impossible_cursor():
    from local_ai_hub.mcp_response_budget import workspace_page_receipt, workspace_page_prefix
    from local_ai_hub.rag_constants import RAG_WORKSPACE_MAX_OFFSET as cap
    value={'success':True,'total':cap+2,'offset':cap,'limit':1,'workspaces':[
        {'workspace_id':'last-accessible','registration_status':'unregistered','chunks':1,'files':1}]}
    page=workspace_page_receipt(value,limit=1,offset=cap)
    out=workspace_page_prefix(page,1)
    assert out['has_more'] is True and out['next_offset'] is None and out['continuation_reason']=='page_window_limit'
