"""The SDK catalog must require the same explicit repository scope as dispatch."""
import asyncio
import json
from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.operation_contracts import operation_action_guide, operation_actions, operation_contract
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.deterministic import DeterministicEngine
from jsonschema import Draft202012Validator
import pytest


@pytest.fixture(params=['generic_mcp','opencode'])
def prepared(request,tmp_path,monkeypatch):
    root=tmp_path/'fixture-repo';root.mkdir();(root/'example.py').write_text('def example():\n    return 17\n',encoding='utf-8')
    cfg_path=tmp_path/'config.toml';cfg_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(tmp_path/'state'))+'\n[hardware]\nprofile="cpu"\nauto_tune=false\n[features]\npreprocessing=true\nbatch_replacement=true\n[preprocessing]\nenabled=true\nfs_watcher_enabled=false\n[security]\nallowed_roots='+json.dumps([str(root)])+'\n[telemetry]\nmode="off"\n',encoding='utf-8')
    cfg=load_config(cfg_path,probe_hardware=False,include_capability_evidence=False);set_operational_mode(cfg['server']['state_dir'],'active')
    from local_ai_hub import mcp_server as server
    from local_ai_hub.client_adapters.registry import ClientRegistry
    monkeypatch.setattr(server,'CFG',cfg)
    old_features,old_adapter=server.FEATURES,server._client_adapter
    monkeypatch.setattr(server,'FEATURES',old_features);monkeypatch.setattr(server,'_client_adapter',ClientRegistry.get(client_id=request.param))
    monkeypatch.setattr(server._ACCOUNTING_REPORTER,'record',lambda _event:None)
    fresh=FeatureSet(cfg);server._reconcile_feature_catalog(fresh)
    catalog={tool.name:tool for tool in asyncio.run(server.mcp.list_tools())};assert 'local_ai_repo' in catalog
    repo=RepositoryTools(cfg);engine=DeterministicEngine(cfg,repo);calls=[]
    def post(path,payload,**_kwargs):
        calls.append((path,payload))
        if path=='/api/repo/find_files':
            return repo.find_files(payload['root'],pattern=payload['pattern'],limit=payload['limit'],offset=payload['offset'])
        if path=='/api/repo/map':
            return json.loads(json.dumps(repo.repo_map(payload['root'],max_symbols=payload['max_symbols'])))
        if path=='/api/repo/skeletonize':
            return engine.skeletonize_code(payload['code'],payload['target_symbols'],root=payload.get('root',''),path=payload.get('path',''))
        if path=='/api/review/diff':
            assert 'root' not in payload and payload['mode']=='ast' and payload['diff']
            return {'success':True,'mode':'ast','review_scope_complete':True,'changed_files':[],'summary':'synthetic diff dispatch accepted'}
        if path=='/api/search':
            assert payload['root']==str(root) and payload['query']=='example'
            return {'success':True,'results':[],'total_matches':0,'count_exact':True,'coverage_complete':True,'offset':0,'limit':payload['limit'],'has_more':False,'search_mode':'lexical'}
        pytest.fail(f'unexpected backend call {path}')
    def get(path,**_kwargs):
        calls.append((path,None));assert path.startswith('/api/preprocess/projects?')
        return {'success':True,'scope':'all_projects','offset':0,'next_offset':None,'inventory_revision':'0'*64,'total_projects':0,'projects':[]}
    monkeypatch.setattr(server.CLIENT,'post',post);monkeypatch.setattr(server.CLIENT,'get',get)
    try:
        yield server,fresh,root,Draft202012Validator(catalog['local_ai_repo'].inputSchema),calls
    finally:
        engine.close();server._client_adapter=old_adapter;server._reconcile_feature_catalog(old_features)


def call(server,args):
    text,out=asyncio.run(server.mcp.call_tool('local_ai_repo',args));assert len(text)==1 and json.loads(text[0].text)==out
    return out


@pytest.mark.parametrize('action,fields',[('find_files',{'pattern':'*.py'}),('search',{'query':'example','search_mode':'lexical'}),('map',{})])
def test_ordinary_repo_requires_explicit_root_before_dispatch(prepared,action,fields):
    server,features,root,validator,calls=prepared;args={'action':action,**fields}
    focused=Draft202012Validator(operation_action_guide('local_ai_repo',action,features)['input_schema'])
    missing=call(server,args)
    assert missing['success'] is False and not calls
    assert not validator.is_valid(args) and not focused.is_valid(args), (action,'schema accepts rejected missing root')
    assert missing['status_code']==400 and 'root' in missing['error']
    for invalid in ('.','relative','', 'C:relative'):
        out=call(server,{**args,'root':invalid})
        assert out['success'] is False and out['status_code']==400 and not calls
        assert not validator.is_valid({**args,'root':invalid}) and not focused.is_valid({**args,'root':invalid})
    good={**args,'root':str(root)}
    assert validator.is_valid(good) and focused.is_valid(good)
    out=call(server,good);assert out['success'] is True and len(calls)==1
    assert calls[0][1]['root']==str(root)
    assert 'root' in operation_contract('local_ai_repo')['actions'][action]['required']


def test_rootless_inline_and_all_projects_exceptions_preserved(prepared):
    server,features,root,validator,calls=prepared
    routes=[({'action':'skeletonize','query':'def example():\n    return 17\n'},'/api/repo/skeletonize'),
            ({'action':'review_diff','mode':'ast','diff':'--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-old\n+new'},'/api/review/diff')]
    if 'preprocess_status' in operation_actions('local_ai_repo',features):
        routes.append(({'action':'preprocess_status','mode':'all_projects'},'/api/preprocess/projects?'))
    assert len(routes)==3
    for args,path in routes:
        focused=Draft202012Validator(operation_action_guide('local_ai_repo',args['action'],features)['input_schema'])
        assert validator.is_valid(args) and focused.is_valid(args)
        n=len(calls);out=call(server,args);assert out['success'] is True and len(calls)==n+1,(args['action'],out)
        assert calls[-1][0].startswith(path)
        assert calls[-1][1] is None or 'root' not in calls[-1][1]
    for args in ({'action':'skeletonize','path':'example.py'}, {'action':'review_diff','mode':'ast'},
                 {'action':'preprocess_status'}, {'action':'review_diff','mode':'ast','diff':'synthetic diff','root':'relative'},
                 {'action':'preprocess_status','mode':'all_projects','root':str(root)}):
        n=len(calls);out=call(server,args);assert out['success'] is False and len(calls)==n
        assert not validator.is_valid(args),args


def test_canonical_registry_and_generated_schema_have_one_root_rule():
    from local_ai_hub.operation_contracts import (OPERATION_CONTRACTS,operation_input_schema,
        operation_tool_input_schema,operation_metadata,validate_operation_arguments)
    contract=operation_contract('local_ai_repo')
    exceptions={'review_diff','skeletonize','preprocess_status'}
    for action,row in contract['actions'].items():
        if action in exceptions:
            continue
        assert 'root' in row['required'] and 'root' in row['non_empty']
        assert 'root' in operation_input_schema('local_ai_repo',action)['required']
        assert 'root' in operation_metadata('local_ai_repo')['actions'][action]['required']
    for compact in (False,True):
        schema=operation_tool_input_schema('local_ai_repo',compact=compact)
        root_rules=[rule for rule in schema['then']['allOf'] if rule.get('if',{}).get('properties',{}).get('action',{}).get('not',{}).get('enum')]
        assert len(root_rules)==1 and set(root_rules[0]['if']['properties']['action']['not']['enum'])==exceptions
        assert 'default' not in schema['properties']['root']
        total=sum(len(json.dumps(operation_tool_input_schema(tool,compact=compact),separators=(',',':'))) for tool in OPERATION_CONTRACTS)
        assert total<100_000
    example=operation_action_guide('local_ai_repo','skeletonize')['example']
    assert 'root' not in example and validate_operation_arguments('local_ai_repo','skeletonize',example) is None
