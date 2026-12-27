from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest
from local_ai_hub.evidence import EvidenceStore, is_evidence_id
from local_ai_hub.services import LocalAIServices


def _build(tmp_path, *, lexical=True, rag_count=2, missing_range=False, store=True):
    root = tmp_path / 'repo'
    root.mkdir()
    evidence = []
    semantic = []
    if lexical:
        data = b'needle = 1\n'
        (root / 'lex.py').write_bytes(data)
        evidence.append({'path':'lex.py','text':'needle = 1','start_line':1,'end_line':1,'file_sha256':hashlib.sha256(data).hexdigest(),'score':1})
    for i in range(rag_count):
        path = f'rag{i}.py'
        text = f'value = {i}'
        data = (text+'\n').encode()
        (root/path).write_bytes(data)
        row={'path':path,'chunk_no':i,'text':text,'content_hash':hashlib.sha256(data).hexdigest(),'start_line':1,'end_line':1}
        if missing_range and i == rag_count-1:
            row.pop('end_line')
            # Even a backend-declared content-addressed-looking ID is not a write receipt.
            row['evidence_id']='E'+'a'*20
        semantic.append(row)
    class Repo:
        @staticmethod
        def iter_files(_root):
            return list(root.iterdir())
        @staticmethod
        def search_terms(_query):
            return ['needle']
        @staticmethod
        def context_pack(root_value, query, *, max_tokens, top_k, **kwargs):
            return {'success':True,'root':str(root),'query':query,'context': 'needle evidence' if lexical else '', 'evidence': [dict(x) for x in evidence], 'scanned_files':len(evidence)}
        context_pack_paths = staticmethod(lambda root_value, query, paths, **kwargs: Repo.context_pack(root_value,query,**kwargs))
    class Rag:
        searches=0
        @staticmethod
        def workspace_id(_root): return 'fixture-workspace'
        @staticmethod
        def require_workspace_root(*,workspace,root):
            assert workspace=='fixture-workspace' and Path(root).is_dir()
        @staticmethod
        def has_workspace_chunks(*,workspace): return workspace=='fixture-workspace'
        def search(self,*args,**kwargs):
            self.searches += 1
            return {'success':True,'results':[dict(x) for x in semantic]}
    svc=LocalAIServices.__new__(LocalAIServices)
    svc.config={'search':{},'features':{'rag': bool(rag_count)},'preprocessing':{}}
    svc.learner=None;svc.repo_tools=Repo();svc.deterministic=SimpleNamespace(related_paths=lambda *args,**kwargs:[])
    svc.code_index=None;svc.preprocessor=None;svc.external_tools=None;svc.rag=Rag() if rag_count else None
    svc.evidence_store=EvidenceStore(tmp_path/'state') if store else None
    return root,svc


def _run(root,svc):
    return svc._hybrid_context_uncached(str(root),'needle',workspace=None,max_tokens=900,quality_first=True,rag_revision='fixture',rag_revision_available=True)


def _receipt(status,included,attempted,count):
    return {'status':status,'included_count':included,'write_attempted_count':attempted,'receipt_count':count}


def _assert_detail(output, aggregate, lexical, rag):
    assert output['success'] is True
    retrieval=output['retrieval']
    assert retrieval['evidence_persistence']==aggregate
    assert retrieval['evidence_persistence_detail']=={'scope':'returned_evidence_write_receipts','lexical':lexical,'rag':rag}


def test_full_receipts_actual_store_no_extra_lookup_or_write(tmp_path,monkeypatch):
    root,svc=_build(tmp_path)
    store=svc.evidence_store;calls=[];connects=[];old=store.put_many;orig_connect=store._connect
    def put_many(root,items,*,source_code):
        calls.append((source_code,len(items)))
        return old(root,items,source_code=source_code)
    def connect():
        connects.append(True);return orig_connect()
    monkeypatch.setattr(store,'put_many',put_many);monkeypatch.setattr(store,'_connect',connect)
    output=_run(root,svc)
    assert calls==[('indexed',1),('rag',1),('rag',1)] and len(connects)==3 and svc.rag.searches==1
    _assert_detail(output,'stored',_receipt('stored',1,1,1),_receipt('stored',2,2,2))
    ids=[row['evidence_id'] for row in output['evidence']]
    assert store.validate_source_provenance(ids,['indexed','rag','rag'],root=str(root))
    assert all(is_evidence_id(eid) for eid in ids)
    assert output['retrieval']['semantic']['freshness']['status']=='not_checked'


def test_silent_real_sqlite_rag_failure_preserves_successful_other_rows(tmp_path):
    root,svc=_build(tmp_path)
    store=svc.evidence_store
    with closing(sqlite3.connect(store.db_path)) as con:
        con.execute('''CREATE TRIGGER reject_one_rag BEFORE INSERT ON evidence_source_provenance
          WHEN NEW.source_code='rag' AND EXISTS (SELECT 1 FROM evidence WHERE id=NEW.evidence_id AND path='rag0.py')
          BEGIN SELECT RAISE(ABORT,'test only'); END''');con.commit()
    output=_run(root,svc)
    _assert_detail(output,'partial',_receipt('stored',1,1,1),_receipt('partial',2,2,1))
    by_path={row['path']:row['evidence_id'] for row in output['evidence']}
    assert by_path['rag0.py'].startswith('rag-') and is_evidence_id(by_path['rag1.py'])
    assert store.validate_source_provenance([by_path['lex.py'],by_path['rag1.py']],['indexed','rag'],root=str(root))
    assert 'RAG evidence persistence unavailable' in output['retrieval']['warnings']
    assert 'value = 0' in output['context'] and 'value = 1' in output['context']


def test_missing_range_and_backend_declared_id_not_counted_as_write_receipt(tmp_path):
    root,svc=_build(tmp_path,missing_range=True)
    output=_run(root,svc)
    _assert_detail(output,'partial',_receipt('stored',1,1,1),_receipt('partial',2,1,1))
    assert next(row for row in output['evidence'] if row['path']=='rag1.py')['evidence_id']=='E'+'a'*20
    assert svc.rag.searches==1


@pytest.mark.parametrize('bad_receipt',[{'unexpected':'mapping'},[{'evidence_id':'fake'}],[{'evidence_id':'E'+'b'*20}],[{'evidence_id':'E'+'b'*20,'source_verified':False,'path':'foreign.py'}]])
def test_malformed_rag_write_receipt_remains_context_not_durable_reference(tmp_path,monkeypatch,bad_receipt):
    root,svc=_build(tmp_path,rag_count=1)
    store=svc.evidence_store;old=store.put_many
    monkeypatch.setattr(store,'put_many',lambda root,rows,*,source_code: old(root,rows,source_code=source_code) if source_code=='indexed' else bad_receipt)
    output=_run(root,svc)
    _assert_detail(output,'partial',_receipt('stored',1,1,1),_receipt('unavailable',1,1,0))
    assert next(row for row in output['evidence'] if row['path']=='rag0.py')['evidence_id'].startswith('rag-')


@pytest.mark.parametrize('lexical,rag_count,store,aggregate,lexical_receipts,rag_receipts',[
    (False,0,True,'not_needed',_receipt('not_needed',0,0,0),_receipt('not_needed',0,0,0)),
    (True,0,True,'stored',_receipt('stored',1,1,1),_receipt('not_needed',0,0,0)),
    (False,1,True,'stored',_receipt('not_needed',0,0,0),_receipt('stored',1,1,1)),
    (True,1,False,'not_configured',_receipt('not_configured',1,0,0),_receipt('not_configured',1,0,0)),
    (False,0,False,'not_needed',_receipt('not_needed',0,0,0),_receipt('not_needed',0,0,0)),
])
def test_observed_denominator_empty_and_disabled_routes(tmp_path,lexical,rag_count,store,aggregate,lexical_receipts,rag_receipts):
    root,svc=_build(tmp_path,lexical=lexical,rag_count=rag_count,store=store)
    _assert_detail(_run(root,svc),aggregate,lexical_receipts,rag_receipts)
