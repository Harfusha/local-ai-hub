from __future__ import annotations

from contextlib import closing
import hashlib

import pytest

from local_ai_hub import embedding_contracts,reranker_contracts
from local_ai_hub.rag import RAGStore
from test_managed_structural_embedding_route import service,select
from test_rag_structural_index import SyntheticTokenizer
from test_rag_structural_store import snapshot


@pytest.fixture
def prepared(tmp_path,service,monkeypatch):
    from local_ai_hub.rag_structural_store import create_managed_e5_structural_store
    service.config["rag"]={"extensions":[".py",".txt"],"ignore_dirs":[],"max_file_bytes":2_000_000}
    legacy=RAGStore(service.config)
    with closing(legacy._connect()) as con:
        con.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",("old","old.py",0,"old","legacy","[1]","bge"))
        con.commit()
    legacy_hashes=snapshot(legacy.db_path.parent)
    owner=select(service)
    owner._active_cache_identity=None
    original=owner.encode
    def encode(texts,**kw):
        result=original(texts,**kw)
        owner._active_cache_identity="synthetic-observed"
        return result
    monkeypatch.setattr(owner,"encode",encode)
    monkeypatch.setattr(owner,"embedding_space_id",lambda: "a"*64 if owner._active_cache_identity else "cold")
    monkeypatch.setattr(embedding_contracts,"local_e5_tokenizer",SyntheticTokenizer)
    monkeypatch.setattr(reranker_contracts,"local_bge_reranker_tokenizer",SyntheticTokenizer)
    store=create_managed_e5_structural_store(service,embedding_model=owner)
    a=tmp_path/"a";b=tmp_path/"b"
    a.mkdir();b.mkdir()
    return a,b,store,service,owner,legacy,legacy_hashes


def update(store,root,path,**options):
    return store.index_paths_step(str(root),workspace=store.workspace_id(str(root)),paths=[path],**options)


def rows(store,root,table,order="path,chunk_no"):
    with closing(store._connect()) as con:
        return con.execute(f"SELECT * FROM {table} WHERE workspace=? ORDER BY {order}",(store.workspace_id(str(root)),)).fetchall()


def test_managed_raw_language_hash_and_cross_project_reuse(prepared):
    a,b,store,service,owner,legacy,legacy_hashes=prepared
    from local_ai_hub.rag_structural_store import StructuralE5ShadowStore
    raw="def hello():\r\n    return 'příliš'\r\n".encode()
    (a/"shared.py").write_bytes(raw)
    (b/"shared.py").write_bytes(raw)
    result=update(store,a,"shared.py",document_languages={"shared.py":"cs"})
    assert result["success"] and result["processed_source_sha256"]=={"shared.py":hashlib.sha256(raw).hexdigest()}
    chunks=rows(store,a,"chunks")
    assert "".join(row[4] for row in chunks).encode()==raw
    spans=rows(store,a,"rag_structural_spans")
    assert len(spans)==len(chunks)
    for chunk,span in zip(chunks,spans):
        assert chunk[4].encode()==raw[span[7]:span[8]]
        assert span[4]==hashlib.sha256(raw).hexdigest()
    files=rows(store,a,"files","path")
    assert files[0][5]==hashlib.sha1(raw,usedforsecurity=False).hexdigest() and files[0][6]=="cs"
    _,route=store._embedding_document_route("cs")
    assert files[0][7]==store._document_route_id(route)
    assert rows(store,a,"chunk_fts")[0][3]==chunks[0][4]
    with closing(store._connect()) as con:
        cas=con.execute("SELECT chunk_text FROM content_rag_chunks WHERE content_hash=? ORDER BY chunk_index",(files[0][4],)).fetchall()
    assert [row[0] for row in cas]==[(span[10]+chunk[4]).replace("\r\n","\n") for span,chunk in zip(spans,chunks)]
    assert store.indexed_paths(workspace=store.workspace_id(str(a)),paths=["shared.py"])=={"shared.py"}
    count=len(owner.calls)
    result=update(store,b,"shared.py",document_languages={"shared.py":"cs"})
    assert result["success"] and result["reused_chunks"]==len(chunks) and len(owner.calls)==count
    assert len(rows(store,b,"chunks"))==len(chunks)
    assert store.db_path.parent!=StructuralE5ShadowStore.shadow_directory(owner.config)
    assert snapshot(legacy.db_path.parent)==legacy_hashes


def test_changed_deleted_reopen_and_rollback_preserve_second_project(prepared,monkeypatch):
    a,b,store,service,owner,legacy,legacy_hashes=prepared
    from local_ai_hub.rag_structural_store import create_managed_e5_structural_store
    path=a/"a.py";path.write_bytes(b"old")
    (b/"b.py").write_bytes(b"other")
    assert update(store,a,"a.py")["success"] and update(store,b,"b.py")["success"]
    second_before=rows(store,b,"chunks")
    first_before=rows(store,a,"chunks")
    with closing(store._connect()) as con:
        generation=store._workspace_index_generation(con,store.workspace_id(str(a)))
    path.write_bytes(b"new")
    original=store._insert_chunk_fts_rows
    monkeypatch.setattr(store,"_insert_chunk_fts_rows",lambda *a: (_ for _ in ()).throw(RuntimeError("synthetic rollback")))
    result=update(store,a,"a.py")
    assert not result["success"] and rows(store,a,"chunks")==first_before
    with closing(store._connect()) as con:
        assert store._workspace_index_generation(con,store.workspace_id(str(a)))==generation
    monkeypatch.setattr(store,"_insert_chunk_fts_rows",original)
    reopened=create_managed_e5_structural_store(service,embedding_model=owner)
    assert reopened.db_path==store.db_path
    assert update(reopened,a,"a.py")["success"]
    assert rows(reopened,a,"chunks")[0][4]=="new"
    path.unlink()
    assert reopened.index_paths_step(str(a),workspace=store.workspace_id(str(a)),paths=[],deleted_paths=["a.py"])["success"]
    assert not rows(reopened,a,"chunks") and not rows(reopened,a,"rag_structural_spans") and not rows(reopened,a,"chunk_fts")
    assert rows(reopened,b,"chunks")==second_before and snapshot(legacy.db_path.parent)==legacy_hashes


def test_wrong_space_unsupported_source_and_final_source_race(prepared,monkeypatch):
    a,b,store,service,owner,legacy,_=prepared
    path=a/"a.py";path.write_bytes(b"old")
    assert update(store,a,"a.py")["success"]
    old=rows(store,a,"chunks")
    path.write_bytes(b"new")
    owner.override={"embedding_space_id":"c"*64}
    result=update(store,a,"a.py")
    assert not result["success"] and rows(store,a,"chunks")==old
    with closing(store._connect()) as con:
        assert store._stored_workspace_reindex_target(con,store.workspace_id(str(a))) is None
    owner.override={}
    path.write_bytes(b"\xff")
    result=update(store,a,"a.py")
    assert not result["success"] and result["error_code"]=="structural_source_unsupported"
    assert rows(store,a,"chunks")==old
    path.write_bytes(b"new")
    original=store._insert_chunk_fts_rows
    def mutate(con,batch):
        original(con,batch)
        path.write_bytes(b"bad")
    monkeypatch.setattr(store,"_insert_chunk_fts_rows",mutate)
    result=update(store,a,"a.py")
    assert not result["success"] and rows(store,a,"chunks")==old


def test_explicit_canonical_workspace_and_no_other_api(prepared):
    a,b,store,service,owner,legacy,_=prepared
    (a/"a.py").write_bytes(b"x")
    result=store.index_paths_step(str(a),workspace=store.workspace_id(str(b)),paths=["a.py"])
    assert not result["success"] and not owner.calls
    with pytest.raises(RuntimeError,match="not enabled"):
        store.index(str(a),workspace=store.workspace_id(str(a)))
    assert store.search("x",workspace=store.workspace_id(str(a)),semantic_only=True)["results"]==[]
    assert not store.indexing_ready


def test_empty_first_does_not_bind_unobserved_space_and_bad_cache_reembeds(prepared):
    a,b,store,service,owner,legacy,_=prepared
    path=a/"empty.txt";path.write_bytes(b"")
    result=update(store,a,"empty.txt")
    assert result["success"] and result["processed_source_sha256"]=={"empty.txt":hashlib.sha256(b"").hexdigest()}
    assert not owner.calls and not result["embedding_space_resolved"]
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con,store.workspace_id(str(a))) is None
    path.write_bytes(b"actual")
    assert update(store,a,"empty.txt")["success"]
    count=len(owner.calls)
    with closing(store._connect()) as con:
        con.execute("UPDATE chunks SET embedding=?", (bytes(384*4),))
        con.execute("UPDATE content_rag_chunks SET embedding_blob=?", (bytes(384*4),))
        con.commit()
    assert update(store,a,"empty.txt")["success"] and len(owner.calls)==count+1
    old=rows(store,a,"chunks")
    path.write_bytes(b"second")
    owner.override={"embeddings":[[0.0]*384]}
    result=update(store,a,"empty.txt")
    assert not result["success"] and result["error_code"]=="invalid_embedding_vector"
    assert rows(store,a,"chunks")==old


def test_line_ending_change_reuses_vector_but_updates_exact_raw_evidence(prepared):
    a,b,store,service,owner,legacy,_=prepared
    path=a/"a.py"
    path.write_bytes(b"def a():\r\n    return 1\r\n")
    assert update(store,a,"a.py")["success"]
    count=len(owner.calls)
    old=rows(store,a,"chunks")[0]
    path.write_bytes(b"def a():\n    return 1\n")
    result=update(store,a,"a.py")
    assert result["success"] and result["reused_chunks"]>0 and len(owner.calls)==count
    new=rows(store,a,"chunks")[0]
    assert old[3]==new[3] and old[4]!=new[4] and new[4].encode()==path.read_bytes()
    assert rows(store,a,"rag_structural_spans")[0][4]==hashlib.sha256(path.read_bytes()).hexdigest()


def test_legacy_incremental_and_full_cold_prepare_share_actual_route_gate(prepared,monkeypatch):
    from types import SimpleNamespace
    a,b,store,service,owner,legacy,_=prepared
    incumbent=service.embeddings
    legacy.services=service
    incumbent.override={"model_digest":"b"*64,"embedding_space_id":"b"*64}
    (a/"a.py").write_bytes(b"original")
    assert update(store,a,"a.py")["success"] and owner._model is not None
    prepared_calls=[]
    def prepare():
        assert owner._model is None  # The legacy load must enter the same handoff.
        prepared_calls.append(1)
        incumbent._model=SimpleNamespace(max_seq_length=512)
        incumbent._loaded_model_name=incumbent.model_name
        return {"success":True}
    monkeypatch.setattr(incumbent,"prepare_document_chunking",prepare,raising=False)
    (b/"b.py").write_bytes(b"legacy incremental")
    assert update(legacy,b,"b.py")["success"] and prepared_calls==[1]
    service.embed(["structural again"],_selected_embedder=owner)
    assert incumbent._model is None and owner._model is not None
    root=b/"full";root.mkdir();(root/"full.py").write_bytes(b"legacy full")
    result=legacy.index(str(root),workspace=legacy.workspace_id(str(root)))
    assert result["success"] and prepared_calls==[1,1]


def test_managed_policy_lookup_uses_canonical_state_not_index_namespace(prepared,monkeypatch):
    a,b,store,service,owner,legacy,_=prepared
    from local_ai_hub import project_config
    recorded=[]
    original=project_config.resolve_project_context
    def resolve(root,state_dir):
        recorded.append(state_dir)
        return original(root,state_dir)
    monkeypatch.setattr(project_config,"resolve_project_context",resolve)
    (a/"a.py").write_bytes(b"source")
    assert update(store,a,"a.py")["success"]
    assert recorded and all(value==service.config["server"]["state_dir"] for value in recorded)
    assert str(store.db_path.parent)!=service.config["server"]["state_dir"]


def test_expected_inventory_digest_rejects_stale_structural_bytes_before_owner(prepared):
    a,b,store,service,owner,legacy,legacy_hashes=prepared
    path=a/'expected.py';path.write_bytes(b'old')
    prior=hashlib.sha256(b'old').hexdigest();current=hashlib.sha256(b'new').hexdigest()
    path.write_bytes(b'new')
    calls=len(owner.calls)
    result=update(store,a,'expected.py',expected_source_sha256={'expected.py':prior})
    assert result['success'] and result['processed_paths']==[]
    assert result['inventory_stale_paths']==['expected.py'] and result['processed_source_sha256']=={}
    assert len(owner.calls)==calls and not rows(store,a,'chunks')
    result=update(store,a,'expected.py',expected_source_sha256={'expected.py':current})
    assert result['success'] and result['inventory_stale_paths']==[]
    assert result['processed_source_sha256']=={'expected.py':current}
    assert store.structural_source_receipts(str(a),workspace=store.workspace_id(str(a)),paths=['expected.py'])=={'expected.py':current}
    assert len(owner.calls)==calls+1 and snapshot(legacy.db_path.parent)==legacy_hashes
