from contextlib import closing
from pathlib import Path

import pytest
from local_ai_hub import __version__
from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache, stable_hash
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices
from local_ai_hub.process_utils import canonical_root


@pytest.fixture
def indexed(tmp_path):
    root = tmp_path / 'repo'
    root.mkdir()
    config = {'server': {'state_dir': str(tmp_path / 'state')}}
    repo = RepositoryTools(config)
    code = CodeIndex(config, repo)
    engine = DeterministicEngine(config, repo, code)
    for path, name in [('src/decl.py', 'target'), ('src/target_noise.py', 'path_noise'), ('src/x.py','x')]:
        target = root / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(f'def {name}(): pass\n', encoding='utf-8')
        with closing(code._connect()) as con:
            con.execute('INSERT INTO symbols(root,path,name,kind,line,end_line,container,name_path,signature,access,docstring) VALUES(?,?,?,?,?,?,?,?,?,?,?)', (str(root),path,name,'function',1,1,'',name,'','public',''))
            code._replace_symbol_trigrams(con,str(root),[path]);con.commit()
    try:
        yield root, code, engine
    finally:
        engine.close();code.close()


def _names(result):
    return [x['name'] for x in result.get('code_index',{}).get('symbols',[])]


def _service(engine):
    svc = LocalAIServices.__new__(LocalAIServices)
    svc.deterministic = engine
    svc.learner = None
    svc.repo_flight = SingleFlightCache(MemoryLRUCache())
    svc._touch_project = lambda root: None
    svc._repo_cache_state = lambda root: {'fingerprint':'fixed-current-fixture'}
    svc._refresh_changed_intelligence = lambda root: True
    return svc


@pytest.mark.parametrize('queries,expected', [(['target','target '],[['target'],['target','path_noise']]),(['target ','target'],[['target','path_noise'],['target']]),(['x','x '],[['x'],[]]),(['x ','x'],[[],['x']])])
def test_exact_raw_graph_shape_both_directions_inner_l1_l2(indexed, monkeypatch, queries, expected):
    root, code, engine = indexed
    assert engine._terms(queries[0]) == engine._terms(queries[1])
    assert engine.classify_intent(queries[0])==engine.classify_intent(queries[1])
    direct = [[x['name'] for x in code.query(str(root),q,24).get('symbols',[])] for q in queries]
    assert direct == expected
    calls=[];original=code.query
    def tracked(root,query,*args,**kwargs):
        calls.append(query);return original(root,query,*args,**kwargs)
    monkeypatch.setattr(code,'query',tracked)
    results = [engine.query(str(root),q,24) for q in queries]
    assert [_names(result) for result in results] == expected
    assert all(not result.get('query_cache_hit') for result in results)
    assert calls == queries
    for _ in range(2):
        results = [engine.query(str(root),q,24) for q in queries]
        assert [_names(result) for result in results]==expected
        assert all(result.get('query_cache_hit') is True for result in results)
        assert calls == queries
        engine._query_l1.clear()  # second iteration reads real persisted L2 rows
    assert calls == queries


@pytest.mark.parametrize('queries,expected', [(['target','target '],[['target'],['target','path_noise']]),(['target ','target'],[['target','path_noise'],['target']]),(['x','x '],[['x'],[]]),(['x ','x'],[[],['x']])])
def test_outer_singleflight_preserves_distinct_graph_shapes_and_repeat_hit(indexed,monkeypatch,queries,expected):
    root,code,engine=indexed;svc=_service(engine)
    calls=[];original=engine.query
    def tracked(root,query,*args,**kwargs):
        calls.append(query);return original(root,query,*args,**kwargs)
    monkeypatch.setattr(engine,'query',tracked)
    first=[svc.deterministic_query(str(root),q,24) for q in queries]
    assert [_names(result) for result in first]==expected
    assert all(result['cache_hit'] is False for result in first)
    second=[svc.deterministic_query(str(root),q,24) for q in queries]
    assert [_names(result) for result in second]==expected
    assert all(result['cache_hit'] is True for result in second)
    assert calls==queries


def test_ordered_term_prefix_changes_actual_fts_candidates_at_both_cache_layers(indexed):
    root,code,engine=indexed
    filler=' '.join(f'extraneous{i:02}' for i in range(11))
    queries=[f'route tokenalpha {filler} tokenomega', f'route tokenomega {filler} tokenalpha']
    assert sorted(engine._terms(queries[0]))==sorted(engine._terms(queries[1]))
    with closing(engine._connect()) as con:
        for name in ('tokenalpha','tokenomega'):
            path=f'src/{name}.py'
            con.execute('INSERT INTO facts(root,path,kind,name,value,line,extra_json) VALUES(?,?,?,?,?,?,?)',(str(root),path,'route',name,name,1,'{}'))
            con.execute('INSERT INTO fact_fts(root,path,kind,name,value) VALUES(?,?,?,?,?)',(str(root),path,'route',name,name))
        con.commit()
    # Exact uncached FTS witness: the other's term is outside the first 12.
    from local_ai_hub.query_intent_terms import filter_intent_noise
    assert [[row['name'] for row in engine._facts(str(root),kinds=['route'],terms=filter_intent_noise('routes',engine._terms(q)),limit=24)] for q in queries]==[['tokenalpha'],['tokenomega']]
    svc=_service(engine)
    results=[svc.deterministic_query(str(root),q,24) for q in queries]
    assert [[row['name'] for row in result['facts']] for result in results]==[['tokenalpha'],['tokenomega']]
    assert [result['terms'] for result in results]==[engine._terms(q) for q in queries]
    assert all(result['cache_hit'] is False for result in results)
    # Same non-graph ordered terms with whitespace change still reuse safe key.
    repeat=svc.deterministic_query(str(root),'  '+queries[0]+'  ',24)
    assert repeat['cache_hit'] is True and [row['name'] for row in repeat['facts']]==['tokenalpha']


def test_old_colliding_l1_l2_and_outer_keys_cannot_be_reused(indexed):
    root,code,engine=indexed;svc=_service(engine)
    query='x '
    old_params={'intent':engine.classify_intent(query)['intent'],'terms':sorted(set(engine._terms(query))),'limit':24}
    stale={'success':True,'code_index':{'symbols':[{'name':'wrong-old-shape'}]},'evidence':[]}
    generation=engine._generation(str(root))
    engine._query_cache_put(str(root),generation,stable_hash({'v':__version__,**old_params}),stale)
    outer_key=stable_hash({'op':'deterministic','root':canonical_root(str(root)),'state':'fixed-current-fixture','params':old_params,'version':2})
    svc.repo_flight.get_or_compute(outer_key,lambda:stale)
    actual=svc.deterministic_query(str(root),query,24)
    assert _names(actual)==[] and actual['cache_hit'] is False and not actual.get('query_cache_hit')
    assert svc.deterministic_query(str(root),query,24)['cache_hit'] is True
