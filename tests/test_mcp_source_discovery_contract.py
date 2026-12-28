"""The real SDK catalog must describe the mandatory exact source receipt."""
import asyncio
import json

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_action_guide, validate_operation_call
from local_ai_hub.operational_mode import set_operational_mode


@pytest.fixture(params=['generic_mcp', 'opencode'])
def prepared(request, tmp_path, monkeypatch):
    root = tmp_path / 'fixture-repo'
    root.mkdir()
    target = root / 'source.py'
    content = ''.join(f'line_{n:04d} = "{n:04d}"\n' for n in range(100))
    target.write_text(content, encoding='utf-8')
    cfg_path = tmp_path / 'config.toml'
    cfg_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='
        + json.dumps(str(tmp_path/'state'))
        + '\n[hardware]\nprofile="cpu"\nauto_tune=false\n[security]\nallowed_roots='
        + json.dumps([str(root)]) + '\n[telemetry]\nmode="off"\n', encoding='utf-8')
    cfg = load_config(cfg_path, probe_hardware=False, include_capability_evidence=False)
    set_operational_mode(cfg['server']['state_dir'], 'gaming')
    from local_ai_hub import mcp_server, source_slice
    from local_ai_hub.client_adapters.registry import ClientRegistry
    monkeypatch.setattr(mcp_server, 'CFG', cfg)
    original_features = mcp_server.FEATURES
    monkeypatch.setattr(mcp_server, 'FEATURES', original_features)
    original_adapter = mcp_server._client_adapter
    monkeypatch.setattr(mcp_server, '_client_adapter', ClientRegistry.get(client_id=request.param))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, 'record', lambda _event: None)
    fresh = FeatureSet(cfg)
    mcp_server._reconcile_feature_catalog(fresh)
    catalog = {tool.name:tool for tool in asyncio.run(mcp_server.mcp.list_tools())}
    assert {'local_ai_repo','local_ai_artifact'} <= catalog.keys()
    assert mcp_server._client_adapter.capabilities.compact_mcp_schemas == (request.param == 'opencode')
    real_read = source_slice.read_source_document
    reads, posts = [], []
    def counted(*args, **kwargs):
        reads.append(1)
        return real_read(*args, **kwargs)
    def no_post(*args, **kwargs):
        posts.append(1)
        pytest.fail('exact local source is not an HTTP operation')
    monkeypatch.setattr(source_slice, 'read_source_document', counted)
    monkeypatch.setattr(mcp_server.CLIENT, 'post', no_post)
    try:
        yield mcp_server, fresh, root, content, catalog, reads, posts
    finally:
        mcp_server._client_adapter = original_adapter
        mcp_server._reconcile_feature_catalog(original_features)


def call(server, tool, args):
    text, structured = asyncio.run(server.mcp.call_tool(tool,args))
    assert len(text) == 1 and json.loads(text[0].text) == structured
    return structured


@pytest.mark.parametrize('tool,offset', [('local_ai_repo','source_offset'), ('local_ai_artifact','offset')])
@pytest.mark.parametrize('missing',['root','path','expected_file_sha256','empty_digest','malformed_digest'])
def test_source_catalog_guide_and_dispatch_agree(prepared, tool, offset, missing):
    server, features, root, content, catalog, reads, posts = prepared
    validator = Draft202012Validator(catalog[tool].inputSchema)
    guide = operation_action_guide(tool,'source',features)
    focused = Draft202012Validator(guide['input_schema'])
    base = {'action':'source','root':str(root),'path':'source.py','line_start':1,'line_end':80,'max_chars':512}
    assert validator.is_valid(base) and focused.is_valid(base)
    first = call(server,tool,base)
    assert first['success'] is True and first['truncated'] is True and first['next_offset'] > 0
    assert len(reads) == 1
    assert first['text'] == content[:first['next_offset']]
    continuation = {**base,offset:first['next_offset'], 'expected_file_sha256':first['file_sha256']}
    assert validator.is_valid(continuation) and focused.is_valid(continuation)
    second = call(server,tool,continuation)
    assert second['success'] is True and second['text'] == content[first['next_offset']:second['next_offset']]
    assert len(reads) == 2 and not posts
    invalid = dict(continuation)
    if missing == 'empty_digest':
        invalid['expected_file_sha256'] = ''
    elif missing == 'malformed_digest':
        invalid['expected_file_sha256'] = 'not-a-source-digest'
    else:
        invalid.pop(missing)
    out = call(server, tool, invalid)
    assert out['success'] is False, (tool,missing,out)
    assert len(reads) == 2 and not posts
    assert not validator.is_valid(invalid), (tool, missing, 'catalog incorrectly accepts rejected call')
    assert not focused.is_valid(invalid), (tool, missing, 'guide incorrectly accepts rejected call')
    assert out['status_code'] == 400 and out['terminal'] is True and out['retryable'] is False
    assert ('expected_file_sha256' if missing in {'empty_digest','malformed_digest'} else missing) in out['error']
    assert {'root','path'} <= set(guide['input_schema']['required'])


def test_generated_schema_and_ordinary_artifact_paging_keep_exact_scope(prepared):
    server, features, root, _, catalog, reads, posts = prepared
    from local_ai_hub.generator import generate_mcp_tool_schemas
    generated = generate_mcp_tool_schemas(server.CFG)
    for tool, field in [('local_ai_repo','source_offset'),('local_ai_artifact','offset')]:
        validator = Draft202012Validator(generated[tool]['parameters'])
        source = {'action':'source','root':str(root),'path':'source.py','max_chars':512}
        assert validator.is_valid(source)
        assert not validator.is_valid({**source, field:1})
        assert validator.is_valid({**source, field:1, 'expected_file_sha256':'0'*64})
        # A syntactically valid but stale proof is still checked against real
        # source bytes, not accepted as authorization or leaked as evidence.
        stale = call(server,tool,{**source,field:1,'expected_file_sha256':'0'*64})
        assert stale['success'] is False and 'text' not in stale
    artifact = {'action':'slice','artifact_id':'Efixture','offset':25,'max_chars':512}
    assert Draft202012Validator(catalog['local_ai_artifact'].inputSchema).is_valid(artifact)
    assert Draft202012Validator(generated['local_ai_artifact']['parameters']).is_valid(artifact)
    assert validate_operation_call('local_ai_artifact',artifact,features) is None
    assert len(reads)==2 and not posts
