from contextlib import closing
import sqlite3

import pytest
from test_deterministic_fact_source_binding import _engine,_facts,_blob,digest


def test_bulk_fact_lookup_matches_single_for_cached_persisted_empty_and_missing(tmp_path, monkeypatch):
    with _engine(tmp_path) as (a, b, engine):
        full, empty, missing = (digest(value) for value in (b"full", b"empty", b"missing"))
        engine._fact_blob_put(full, "python", [{"name": "fixture"}])
        engine._fact_blob_put(empty, "python", [])
        engine._fact_blob_l1.clear()
        expected = {(h, "python"): engine._fact_blob_get(h, "python") for h in (full, empty, missing)}
        engine._fact_blob_l1.clear()
        engine._fact_blob_get(full, "python")  # One L1 hit, one persisted hit, one miss.
        connections = []
        connect = engine._connect
        monkeypatch.setattr(engine, "_connect", lambda *args, **kwargs: (connections.append(True), connect(*args, **kwargs))[1])
        actual = engine._fact_blobs_get([(full, "python"), (empty, "python"),
                                         (missing, "python"), (empty, "python")])
        assert actual == expected
        assert actual[(empty, "python")] == [] and actual[(missing, "python")] is None
        assert len(connections) == 1


@pytest.mark.parametrize('empty',[False,True])
def test_exact_observed_fact_blob_survives_persistent_eviction_without_fake_empty_parse(tmp_path,monkeypatch,empty):
    with _engine(tmp_path) as (a,b,engine):
        raw=b'' if empty else b'def retained_fixture():\n    return 1\n';h=digest(raw)
        (a/'same.py').write_bytes(raw);(b/'same.py').write_bytes(raw)
        assert engine.update_file(str(a),'same.py',h)['success']
        observed=engine._fact_blob_get(h,'python');assert observed is not None and bool(observed)==(not empty)
        with closing(engine._connect()) as con,con:con.execute('DELETE FROM fact_blobs WHERE content_hash=?',(h,))
        assert _blob(engine,h) is None
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',lambda *a,**k:pytest.fail('retained exact fact must not reread source'))
        monkeypatch.setattr(engine,'_extract_source_facts',lambda *a,**k:pytest.fail('retained fact object must not be reparsed from a placeholder'))
        result=engine.update_files_batch(str(b),[('same.py',h)])
        assert result['success'] and result['updated']==1 and result['failed']==0 and result['fact_blob_hits']==1
        assert _facts(engine,b,'same.py')==([] if empty else ['retained_fixture'])
        assert _blob(engine,h) is None  # intentionally evicted; no fake or duplicate persistent write


def test_one_qualified_blob_lookup_for_duplicate_digest_no_bulk_reread(tmp_path,monkeypatch):
    with _engine(tmp_path) as (a,b,engine):
        raw=b'def retained_fixture():\n    return 1\n';h=digest(raw)
        (a/'same.py').write_bytes(raw);assert engine.update_file(str(a),'same.py',h)['success']
        engine._fact_blob_l1.clear()  # actual persistent hit
        paths=['one.py','two.py','three.py']
        for path in paths:(b/path).write_bytes(raw)
        statements=[];original=engine._connect;lookups=[];getter=engine._fact_blobs_get
        def connect(*a,**k):
            con=original(*a,**k);con.set_trace_callback(statements.append);return con
        monkeypatch.setattr(engine,'_connect',connect)
        monkeypatch.setattr(engine,'_fact_blobs_get',lambda pairs:(lookups.append(pairs),getter(pairs))[1])
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',lambda *a,**k:pytest.fail('verified blob hit must remain cheap'))
        result=engine.update_files_batch(str(b),[(path,h) for path in paths])
        assert result['updated']==3 and result['fact_blob_hits']==3
        assert len(lookups)==1 and set(lookups[0])=={(h,'python')}
        assert len([q for q in statements if q.startswith('SELECT content_hash,language,facts_json FROM fact_blobs')])==1
        assert all(_facts(engine,b,path)==['retained_fixture'] for path in paths)


def test_retained_blob_survives_unresolved_bulk_lookup_error_and_fresh_sibling(tmp_path,monkeypatch):
    with _engine(tmp_path) as (a,b,engine):
        old=b'def retained_fixture():\n    return 1\n';fresh=b'def fresh_fixture():\n    return 2\n';h=digest(old);fresh_hash=digest(fresh)
        (a/'same.py').write_bytes(old);(b/'same.py').write_bytes(old);(b/'fresh.py').write_bytes(fresh)
        assert engine.update_file(str(a),'same.py',h)['success'];assert engine._fact_blob_get(h,'python') is not None
        with closing(engine._connect()) as con,con:con.execute('DELETE FROM fact_blobs WHERE content_hash=?',(h,))
        original=engine._connect;attempts=[];reads=[];read=engine.repo_tools._read_snapshot;bulk_queries=[0]
        class BrokenBulk:
            def __init__(self,con):self.con=con
            def execute(self,sql,params=()):
                if 'SELECT content_hash,language,facts_json FROM fact_blobs' in sql:
                    bulk_queries[0]+=1
                    if bulk_queries[0]>1:
                        attempts.append(params);raise sqlite3.OperationalError('synthetic unavailable bulk lookup')
                return self.con.execute(sql,params)
            def __getattr__(self,name):return getattr(self.con,name)
        monkeypatch.setattr(engine,'_connect',lambda *a,**k:BrokenBulk(original(*a,**k)))
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',lambda p,*a,**k:(reads.append(p.name),read(p,*a,**k))[1])
        result=engine.update_files_batch(str(b),[('same.py',h),('fresh.py',fresh_hash)])
        assert result['updated']==2 and result['fact_blob_hits']==1 and result['failed']==0
        assert reads==['fresh.py'] and attempts and h not in attempts[0] and fresh_hash in attempts[0]
        assert _facts(engine,b,'same.py')==['retained_fixture'] and _facts(engine,b,'fresh.py')==['fresh_fixture']
        assert _blob(engine,h) is None and 'fresh_fixture' in _blob(engine,fresh_hash)


def test_fresh_truly_empty_source_can_publish_empty_facts_from_actual_read(tmp_path,monkeypatch):
    with _engine(tmp_path) as (a,b,engine):
        (a/'empty.py').write_bytes(b''); h=digest(b''); reads=[];original=engine.repo_tools._read_snapshot
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',lambda p,*a,**k:(reads.append(p.name),original(p,*a,**k))[1])
        result=engine.update_files_batch(str(a),[('empty.py',h)])
        assert result['updated']==1 and result['fact_blob_hits']==0 and result['failed']==0
        assert reads==['empty.py'] and _facts(engine,a,'empty.py')==[] and _blob(engine,h)=='[]'
