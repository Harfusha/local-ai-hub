import os
from contextlib import closing
from pathlib import Path

import pytest
from local_ai_hub.cache import MemoryLRUCache,SingleFlightCache
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices


@pytest.fixture
def indexed(tmp_path):
    root=tmp_path/'repo';root.mkdir();source=root/'module.py';source.write_text('def target():\n    return 1\n',encoding='utf-8')
    cfg={'server':{'state_dir':str(tmp_path/'state')}};tools=RepositoryTools(cfg);index=CodeIndex(cfg,tools)
    assert index.update_file(str(root),'module.py')['success'] is True
    service=LocalAIServices.__new__(LocalAIServices);service.code_index=index;service.repo_tools=tools;service.learner=None
    service.repo_flight=SingleFlightCache(MemoryLRUCache());service._touch_project=lambda _r: None;service._repo_cache_state=lambda _r:{'fingerprint':'fixture same stat'};service._refresh_changed_intelligence=lambda _r:True
    try:yield root,source,tools,index,service
    finally:index.close()


def _change(source):
    before=source.stat();source.write_text('def decoy_():\n    return 2\n',encoding='utf-8');assert source.stat().st_size==before.st_size
    os.utime(source,ns=(before.st_atime_ns,before.st_mtime_ns));assert source.stat().st_mtime_ns==before.st_mtime_ns


def _symbol(response):
    assert response['success'] is True and response['symbols'][0]['name']=='target'
    return response['symbols'][0]


def test_warm_and_cold_inline_never_attach_same_stat_wrong_code(indexed):
    root,source,tools,index,service=indexed
    initial=service.code_query(str(root),'target',include_code=True)
    first=_symbol(initial)
    assert 'def target()' in first['code']
    assert initial['cache_hit'] is False
    _change(source)
    warm=service.code_query(str(root),'target',include_code=True)
    assert warm['cache_hit'] is False and warm['freshness']['status']=='stat_current_candidates'
    assert 'code' not in _symbol(warm) and _symbol(warm)['code_unavailable_reason']=='indexed_source_mismatch_or_unavailable'
    service.repo_flight=SingleFlightCache(MemoryLRUCache())
    cold=service.code_query(str(root),'target',include_code=True)
    assert cold['cache_hit'] is False and 'code' not in _symbol(cold)
    assert 'decoy_' not in repr(cold)
    assert 'indexed_source_hashes' not in repr(cold)
    assert first.get('code_snapshot_matches_index') is True


def test_inline_request_does_not_pollute_inner_or_outer_metadata_cache(indexed):
    root,source,tools,index,service=indexed
    initial=service.code_query(str(root),'target',include_code=True)
    assert 'code' in _symbol(initial)
    metadata=service.code_query(str(root),'target',include_code=False)
    assert 'code' not in _symbol(metadata) and 'code_snapshot_matches_index' not in _symbol(metadata)
    assert metadata['cache_hit'] is False
    repeat=service.code_query(str(root),'target',include_code=False)
    assert repeat['cache_hit'] is True and 'code' not in _symbol(repeat)
    direct=index.query(str(root),'target',limit=24)
    assert 'code' not in _symbol(direct)


def test_concurrent_index_replacement_between_symbol_and_freshness_snapshots(indexed,monkeypatch):
    root,source,tools,index,service=indexed
    calls=[];old=index._candidate_freshness;old_slice=tools.file_slice
    def reindex(*args,**kwargs):
        if not calls:
            calls.append('reindex')
            _change(source)
            assert index.update_file(str(root),'module.py')['success'] is True
        return old(*args,**kwargs)
    slices=[]
    def tracked_slice(*args,**kwargs):
        slices.append(True);return old_slice(*args,**kwargs)
    monkeypatch.setattr(index,'_candidate_freshness',reindex);monkeypatch.setattr(tools,'file_slice',tracked_slice)
    result=service.code_query(str(root),'target',include_code=True)
    assert result['freshness']['status']=='stat_current_candidates' and calls==['reindex']
    assert 'code' not in _symbol(result) and _symbol(result)['code_unavailable_reason']=='indexed_source_unverified'
    assert not slices
    fresh=service.code_query(str(root),'decoy_',include_code=True)
    assert fresh['symbols'][0]['name']=='decoy_' and 'def decoy_()' in fresh['symbols'][0]['code']


def test_stat_unknown_or_stale_analyzer_never_reads_inline_code(indexed,monkeypatch):
    root,source,tools,index,service=indexed
    with closing(index._connect()) as con:
        con.execute('UPDATE files SET analyzer_version=? WHERE root=? AND path=?',('obsolete',str(root),'module.py'));con.commit()
    monkeypatch.setattr(tools,'file_slice',lambda *args,**kwargs: pytest.fail('must not read source without same-snapshot valid digest'))
    result=service.code_query(str(root),'target',include_code=True)
    assert result['freshness']['status']=='stale_candidates' and 'code' not in _symbol(result)
    assert _symbol(result)['code_unavailable_reason']=='indexed_source_unverified'


@pytest.mark.parametrize('bad',[{'root':'foreign'},{'path':'foreign.py'},{'start_line':2},{'end_line':1},{'file_sha256':'0'*64},{'text':None}])
def test_inline_slice_receipt_must_match_root_path_range_digest_and_text(indexed,monkeypatch,bad):
    root,source,tools,index,service=indexed;old=tools.file_slice
    def invalid(*args,**kwargs):return {**old(*args,**kwargs),**bad}
    monkeypatch.setattr(tools,'file_slice',invalid)
    result=service.code_query(str(root),'target',include_code=True)
    assert 'code' not in _symbol(result) and _symbol(result)['code_unavailable_reason']=='indexed_source_mismatch_or_unavailable'


def test_inline_same_snapshot_digest_uses_existing_query_statements_only(indexed,monkeypatch):
    root,source,tools,index,service=indexed
    statements=[];original=index._connect
    def connect():
        con=original();con.set_trace_callback(statements.append);return con
    monkeypatch.setattr(index,'_connect',connect)
    metadata=index.query(str(root),'target',limit=24)
    regular=list(statements);statements.clear()
    hashes={};inline=index.query(str(root),'target',limit=24,_indexed_source_hashes=hashes)
    inline_sql=list(statements)
    assert metadata==inline and len(hashes)==1 and len(hashes['module.py'])==64
    assert len(regular)==len(inline_sql)
    assert sum(stmt.startswith('SELECT') or stmt.startswith('WITH scored') for stmt in regular)==sum(stmt.startswith('SELECT') or stmt.startswith('WITH scored') for stmt in inline_sql)
    assert any('LEFT JOIN files AS indexed_file' in stmt for stmt in inline_sql)
    assert not any('LEFT JOIN files AS indexed_file' in stmt for stmt in regular)
    assert '_inline_content_hash' not in repr(inline) and '_indexed_source_hashes' not in repr(inline)
    statements.clear()
    again=index.query(str(root),'target',limit=24)
    assert again==metadata and len(statements)<len(regular)  # normal metadata L1 survives inline query
