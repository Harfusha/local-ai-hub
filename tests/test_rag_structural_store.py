from __future__ import annotations

from contextlib import closing
import hashlib
import os
import sqlite3

import pytest

from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_storage import rag_index_fingerprint
from local_ai_hub.rag_structural_spans import STRUCTURAL_CONTEXT_PROTOCOL, build_structural_spans
from local_ai_hub.rag_structural_store import create_e5_structural_shadow_store, StructuralE5ShadowStore


E5 = "intfloat/multilingual-e5-small"
REV = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
DIGEST = "1a55775f53449dac10a2bcbc312469fac40b96d53198c407081a831f81c98477"


def config(path, **models):
    return {"server":{"state_dir":str(path)},"models":{
        "embedding":E5,"embedding_revision":REV,"embedding_digest":DIGEST,
        "embedding_backend":"openvino","embedding_device":"NPU","embedding_dimension":384,
        "embedding_normalized":True,**models}}


def snapshot(path):
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in path.iterdir()
            if p.is_file() and p.name.startswith(("rag.sqlite3","cache.sqlite"))}


def test_shadow_factory_keeps_legacy_store_exactly_unchanged(tmp_path):
    legacy_cfg=config(tmp_path,embedding="BAAI/bge-small-en-v1.5")
    legacy=RAGStore(legacy_cfg)
    with closing(legacy._connect()) as con:
        con.execute("INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",("ws","one.py",0,"hash","raw","[1]","bge"));con.commit()
    legacy.search_cache.set("same-query",{"legacy":True})
    before=snapshot(tmp_path)
    cfg=config(tmp_path)
    shadow=create_e5_structural_shadow_store(cfg)
    assert snapshot(tmp_path)==before and cfg["server"]["state_dir"]==str(tmp_path)
    assert legacy.index_fingerprint==rag_index_fingerprint(legacy_cfg)
    assert shadow.db_path!=legacy.db_path and shadow.db_path.parent.is_relative_to(tmp_path)
    assert shadow.index_fingerprint!=rag_index_fingerprint(cfg)
    assert shadow.search_cache.l2.path!=legacy.search_cache.l2.path
    assert shadow.search_cache.l2.namespace!=legacy.search_cache.l2.namespace
    assert shadow.search_cache.get("same-query") is None
    assert shadow.indexing_ready is False
    assert not hasattr(shadow,"search") and not hasattr(shadow,"index_project")
    assert not hasattr(shadow,"_request_workspace_reindex")
    with closing(legacy._connect()) as con:
        assert con.execute("SELECT text,embedding_space FROM chunks").fetchall()==[("raw","bge")]
        assert con.execute("SELECT 1 FROM sqlite_master WHERE name='rag_structural_spans'").fetchone() is None
    with closing(shadow._connect()) as con:
        assert con.execute("SELECT count(*) FROM chunks").fetchone()[0]==0
        assert con.execute("SELECT 1 FROM sqlite_master WHERE name='rag_structural_spans'").fetchone() is not None
        assert con.execute("SELECT value FROM rag_meta WHERE key='structural_shadow_identity'").fetchone()[0]==shadow.identity_json
    reopened=create_e5_structural_shadow_store(cfg)
    assert reopened.db_path==shadow.db_path and reopened.index_fingerprint==shadow.index_fingerprint


@pytest.mark.parametrize("override",[
    {"embedding":"BAAI/bge-small-en-v1.5"}, {"embedding_revision":"0"*40},
    {"embedding_digest":"0"*64}, {"embedding_digest":""}, {"embedding_backend":"auto"},
    {"embedding_device":"auto"}, {"embedding_dimension":768}, {"embedding_normalized":False},
])
def test_invalid_exact_route_fails_before_creating_shadow(tmp_path,override):
    state=tmp_path/"future";cfg=config(state,**override)
    with pytest.raises(ValueError,match="E5 structural shadow"):
        create_e5_structural_shadow_store(cfg)
    assert not state.exists()


@pytest.mark.parametrize("kind", ["symlink", "reparse"])
@pytest.mark.parametrize("entry", ["directory", "database"])
def test_shadow_rejects_link_metadata_without_native_privileges(tmp_path, monkeypatch, kind, entry):
    import stat
    from types import SimpleNamespace
    from local_ai_hub.rag_structural_store import _check_shadow_directory

    base = tmp_path.resolve()
    protocol = base / "rag-shadow" / STRUCTURAL_CONTEXT_PROTOCOL
    directory = protocol / "fixture"
    directory.mkdir(parents=True)
    database = directory / "rag.sqlite3"
    database.write_bytes(b"preserve")
    _check_shadow_directory(base, directory)
    target = protocol if entry == "directory" else database
    path_type = type(target)
    original_lstat = path_type.lstat
    observed = original_lstat(target)

    def linked_lstat(path):
        if path != target:
            return original_lstat(path)
        return SimpleNamespace(
            st_mode=stat.S_IFLNK | 0o777 if kind == "symlink" else observed.st_mode,
            st_file_attributes=0x400 if kind == "reparse" else 0,
            st_nlink=observed.st_nlink,
        )

    monkeypatch.setattr(path_type, "lstat", linked_lstat)
    with pytest.raises(RuntimeError, match="unsafe shadow directory|linked shadow artifact"):
        _check_shadow_directory(base, directory)
    assert database.read_bytes() == b"preserve"


def test_shadow_marker_mismatch_and_hardlink_fail_closed(tmp_path):
    cfg=config(tmp_path);shadow=create_e5_structural_shadow_store(cfg)
    with closing(shadow._connect()) as con:
        con.execute("UPDATE rag_meta SET value='foreign' WHERE key='structural_shadow_identity'");con.commit()
    before=shadow.db_path.read_bytes()
    with pytest.raises(RuntimeError,match="shadow identity"):
        create_e5_structural_shadow_store(cfg)
    assert shadow.db_path.read_bytes()==before
    legacy=RAGStore(config(tmp_path,embedding="BAAI/bge-small-en-v1.5"))
    other=config(tmp_path,embedding_device="GPU.0")
    path=StructuralE5ShadowStore.shadow_directory(other)
    path.mkdir(parents=True)
    os.link(legacy.db_path,path/"rag.sqlite3")
    original=legacy.db_path.read_bytes()
    with pytest.raises(RuntimeError,match="linked shadow artifact"):
        create_e5_structural_shadow_store(other)
    assert legacy.db_path.read_bytes()==original


def test_structural_metadata_is_bound_to_chunk_and_transaction(tmp_path):
    shadow=create_e5_structural_shadow_store(config(tmp_path))
    raw="def a():\r\n    return 'č'\r\n".encode("utf-8")
    spans=build_structural_spans("sample.py",raw,embedding_tokens=lambda t:len(t)+1,reranker_tokens=lambda t:len(t)+1)
    assert spans and b"".join(span.raw.encode("utf-8") for span in spans)==raw
    span=spans[0]
    params=("ws",span.path,0,STRUCTURAL_CONTEXT_PROTOCOL,span.source_sha256,span.start_char,span.end_char,
            span.start_byte,span.end_byte,span.raw_sha256,span.context,span.context_sha256,span.retrieval_sha256)
    sql="INSERT INTO rag_structural_spans VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)"
    with closing(shadow._connect()) as con:
        with pytest.raises(sqlite3.IntegrityError):con.execute(sql,params)
        con.rollback()
        con.execute("BEGIN IMMEDIATE")
        con.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",("ws",span.path,0,"synthetic",span.raw,"[1]","e5"))
        con.execute(sql,params)
        con.rollback()
        assert con.execute("SELECT count(*) FROM chunks").fetchone()[0]==0
        assert con.execute("SELECT count(*) FROM rag_structural_spans").fetchone()[0]==0
        con.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",("ws",span.path,0,"synthetic",span.raw,"[1]","e5"))
        invalid=list(params);invalid[5]="invalid"
        with pytest.raises(sqlite3.IntegrityError):con.execute(sql,invalid)
        con.execute(sql,params);con.commit()
        con.execute("DELETE FROM chunks WHERE workspace='ws'");con.commit()
        assert con.execute("SELECT count(*) FROM rag_structural_spans").fetchone()[0]==0


def test_normalized_route_alias_reopens_same_shadow_identity(tmp_path):
    first=create_e5_structural_shadow_store(config(tmp_path))
    alias=config(tmp_path,embedding_backend="OPENVINO",embedding_device="npu",embedding_digest="sha256:"+DIGEST)
    alias["cpu_retrieval"]={"embedding_max_seq_length":8192}
    reopened=create_e5_structural_shadow_store(alias)
    assert reopened.db_path==first.db_path and reopened.index_fingerprint==first.index_fingerprint
    assert reopened.identity_json==first.identity_json


def test_schema_initialization_failure_rolls_back_all_new_index_tables(tmp_path,monkeypatch):
    legacy=RAGStore(config(tmp_path,embedding="BAAI/bge-small-en-v1.5"))
    before=snapshot(tmp_path)
    cfg=config(tmp_path)
    original=StructuralE5ShadowStore._initialize_storage_variant_schema
    def fail(self,con):
        original(self,con)
        raise RuntimeError("synthetic schema failure")
    monkeypatch.setattr(StructuralE5ShadowStore,"_initialize_storage_variant_schema",fail)
    with pytest.raises(RuntimeError,match="synthetic schema failure"):
        create_e5_structural_shadow_store(cfg)
    path=StructuralE5ShadowStore.shadow_directory(cfg)/"rag.sqlite3"
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name IN ('chunks','rag_meta','rag_structural_spans')").fetchall()
    assert snapshot(tmp_path)==before and legacy.db_path.exists()



def test_cuda_precision_variant_does_not_reinterpret_existing_manual_or_openvino_space(tmp_path):
    from local_ai_hub.embedding_contracts import _E5_CUDA_PRECISION
    from local_ai_hub.rag_structural_store import _shadow_identity
    old=config(tmp_path,embedding_backend="sentence-transformers",embedding_device="cuda:0")
    scoped=config(tmp_path,embedding_backend="sentence-transformers",embedding_device="cuda:0",embedding_precision_contract=_E5_CUDA_PRECISION,allow_hf_downloads=False)
    scoped['cpu_retrieval']={'embedding_max_seq_length':512,'embedding_trust_remote_code':False}
    assert 'precision_contract' not in _shadow_identity(old) and 'precision_contract' not in _shadow_identity(config(tmp_path))
    assert _shadow_identity(scoped)['precision_contract']==_E5_CUDA_PRECISION
    assert StructuralE5ShadowStore.shadow_directory(old)!=StructuralE5ShadowStore.shadow_directory(scoped)
    scoped['models']['embedding_device']='cpu'
    with pytest.raises(ValueError,match="CUDA precision contract"):_shadow_identity(scoped)
