from contextlib import closing,contextmanager
import hashlib

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools

OLD=b'{"name":"fixture","dependencies":{"alpha-lib":"1.0"},"scripts":{"test":"alpha-test"}}\n'
NEW=b'{"name":"fixture","dependencies":{"bravo-lib":"2.0"},"scripts":{"test":"bravo-test"}}\n'
def digest(raw):return hashlib.sha256(raw).hexdigest()

@contextmanager
def _engine(tmp_path):
    cfg={'server':{'state_dir':str(tmp_path/'state')}};a=tmp_path/'a';b=tmp_path/'b';a.mkdir();b.mkdir();repo=RepositoryTools(cfg);engine=DeterministicEngine(cfg,repo)
    try:yield a,b,engine
    finally:engine.close()

def _state(engine,root):
    with closing(engine._connect()) as con:
        row=con.execute('SELECT manifest_hash FROM project_state WHERE root=?',(str(root),)).fetchone()
        deps=con.execute('SELECT source,name,version FROM dependencies WHERE root=? ORDER BY name',(str(root),)).fetchall()
        scripts=con.execute('SELECT source,name,command FROM scripts WHERE root=? ORDER BY name',(str(root),)).fetchall()
        return (row[0] if row else None,[tuple(x) for x in deps],[tuple(x) for x in scripts])

def _blob(engine,d):
    with closing(engine._connect()) as con:
        return [(x[0],x[1]) for x in con.execute('SELECT deps_json,scripts_json FROM manifest_blobs WHERE content_hash=?',(d,))]


def test_manifest_change_between_digest_scan_and_parse_cannot_poison_other_root(tmp_path,monkeypatch):
    with _engine(tmp_path) as (a,b,engine):
        pa=a/'package.json';pb=b/'package.json';pa.write_bytes(OLD);pb.write_bytes(OLD)
        original=engine.repo_tools._read_snapshot;once=[]
        def interleave(path,*args,**kwargs):
            snapshot=original(path,*args,**kwargs)
            if path==pa and not once:
                once.append(True);pa.write_bytes(NEW);engine.repo_tools.invalidate_snapshot(pa)
            return snapshot
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',interleave)
        result=engine.refresh_manifests(str(a)); assert once
        a_state=_state(engine,a)
        # Any accepted snapshot must bind its own actual digest, never publish
        # bravo rows under alpha's cache/manifest identity.
        old_blob=_blob(engine,digest(OLD))
        assert engine.refresh_manifests(str(b))['success'] is True
        b_state=_state(engine,b)
        assert (b_state[1],b_state[2])==([('package.json','alpha-lib','1.0')],[('package.json','test','alpha-test')]), (old_blob,b_state)
        assert all('bravo' not in x for row in old_blob for x in row)
        assert result['success'] is False and result['coverage_complete'] is False and a_state==(None,[],[])
        assert engine.refresh_manifests(str(a))['success'] is True
        assert _state(engine,a)[1]==[('package.json','bravo-lib','2.0')]


def test_unchanged_root_and_cross_root_current_cache_do_not_parse_or_read_twice(tmp_path,monkeypatch):
    with _engine(tmp_path) as (a,b,engine):
        pa=a/'package.json';pb=b/'package.json';pa.write_bytes(OLD);pb.write_bytes(OLD)
        seen=[];original=engine.repo_tools._read_snapshot
        def counted(path,*args,**kwargs):seen.append((path,kwargs.get('max_bytes')));return original(path,*args,**kwargs)
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',counted)
        assert engine.refresh_manifests(str(a))['success']; assert [p for p,_ in seen]==[pa,pa]
        assert all(n==engine.max_manifest_bytes for _,n in seen)
        prior=_state(engine,a);seen.clear()
        import local_ai_hub.deterministic_build as module
        monkeypatch.setattr(module,'parse_manifest_dispatch',lambda *a,**k: __import__('pytest').fail('current cache must not parse'))
        assert engine.refresh_manifests(str(a))['cached'] is True and _state(engine,a)==prior
        assert [p for p,_ in seen]==[pa];seen.clear()
        engine._manifest_blob_l1.clear() # verify persisted current version, not just L1
        assert engine.refresh_manifests(str(b))['success'] and _state(engine,b)[1:]==prior[1:]
        assert [p for p,_ in seen]==[pb] # content-addressed cross-root cache hit


def test_unqualified_legacy_blob_and_aggregate_are_rebuilt_only_for_manifest(tmp_path):
    from local_ai_hub import __version__
    from local_ai_hub.cache import stable_hash
    with _engine(tmp_path) as (a,b,engine):
        path=a/'package.json';path.write_bytes(OLD);h=digest(OLD);prior=stable_hash([('package.json',h)])
        assert engine.update_file(str(a),'package.json',h)['success']
        with closing(engine._connect()) as con,con:
            con.execute('INSERT INTO manifest_blobs VALUES(?,?,?,?,?,0)',(h,__version__,'package.json','[["bravo-lib","2.0","dependencies"]]','[["test","bravo-test","tests"]]'))
            con.execute('UPDATE project_state SET manifest_hash=? WHERE root=?',(prior,str(a)))
            con.execute('INSERT INTO dependencies VALUES(?,?,?,?,?)',(str(a),'package.json','bravo-lib','2.0','dependencies'))
            con.execute('INSERT INTO scripts VALUES(?,?,?,?,?)',(str(a),'package.json','test','bravo-test','tests'))
            facts_before=con.execute('SELECT COUNT(*) FROM fact_blobs').fetchone()[0]
        actual=engine.refresh_manifests(str(a));assert actual['success'] and not actual['cached']
        state=_state(engine,a);assert state[0]!=prior and state[1]==[('package.json','alpha-lib','1.0')] and state[2]==[('package.json','test','alpha-test')]
        with closing(engine._connect()) as con:
            versions=con.execute('SELECT analyzer_version FROM manifest_blobs WHERE content_hash=? ORDER BY analyzer_version',(h,)).fetchall()
            assert len(versions)==2 and any(x[0]==__version__ for x in versions) # no historical delete
            assert con.execute('SELECT COUNT(*) FROM fact_blobs').fetchone()[0]==facts_before
        assert engine.refresh_manifests(str(a))['cached'] is True


def test_read_uncertainty_and_overbound_do_not_clear_prior_or_cache_empty(tmp_path,monkeypatch):
    import pytest
    with _engine(tmp_path) as (a,b,engine):
        path=a/'package.json';path.write_bytes(OLD);assert engine.refresh_manifests(str(a))['success'];prior=_state(engine,a)
        path.write_bytes(NEW);engine.repo_tools.invalidate_snapshot(path)
        original=engine.repo_tools._read_snapshot
        for failed_read in (1,2):
            seen=[]
            def fail(path,*args,**kwargs):
                seen.append(path)
                if len(seen)==failed_read:raise OSError('fixture read failure')
                return original(path,*args,**kwargs)
            monkeypatch.setattr(engine.repo_tools,'_read_snapshot',fail)
            result=engine.refresh_manifests(str(a));assert result['success'] is False and result['coverage_complete'] is False
            assert _state(engine,a)==prior and _blob(engine,digest(NEW))==[]
        engine.max_manifest_bytes=256;seen=[]
        def grow(path,*args,**kwargs):
            snapshot=original(path,*args,**kwargs);seen.append(path)
            if len(seen)==1:path.write_bytes(b'x'*257);engine.repo_tools.invalidate_snapshot(path)
            return snapshot
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',grow)
        result=engine.refresh_manifests(str(a));assert result['success'] is False and _state(engine,a)==prior and _blob(engine,digest(NEW))==[]
        # A truly empty *discovered* manifest set is still a valid snapshot.
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',original)
        assert engine.refresh_manifests(str(b))['success'] and _state(engine,b)[1:]==([],[])


def test_older_manifest_refresh_cannot_overwrite_newer_committed_projection(tmp_path,monkeypatch):
    with _engine(tmp_path) as (a,b,engine):
        path=a/'package.json';path.write_bytes(OLD);old=engine._parse_manifest;race=[]
        def parse(*args,**kwargs):
            result=old(*args,**kwargs)
            if not race:
                race.append(True);path.write_bytes(NEW);engine.repo_tools.invalidate_snapshot(path)
                assert engine.refresh_manifests(str(a))['success']
                race.append(_state(engine,a))
            return result
        monkeypatch.setattr(engine,'_parse_manifest',parse)
        older=engine.refresh_manifests(str(a));assert older['success'] is False and older['reason']=='manifest_state_changed'
        assert _state(engine,a)==race[1] and _state(engine,a)[1]==[('package.json','bravo-lib','2.0')]


def test_manifest_incomplete_does_not_block_ordinary_lexical_phase(tmp_path,monkeypatch,caplog):
    from test_preprocess_rag_projection_loop import _build,_row
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        monkeypatch.setattr(prep.deterministic,'refresh_manifests',lambda *a,**k:{'success':False,'reason':'manifest_source_unverified','coverage_complete':False})
        prep._set_project(str(root),phase='deterministic'); assert prep._step_deterministic(_row(prep,root))
        assert _row(prep,root)['phase']=='lexical' and not embed.inputs
        assert 'Deterministic manifest refresh incomplete (manifest_source_unverified)' in caplog.text


def test_parse_exception_never_publishes_false_empty_manifest_cache(tmp_path,monkeypatch):
    import local_ai_hub.deterministic_build as module
    with _engine(tmp_path) as (a,b,engine):
        path=a/'package.json';path.write_bytes(OLD);assert engine.refresh_manifests(str(a))['success'];previous=_state(engine,a)
        path.write_bytes(NEW);engine.repo_tools.invalidate_snapshot(path)
        def fail(*a,**k):raise ValueError('synthetic parser error')
        monkeypatch.setattr(module,'parse_manifest_dispatch',fail)
        result=engine.refresh_manifests(str(a));assert result['success'] is False and _state(engine,a)==previous and _blob(engine,digest(NEW))==[]
