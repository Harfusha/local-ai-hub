from contextlib import closing,contextmanager
import hashlib

import pytest
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools
from test_preprocess_rag_projection_loop import _build,_row,_ref,_source

OLD=b'def alpha_old():\n    return 1\n'
NEW=b'def bravo_new():\n    return 1\n'


def digest(raw):return hashlib.sha256(raw).hexdigest()


@contextmanager
def _engine(tmp_path):
    cfg={'server':{'state_dir':str(tmp_path/'state')}};a=tmp_path/'a';b=tmp_path/'b';a.mkdir();b.mkdir()
    engine=DeterministicEngine(cfg,RepositoryTools(cfg))
    try:yield a,b,engine
    finally:engine.close()


def _facts(engine,root,path):
    with closing(engine._connect()) as con:
        return [r[0] for r in con.execute("SELECT name FROM facts WHERE root=? AND path=? AND kind='function' ORDER BY name",(str(root),path))]


def _blob(engine,hash_value):
    with closing(engine._connect()) as con:
        row=con.execute('SELECT facts_json FROM fact_blobs WHERE content_hash=?',(hash_value,)).fetchone()
        return row[0] if row else None


@pytest.mark.parametrize('batch',[False,True])
def test_fresh_mismatch_never_poisons_shared_fact_blob_or_other_project(tmp_path,batch):
    with _engine(tmp_path) as (a,b,engine):
        (a/'module.py').write_bytes(NEW);(b/'module.py').write_bytes(OLD);expected=digest(OLD)
        if batch:
            bad=engine.update_files_batch(str(a),[('module.py',expected)])
            assert bad['updated']==0 and bad['failed']==1 and bad['source_digest_mismatch_paths']==['module.py']
        else:
            bad=engine.update_file(str(a),'module.py',expected)
            assert not bad['success'] and bad['error_code']=='source_digest_mismatch'
        assert _facts(engine,a,'module.py')==[] and _blob(engine,expected) is None
        assert engine.update_files_batch(str(b),[('module.py',expected)])['updated']==1
        assert _facts(engine,b,'module.py')==['alpha_old']
        assert 'alpha_old' in _blob(engine,expected) and 'bravo_new' not in _blob(engine,expected)


def test_batch_mismatch_preserves_valid_sibling_and_prior_facts(tmp_path):
    with _engine(tmp_path) as (a,b,engine):
        (a/'module.py').write_bytes(OLD);(a/'valid.py').write_bytes(b'def valid_fixture(): pass\n')
        assert engine.update_file(str(a),'module.py')['success']
        before=_facts(engine,a,'module.py'); old_blob=_blob(engine,digest(OLD))
        (a/'module.py').write_bytes(NEW)
        result=engine.update_files_batch(str(a),[('module.py',digest(b'def never_written(): pass\n')),('valid.py',digest((a/'valid.py').read_bytes()))])
        assert result['updated']==1 and result['failed']==1 and result['source_digest_mismatch_paths']==['module.py']
        assert _facts(engine,a,'module.py')==before and _blob(engine,digest(OLD))==old_blob
        assert _blob(engine,digest(b'def never_written(): pass\n')) is None
        assert _facts(engine,a,'valid.py')==['valid_fixture']


def test_valid_content_addressed_relink_keeps_no_source_read(tmp_path,monkeypatch):
    with _engine(tmp_path) as (a,b,engine):
        (a/'module.py').write_bytes(OLD);(b/'module.py').write_bytes(OLD);expected=digest(OLD)
        assert engine.update_file(str(a),'module.py',expected)['success']
        monkeypatch.setattr(engine.repo_tools,'_read_snapshot',lambda *a,**k:pytest.fail('valid verified content relink must remain cheap'))
        actual=engine.update_files_batch(str(b),[('module.py',expected)])
        assert actual['success'] and actual['updated']==1 and actual['fact_blob_hits']==1
        assert _facts(engine,b,'module.py')==['alpha_old']


@pytest.mark.parametrize('batch',[False,True])
def test_actual_preprocessor_stale_deterministic_ref_redirects_exact_path_to_hash(tmp_path,monkeypatch,batch):
    with _build(tmp_path,monkeypatch,extras=True) as (root,prep,rag,embed):
        engine=prep.deterministic;old=_ref(prep,root,'stale.py')[0];source=root/'stale.py'
        # Put a current lexical row under the old inventory digest but force
        # deterministic facts themselves to be fresh work for this path.
        with closing(engine._connect()) as con,con:
            con.execute('DELETE FROM files WHERE root=? AND path=?',(str(root),'stale.py'))
            con.execute('DELETE FROM facts WHERE root=? AND path=?',(str(root),'stale.py'))
            con.execute('DELETE FROM fact_blobs WHERE content_hash=?',(old,))
        engine._fact_blob_l1.clear()
        source.write_bytes(b'def newer_fixture(): pass\n')
        if not batch:monkeypatch.setattr(engine,'update_files_batch',None)
        prep._set_project(str(root),phase='deterministic')
        assert prep._step_deterministic(_row(prep,root))
        current=_ref(prep,root,'stale.py');assert current[0]==old and current[1] is None and current[2]==1
        assert _row(prep,root)['phase']=='hash' and _source(prep,root,'stale.py') is None
        assert _blob(engine,old) is None and _facts(engine,root,'stale.py')==[]
        assert _source(prep,root,'active.py') is not None and _ref(prep,root,'active.py')[2]==0
        assert prep._step_hash(_row(prep,root)) and prep._step_hash(_row(prep,root))
        prep._set_project(str(root),phase='deterministic');assert prep._step_deterministic(_row(prep,root))
        assert _facts(engine,root,'stale.py')==['newer_fixture'] and _ref(prep,root,'stale.py')[0]==digest(source.read_bytes())


def test_newer_editor_ref_survives_old_deterministic_mismatch_receipt(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch,extras=True) as (root,prep,rag,embed):
        engine=prep.deterministic;old=_ref(prep,root,'stale.py')[0];source=root/'stale.py'
        with closing(engine._connect()) as con,con:
            con.execute('DELETE FROM files WHERE root=? AND path=?',(str(root),'stale.py'))
            con.execute('DELETE FROM facts WHERE root=? AND path=?',(str(root),'stale.py'))
            con.execute('DELETE FROM fact_blobs WHERE content_hash=?',(old,))
        engine._fact_blob_l1.clear();source.write_bytes(b'def newer_fixture(): pass\n')
        original=engine.update_files_batch;captured=[]
        def race(*args,**kwargs):
            result=original(*args,**kwargs)
            latest=prep.fast_update_file(str(root),'stale.py',defer_derived=True)
            assert latest['success'] and latest['deterministic_updated']
            captured.append((_ref(prep,root,'stale.py'),_source(prep,root,'stale.py')))
            return result
        monkeypatch.setattr(engine,'update_files_batch',race)
        prep._set_project(str(root),phase='deterministic');assert prep._step_deterministic(_row(prep,root))
        assert captured and (_ref(prep,root,'stale.py'),_source(prep,root,'stale.py'))==captured[-1]
        assert captured[-1][0][0]==digest(source.read_bytes()) and captured[-1][0][2]==1
        assert _facts(engine,root,'stale.py')==['newer_fixture'] and _blob(engine,old) is None
