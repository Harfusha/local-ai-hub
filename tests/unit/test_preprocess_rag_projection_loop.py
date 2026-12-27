from contextlib import closing,contextmanager
import hashlib
from unittest.mock import MagicMock

import pytest
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


class FakeEmbedding:
    def __init__(self):self.inputs=[]
    def embed(self,texts,**kwargs):
        self.inputs.extend(texts)
        return {'success':True,'space_id':'fixture-space','embedding_space_id':'fixture-space',
                'model':'fixture-model','backend':'fixture-backend','device':'cpu','model_digest':'a'*64,
                'embeddings':[[1.0,0.0,0.0] for _ in texts]}


@contextmanager
def _build(tmp_path,monkeypatch,*,skip=False,extras=False):
    root=tmp_path/'repo';root.mkdir()
    (root/'package.json').write_text('{"name":"fixture-project","scripts":{"test":"fixture"},"dependencies":{"fixture-lib":"1.0"}}\n',encoding='utf-8')
    if extras:
        (root/'active.py').write_text('active_fixture = 1\n',encoding='utf-8')
        (root/'stale.py').write_text('stale_fixture = 2\n',encoding='utf-8')
    monkeypatch.setattr('local_ai_hub.model_capability_matrix.current_embedding_retrieval_route',
        lambda _cfg,*,operation,language=None:{'operation':operation,'language':language,'model':'fixture-model',
               'backend':'fixture-backend','device':'cpu','model_digest':'a'*64})
    config={'server':{'state_dir':str(tmp_path/'state')},'models':{'embedding':'fixture-model','embedding_dimension':3},
            'rag':{'extensions':['.json','.py'],'dedup_near_duplicates':False},
            'preprocessing':{'enabled':False,'skip_rag_for_deterministic_declarative':skip,
                             'compact_lexical_for_deterministic_declarative':True}}
    repo=RepositoryTools(config);det=DeterministicEngine(config,repo);embed=FakeEmbedding();rag=RAGStore(config,services=embed)
    prep=ProjectPreprocessor(config,services=MagicMock(),rag=rag,scheduler=MagicMock(),runtime=MagicMock(),repo_tools=repo,deterministic=det)
    prep.enabled=True;prep._yield=lambda:False
    try:
        assert prep.register(str(root))['success']
        assert prep._step_inventory(_row(prep,root)) and prep._step_hash(_row(prep,root))
        assert prep._step_hash(_row(prep,root))
        for path in root.iterdir():assert det.update_file(str(root),path.name,hashlib.sha256(path.read_bytes()).hexdigest())['success']
        assert det.refresh_manifests(str(root))['success']
        prep._set_project(str(root),phase='lexical')
        assert prep._step_lexical(_row(prep,root)) and prep._step_lexical(_row(prep,root))
        assert _row(prep,root)['phase']=='rag'
        projection=_source(prep,root,'package.json');assert projection[0]=='projection' and projection[1].startswith('PATH ')
        yield root,prep,rag,embed
    finally:prep.close();det.close()


def _row(prep,root):return dict(prep._project_row(str(root)))


def _source(prep,root,path):
    with closing(prep._connect()) as con:
        row=con.execute('SELECT text_origin,text FROM source_index WHERE root=? AND path=?',(str(root),path)).fetchone()
        return tuple(row) if row else None


def _ref(prep,root,path):
    with closing(prep._connect()) as con:
        row=con.execute('SELECT content_hash,rag_hash,needs_hash FROM file_refs WHERE root=? AND path=?',(str(root),path)).fetchone()
        return tuple(row)


def _capture(rag,monkeypatch):
    call=rag.index_paths_step;observed=[]
    def index(*args,**kwargs):
        result=call(*args,**kwargs);observed.append((list(kwargs['paths']),kwargs.get('content_overrides'),result));return result
    monkeypatch.setattr(rag,'index_paths_step',index)
    return observed


@pytest.mark.parametrize('warm',[False,True])
def test_real_projection_does_not_make_rag_rebuild_lexical_forever(tmp_path,monkeypatch,warm):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        source=(root/'package.json').read_text(encoding='utf-8');projection=_source(prep,root,'package.json')
        if not warm:prep.ingest_cache.invalidate('package.json',root=str(root))
        calls=_capture(rag,monkeypatch);progress=[]
        monkeypatch.setattr(prep,'_record_progress',lambda _root,count:progress.append(count))
        assert prep._step_rag(_row(prep,root))
        paths,overrides,result=calls[-1];assert paths==['package.json']
        assert overrides==({'package.json':source.rstrip('\n')} if warm else None)
        assert result['read_uncertain_paths']==[] and result['processed_paths']==paths
        ref=_ref(prep,root,'package.json');assert ref[0]==ref[1] and ref[2]==0
        assert _source(prep,root,'package.json')==projection
        assert _row(prep,root)['phase']=='rag' and progress==[1]
        assert embed.inputs and all('PATH package.json' not in text for text in embed.inputs)
        workspace=_row(prep,root)['workspace']
        assert rag.indexed_paths(workspace=workspace,paths=['package.json'])=={'package.json'}


def test_default_declarative_skip_keeps_projection_and_no_embedding(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch,skip=True) as (root,prep,rag,embed):
        projection=_source(prep,root,'package.json');calls=_capture(rag,monkeypatch)
        assert prep._step_rag(_row(prep,root))
        ref=_ref(prep,root,'package.json');assert ref[0]==ref[1] and ref[2]==0
        assert _source(prep,root,'package.json')==projection
        assert calls==[] and embed.inputs==[]


@pytest.mark.parametrize('origin',['source','unknown'])
def test_corrupt_raw_or_unqualified_legacy_override_still_triggers_actual_read_uncertainty(tmp_path,monkeypatch,origin):
    with _build(tmp_path,monkeypatch) as (root,prep,rag,embed):
        with closing(prep._connect()) as con,con:
            con.execute('UPDATE source_index SET text_origin=?,text=? WHERE root=? AND path=?',(origin,'unrelated fixture content',str(root),'package.json'))
        calls=_capture(rag,monkeypatch)
        assert prep._step_rag(_row(prep,root))
        paths,overrides,result=calls[-1]
        assert overrides=={'package.json':'unrelated fixture content'}
        assert result['read_uncertain_paths']==paths and result['processed_paths']==[]
        assert _source(prep,root,'package.json') is None and _row(prep,root)['phase']=='lexical'
        ref=_ref(prep,root,'package.json');assert ref[0]!=ref[1] and embed.inputs==[]


def test_cas_override_lookup_never_reads_skipped_or_stale_pending_hashes(tmp_path,monkeypatch):
    with _build(tmp_path,monkeypatch,skip=True,extras=True) as (root,prep,rag,embed):
        paths=('active.py','stale.py','package.json');digests={p:_ref(prep,root,p)[0] for p in paths}
        with closing(prep._connect()) as con,con:
            for path in paths:
                con.execute("INSERT INTO source_index(root,path,content_hash,text,updated_at,text_origin) VALUES(?,?,?,?,0,'source')",
                            (str(tmp_path/'other'),path,digests[path],(root/path).read_text(encoding='utf-8')))
            con.execute('DELETE FROM source_index WHERE root=? AND path=?',(str(root),'active.py'))
        prep.ingest_cache.invalidate('active.py',root=str(root))
        (root/'stale.py').write_text('stale_fixture = 987\n',encoding='utf-8')
        original=prep._connect;statements=[]
        def connect(*a,**k):
            con=original(*a,**k);con.set_trace_callback(statements.append);return con
        monkeypatch.setattr(prep,'_connect',connect)
        calls=_capture(rag,monkeypatch)
        assert prep._step_rag(_row(prep,root))
        requested,overrides,result=calls[-1]
        # The qualified backend now discovers stale bytes in its own existing
        # live read, so this path is requested but must never be embedded or
        # marked processed. Skipped declaratives still never enter the request.
        assert set(requested)=={'active.py','stale.py'}
        assert overrides=={'active.py':(root/'active.py').read_text(encoding='utf-8'),
                           'stale.py':'stale_fixture = 2'}
        assert result['processed_paths']==['active.py'] and result['inventory_stale_paths']==['stale.py']
        queries=[q for q in statements if 'WITH requested(content_hash)' in q]
        assert len(queries)==1 and digests['active.py'] in queries[0]
        assert digests['stale.py'] not in queries[0] and digests['package.json'] not in queries[0]
        assert _ref(prep,root,'stale.py')[2]==1
