from __future__ import annotations
from contextlib import closing
import hashlib
import struct
import time

from local_ai_hub import reranker_contracts
from local_ai_hub.rag_structural_index import managed_chunk_hash, _sha
from local_ai_hub.rag_structural_spans import STRUCTURAL_CONTEXT_PROTOCOL
from test_managed_structural_index import prepared, update, rows, service
from test_rag_structural_store import snapshot


def test_managed_repository_search_requires_current_owned_source(prepared):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from local_ai_hub.services import LocalAIServices
    from local_ai_hub.service_repo_search import _rag_source_manifest

    root, _other, store, _svc, _owner, _legacy, _hashes = prepared
    source = root / "a.py"
    original = b"def work():\n    return True\n"
    source.write_bytes(original)
    assert update(store, root, "a.py")["success"]
    workspace = store.workspace_id(str(root))
    manifest = _rag_source_manifest(store, workspace, root.resolve(), ["a.py"])
    assert manifest["a.py"][:3] == (
        len(original), source.stat().st_mtime_ns, hashlib.sha1(original, usedforsecurity=False).hexdigest(),
    )
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"features": {"rag": True, "reranker": False}}
    service.rag = store
    service.scheduler = SimpleNamespace(auxiliary_foreground=lambda _deadline: nullcontext(True))
    current, current_meta = service._repo_rag_search(str(root), "work", 8)
    assert current_meta["success"] is True, current_meta
    assert current_meta["source_validation"]["complete"] is True, current_meta
    assert [row["path"] for row in current] == ["a.py"], current_meta
    assert current[0]["source_current_verified"] is True
    assert current[0]["source_sha256"] == hashlib.sha256(original).hexdigest()
    source.write_bytes(b"# new header\ndef work():\n    return True\n")
    stale, meta = service._repo_rag_search(str(root), "work", 8)
    assert stale == []
    assert meta.get("success") is not True


def test_managed_search_current_and_stale(prepared):
    a,b,store,svc,owner,legacy,legacy_hashes=prepared
    (a/'a.py').write_bytes('def work():\r\n    return "ž"\r\n'.encode())
    (b/'b.py').write_bytes(b'def other(): pass')
    assert update(store,a,'a.py')['success'] and update(store,b,'b.py')['success']
    second=rows(store,b,'chunks')
    result=store.search('different query',workspace=store.workspace_id(str(a)),use_reranker=False,semantic_only=True)
    assert result['success'], result
    assert result['results'][0]['source_current_verified'] and 'ž' in result['results'][0]['text']
    assert result['vector_scan_complete'] and result['vector_rows_scored']>=1
    assert owner.calls[-1]==(['different query'],True)
    again=store.search('different query',workspace=store.workspace_id(str(a)),use_reranker=False,semantic_only=True)
    assert again['success'] and again['search_cache']['hit'],again
    (a/'a.py').write_bytes(b'changed')
    stale=store.search('different query',workspace=store.workspace_id(str(a)),use_reranker=False,semantic_only=True)
    assert not stale['success'] and not stale['results'] and stale['error_code']=='structural_evidence_changed'
    assert rows(store,b,'chunks')==second and snapshot(legacy.db_path.parent)==legacy_hashes


def test_exact_keyset_hit_after_4096_and_occurrence_dedup(prepared,monkeypatch):
    a,b,store,svc,owner,legacy,legacy_hashes=prepared
    file=a/'all.py'; file.write_bytes(b'x\n')
    assert update(store,a,'all.py')['success']
    ws=store.workspace_id(str(a))
    f=rows(store,a,'files','path')[0]
    # Seed a large internally consistent synthetic publication, not 4097
    # separate native embedding calls. The actual managed keyset search runs.
    raw=b'x\n'*4097;file.write_bytes(raw)
    source_sha=_sha(raw);file_hash='f'*64;text='x\n';context='Context\n'
    chunk_hash=managed_chunk_hash(store._managed_structural_identity,'all.py',f[6],f[7],_sha(('passage: '+context+text).encode()))
    near=struct.pack('=384f',0.0,1.0,*([0.0]*382))
    far=struct.pack('=384f',1.0,0.0,*([0.0]*382))
    with closing(store._connect()) as con:
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('DELETE FROM chunks WHERE workspace=?',(ws,))
        con.execute('UPDATE files SET size=?,content_hash=?,source_hash=?,chunk_count=? WHERE workspace=?',
                    (len(raw),file_hash,hashlib.sha1(raw,usedforsecurity=False).hexdigest(),4097,ws))
        con.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?,?)',
                        [(ws,'all.py',i,chunk_hash,text,far if i>=4095 else near,'a'*64) for i in range(4097)])
        con.executemany('INSERT INTO rag_structural_spans VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        [(ws,'all.py',i,STRUCTURAL_CONTEXT_PROTOCOL,source_sha,i*2,(i+1)*2,i*2,(i+1)*2,
                          _sha(text.encode()),context,_sha(context.encode()),_sha((context+text).encode())) for i in range(4097)])
        con.executemany('INSERT INTO content_rag_chunks VALUES(?,?,?,?,?,?)',
                        [(file_hash,'a'*64,i,context+text,far if i>=4095 else near,0.0) for i in range(4097)])
        con.commit()
    import local_ai_hub.rag_retrieval as retrieval
    monkeypatch.setattr(retrieval,'_CENTROID_FILTER_ENABLED',True)
    monkeypatch.setattr(store,'_centroid_index_for_search',lambda *a,**k: (_ for _ in ()).throw(AssertionError('managed centroid disabled')))
    result=store.search('different query',workspace=ws,top_k=2,use_reranker=False,semantic_only=True)
    assert result['success'], result
    assert result['vector_rows_scored']==4097 and result['vector_scan_complete'] is True
    assert [r['chunk_no'] for r in result['results']]==[4095,4096]
    assert result['results'][0]['content_hash']==result['results'][1]['content_hash']
    assert result['results'][1]['start_byte']==8192
    import local_ai_hub.rag_structural_retrieval as raw_retrieval
    reads=[]
    read_original=raw_retrieval._read_source
    def counted_read(root,path):
        reads.append(path)
        return read_original(root,path)
    monkeypatch.setattr(raw_retrieval,'_read_source',counted_read)
    large=store.search('different query',workspace=ws,top_k=200,use_reranker=True,semantic_only=True)
    assert large['success'] and large['degraded'] and large['fallback']=='reranker_window_budget',large
    assert not large['reranked'] and large['vector_scan_complete'] and large['vector_rows_scored']==4097
    assert len(large['results'])==200 and [row['chunk_no'] for row in large['results'][:2]]==[4095,4096]
    assert len(reads)==1
    exact=store.search('different query',workspace=ws,top_k=200,use_reranker=False,semantic_only=True)
    assert exact['success'] and not exact['degraded'] and [row['chunk_no'] for row in exact['results']]==[row['chunk_no'] for row in large['results']]
    assert len(reads)==2
    too_large=store.search('different query',workspace=ws,top_k=201,use_reranker=False,semantic_only=True)
    assert not too_large['success'] and too_large['operation_not_started']
    assert snapshot(legacy.db_path.parent)==legacy_hashes
    import threading
    event=threading.Event()
    original=retrieval._fine_cosine_scores
    def cancel_after_batch(*args):
        scores=original(*args)
        event.set()
        return scores
    monkeypatch.setattr(retrieval,'_fine_cosine_scores',cancel_after_batch)
    cancelled=store.search('another query',workspace=ws,semantic_only=True,use_reranker=False,cancel_event=event)
    assert not cancelled['success'] and not cancelled['results'] and cancelled['cancelled']
    expired=store.search('new query',workspace=ws,semantic_only=True,use_reranker=False,deadline=time.perf_counter()-1)
    assert not expired['success'] and not expired['results']


def test_wrong_space_no_reindex_and_raw_lexical_fallback(prepared,monkeypatch):
    a,b,store,svc,owner,legacy,_=prepared
    (a/'a.py').write_bytes(b'def work(): return 42')
    assert update(store,a,'a.py')['success']
    ws=store.workspace_id(str(a))
    owner.override={'embedding_space_id':'c'*64}
    monkeypatch.setattr(store,'_request_workspace_reindex',lambda *a: (_ for _ in ()).throw(AssertionError('never auto-reindex')))
    miss=store.search('work',workspace=ws,semantic_only=True,use_reranker=False)
    assert not miss['success'] and not miss['results'] and miss['reindex_required'],miss
    fallback=store.search('work',workspace=ws,use_reranker=False)
    assert fallback['success'] and fallback['degraded'] and fallback['retrieval_mode']=='lexical_fallback',fallback
    assert fallback['results'][0]['source_current_verified']
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con,ws)=='a'*64
        assert store._stored_workspace_reindex_target(con,ws) is None


def test_context_only_rerank_never_claims_raw_window(prepared,monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.rag_structural_store import create_managed_e5_structural_store
    a,b,store,svc,owner,legacy,_=prepared
    (a/'a.py').write_bytes(b'def work(): return 42')
    assert update(store,a,'a.py')['success']
    rr=SimpleNamespace(config={'models':{'reranker':reranker_contracts.BGE_RERANKER,
                       'reranker_revision':reranker_contracts.BGE_REVISION,
                       'reranker_backend':'openvino','reranker_device':'NPU.0'}},
                       model_name=reranker_contracts.BGE_RERANKER,max_length=512,backend='openvino',device='NPU.0')
    reopened=create_managed_e5_structural_store(svc,embedding_model=owner,reranker=rr)
    def rerank(model,query,docs,**options):
        assert model is rr and options['allow_cpu_fallback'] is False
        assert docs[0]!='def work(): return 42' and query=='different  query'
        return {'success':True,'model':rr.model_name,'backend':'openvino','device':'NPU.0',
                'results':[{'index':0,'score':.9,'rerank_window':{'start_char':0,'end_char':1,
                           'coordinate_space':'stored_candidate_text','protocol':reranker_contracts.WINDOW_PROTOCOL}}]}
    monkeypatch.setattr(reranker_contracts,'windowed_rerank',rerank)
    result=reopened.search('different  query',workspace=store.workspace_id(str(a)),semantic_only=True)
    assert result['success'] and result['reranked'],result
    hit=result['results'][0]
    assert hit['rerank_context_only'] and hit['rerank_window'] is None and hit['text']=='def work(): return 42'

def test_question_variant_policy_preserves_code_and_raw():
    from local_ai_hub.rag_structural_retrieval import managed_question_variant

    for raw, language in (("Jaký je limit výpůjček při poruše čteček?", "cs"),
                          ("What does a library allow?", "en"), ("What is the question?", None),
                          ("Jaký je limit výpůjček při poruše čteček?", None),
                          ("What is the question?", " EN ")):
        assert managed_question_variant(raw, language) == raw[:-1]
    for raw, lang in (("What does x?.method do?", "en"), ("How does SELECT ? work?", "en"),
                      ("What is the C# nullable type?", "en"), ("Is bool? valid?", "en"),
                      ("How does Rust ? work?", "en"), ("What is x??", "en"),
                      ("What is /api/path?", "en"), ("Jaký je regex a?b?", "cs"),
                      ("foo?", "en"), ("is a?", "en"), ("A method does work?", None),
                      ("What does x?.method do?", None), ("What is x??", None),
                      ("What is the question?!", "en"), ("What is the question?", "de"),
                      ("What is the question?", "en-US"), ("Jaký je limit výpůjček?", "cs-CZ"),
                      ("What is the question?", "cs")):
        assert managed_question_variant(raw, lang) is None


def test_managed_question_fusion_same_batch_cache_rank_and_fallback(prepared, monkeypatch):
    import sys
    from local_ai_hub.rag_structural_retrieval import SEMANTIC_VARIANT_PROTOCOL

    a,b,store,svc,owner,legacy,legacy_hashes=prepared
    original_encode=owner.encode
    def vec(x,y):
        return [x,y]+[0.0]*382
    def encode(texts,*,query=False,**kw):
        result=original_encode(texts,query=query,**kw)
        result["embeddings"]=[(vec(.8,.6) if text.endswith("?") else vec(0,1))
                              if query else (vec(1,0) if "alpha witness" in text else vec(0,1))
                              for text in texts]
        return result
    monkeypatch.setattr(owner,"encode",encode)
    (a/"a.py").write_text("# alpha witness",encoding="utf-8")
    (a/"b.py").write_text("# beta witness",encoding="utf-8")
    assert update(store,a,"a.py")["success"] and update(store,a,"b.py")["success"]
    ws=store.workspace_id(str(a))
    raw="What does a library allow?"
    store._managed_question_variants_override=False
    default=store.search(raw,workspace=ws,semantic_only=True,use_reranker=False,language="en",top_k=1)
    assert default["success"] and default["results"][0]["path"]=="a.py",default
    assert owner.calls[-1]==([raw],True)
    assert "semantic_variant_protocol" not in default

    del store._managed_question_variants_override
    fused=store.search(raw,workspace=ws,semantic_only=True,use_reranker=False,language="en",top_k=1)
    assert fused["success"] and fused["results"][0]["path"]=="b.py",fused
    assert fused["vector_rows_scored"]==2 and fused["vector_scan_complete"] and len(fused["results"])==1
    assert fused["semantic_variant_protocol"]==SEMANTIC_VARIANT_PROTOCOL and fused["semantic_query_variant_count"]==2
    assert not fused["search_cache"]["hit"] and owner.calls[-1]==([raw,raw[:-1]],True)
    before=len(owner.calls)
    cached=store.search(raw,workspace=ws,semantic_only=True,use_reranker=False,language="en",top_k=1)
    assert cached["search_cache"]["hit"] and len(owner.calls)==before
    # Code requests remain exactly one raw vector even in the experiment.
    code="What does x?.method do?"
    result=store.search(code,workspace=ws,semantic_only=True,use_reranker=False,language="en",top_k=1)
    assert result["success"] and owner.calls[-1]==([code],True) and "semantic_variant_protocol" not in result
    # The pure Python fallback visits the same rows and yields the same fused ranking.
    monkeypatch.setitem(sys.modules,"numpy",None)
    raw2="What else can a library allow?"
    fallback=store.search(raw2,workspace=ws,semantic_only=True,use_reranker=False,language="en",top_k=1)
    assert fallback["success"] and fallback["results"][0]["path"]==fused["results"][0]["path"],fallback
    assert fallback["vector_rows_scored"]==fused["vector_rows_scored"] and owner.calls[-1]==([raw2,raw2[:-1]],True)
    assert abs(fallback["results"][0]["embedding_score"]-fused["results"][0]["embedding_score"])<1e-6
    assert snapshot(legacy.db_path.parent)==legacy_hashes


def test_managed_question_fusion_rejects_bad_second_vector(prepared,monkeypatch):
    a,b,store,svc,owner,legacy,_=prepared
    (a/"a.py").write_text("# one source",encoding="utf-8")
    assert update(store,a,"a.py")["success"]
    ws=store.workspace_id(str(a))
    original=owner.encode
    def broken(texts,*,query=False,**kw):
        result=original(texts,query=query,**kw)
        if query and len(texts)==2:
            result["embeddings"][1]=[0.0]*384
        return result
    monkeypatch.setattr(owner,"encode",broken)
    result=store.search("What does this source do?",workspace=ws,language="en",use_reranker=False)
    assert result["success"] is False and not result["results"],result
    assert result["error_code"] in {"invalid_structural_query_variants","embedding_route_identity_mismatch"}

def test_managed_fusion_keeps_raw_rerank_and_sixteen_candidate_budget(prepared,monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.rag_structural_store import create_managed_e5_structural_store
    a,b,store,svc,owner,legacy,_=prepared
    for i in range(20):
        (a/f"file_{i}.py").write_text(f"# witness {i}", encoding="utf-8")
    ws=store.workspace_id(str(a))
    assert store.index_paths_step(str(a),workspace=ws,paths=[f"file_{i}.py" for i in range(20)])["success"]
    rr=SimpleNamespace(config={"models":{"reranker":reranker_contracts.BGE_RERANKER,
                       "reranker_revision":reranker_contracts.BGE_REVISION,
                       "reranker_backend":"openvino","reranker_device":"NPU.0"}},
                       model_name=reranker_contracts.BGE_RERANKER,max_length=512,backend="openvino",device="NPU.0")
    reopened=create_managed_e5_structural_store(svc,embedding_model=owner,reranker=rr)
    raw="What does a library allow?"
    seen=[]
    def rerank(model,query,docs,**options):
        assert query==raw and len(docs)==16 and options["allow_cpu_fallback"] is False
        seen.append((query,len(docs)))
        return {"success":True,"model":rr.model_name,"backend":"openvino","device":"NPU.0",
                "results":[{"index":i,"score":1-i/10,"rerank_window":{"start_char":0,"end_char":1,
                           "coordinate_space":"stored_candidate_text","protocol":reranker_contracts.WINDOW_PROTOCOL}}
                           for i in range(8)]}
    monkeypatch.setattr(reranker_contracts,"windowed_rerank",rerank)
    result=reopened.search(raw,workspace=ws,language="en",semantic_only=True)
    assert result["success"] and result["reranked"] and len(result["results"])==8,result
    assert result["vector_rows_scored"]==20 and seen==[(raw,16)]
    assert owner.calls[-1]==([raw,raw[:-1]],True)

def test_managed_default_repository_and_tool_callers_without_language(prepared,monkeypatch):
    import threading
    from local_ai_hub.scheduler import AffinityScheduler
    from local_ai_hub.service_repo_search import _repo_rag_search
    from local_ai_hub.tool_agent import ToolAwareLocalAgent

    a,b,store,svc,owner,legacy,_=prepared
    (a/"a.py").write_text("# when both barcode readers fail allow six loans",encoding="utf-8")
    assert update(store,a,"a.py")["success"]
    ws=store.workspace_id(str(a))
    from contextlib import nullcontext
    from types import SimpleNamespace
    svc.rag=store
    monkeypatch.setattr(svc,"scheduler",SimpleNamespace(
        auxiliary_foreground=lambda _deadline: nullcontext(True)),raising=False)
    svc.config["features"]["reranker"]=False
    # The deliberately bare services fixture does not construct an app
    # scheduler. Exercise the real foreground admission context with a
    # synthetic local condition, never a worker or serving model.
    scheduler=AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond=threading.Condition()
    scheduler._auxiliary_foreground_count=0
    scheduler._foreground_generation=0
    scheduler._foreground_preempt_hook=None
    scheduler._foreground_preempting=False
    scheduler._background_gpu_lease=True
    scheduler._last_foreground_activity=0.
    monkeypatch.setattr(svc,"scheduler",scheduler,raising=False)
    actual_calls=[]
    original=svc.embed
    def observed(texts,*,query=False,**kw):
        if query:
            actual_calls.append((list(texts),kw.get("language")))
        return original(texts,query=query,**kw)
    monkeypatch.setattr(svc,"embed",observed)
    raw="Jaký je limit výpůjček při poruše čteček?"
    blocked,blocked_meta=_repo_rag_search(svc,str(a),raw,1)
    assert blocked==[] and blocked_meta["success"] is False
    assert blocked_meta["error_code"]=="gpu_preemption_unconfirmed" and blocked_meta["operation_not_started"] is True
    assert not actual_calls and scheduler._background_gpu_lease is True
    assert scheduler._auxiliary_foreground_count==0 and scheduler._foreground_generation==1

    scheduler._background_gpu_lease=False
    rows,meta=_repo_rag_search(svc,str(a),raw,1)
    assert meta["success"] and rows and rows[0]["path"]=="a.py",(rows,meta)
    assert actual_calls[-1]==([raw,raw[:-1]],None)
    assert scheduler._auxiliary_foreground_count==0 and scheduler._foreground_generation==2
    agent=ToolAwareLocalAgent.__new__(ToolAwareLocalAgent)
    agent.rag=store;agent.deterministic=None
    raw="What does the branch allow?"
    result=agent._execute_tool("rag_search",{"query":raw,"top_k":1},str(a),ws)
    assert result["success"] and result["progressive_disclosure"],result
    assert result["semantic_query_variant_count"]==2
    assert actual_calls[-1]==([raw,raw[:-1]],None)
    # Technical syntax and explicit unsupported languages stay single/raw.
    technical="What does x?.method do?"
    result=agent._execute_tool("rag_search",{"query":technical,"top_k":1},str(a),ws)
    assert result["success"] and "semantic_query_variant_count" not in result
    assert actual_calls[-1]==([technical],None)
    explicit="What is the loan limit?"
    result=store.search(explicit,workspace=ws,language="en-US",use_reranker=False)
    assert result["success"] and "semantic_query_variant_count" not in result
    assert actual_calls[-1]==([explicit],"en-US")


def test_legacy_question_search_preserves_prior_single_input(tmp_path,monkeypatch):
    from test_rag_hybrid import _store

    monkeypatch.setattr("local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _cfg,*,operation,language=None,**kw: {"operation":operation,"language":language,
             "model":"test-embedding-model","backend":"test-backend","device":"cpu","model_digest":"a"*64})
    store=_store(tmp_path)
    root=tmp_path/"project";root.mkdir()
    (root/"a.py").write_text("# existing legacy retrieval",encoding="utf-8")
    ws=store.workspace_id(str(root))
    assert store.index_paths_step(str(root),workspace=ws,paths=["a.py"])["success"]
    result=store.search("What does this source do?",workspace=ws,use_reranker=False)
    assert result["success"] and "semantic_query_variant_count" not in result
    assert store.services.calls[-1]==["What does this source do"] and store.services.languages[-1] is None
