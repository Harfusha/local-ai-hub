from __future__ import annotations

from contextlib import closing
import hashlib
import os

import pytest

from local_ai_hub.rag import RAGStore
from local_ai_hub.cache import stable_hash
from local_ai_hub.rag_structural_spans import STRUCTURAL_CONTEXT_PROTOCOL
from local_ai_hub.rag_structural_store import create_e5_structural_shadow_store
from local_ai_hub import embedding_contracts, reranker_contracts
from test_rag_structural_store import config, snapshot, E5, REV, DIGEST


class SyntheticTokenizer:
    def encode(self, text, *, text_pair=None, add_special_tokens=True, truncation=False):
        assert add_special_tokens and not truncation
        return [1] * (len(text) + len(text_pair or "") + 2)


class SyntheticEmbedding:
    def __init__(self, config):
        self.config = config
        self.inputs = []
        self.space = "1" * 64
        self.override = {}
        self.on_encode = None
        self.actual_max = 512

    def prepare_document_chunking(self):
        return {"success": True, "loaded": True, "model": E5, "max_seq_length": self.actual_max}

    def encode(self, texts, *, query, priority):
        assert query is False
        self.inputs.extend(texts)
        if self.on_encode:
            self.on_encode()
        return dict({"success": True, "model": E5, "backend": "openvino", "device": "NPU",
                     "embedding_space_id": self.space, "embedding_dimension": 384, "normalized": True,
                     "model_digest": DIGEST, "model_revision": REV, "degraded": False, "fallback": None,
                     "embeddings": [[1.0] + [0.0] * 383 for _ in texts]}, **self.override)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    legacy = RAGStore(config(tmp_path/"state", embedding="BAAI/bge-small-en-v1.5"))
    before = snapshot(tmp_path/"state")
    store = create_e5_structural_shadow_store(config(tmp_path/"state"))
    source = tmp_path/"source"
    source.mkdir()
    monkeypatch.setattr(embedding_contracts, "local_e5_tokenizer", SyntheticTokenizer)
    monkeypatch.setattr(reranker_contracts, "local_bge_reranker_tokenizer", SyntheticTokenizer)
    assert store.config["models"]["allow_hf_downloads"] is False
    assert store.config["openvino"]["cache_dir"] == str(store.db_path.parent / "openvino-cache")
    embed = SyntheticEmbedding(store.config)
    return source, store, embed, legacy, before


def rows(store, table, order="path,chunk_no"):
    with closing(store._connect()) as con:
        return con.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()


def test_manual_index_raw_context_cas_and_legacy_separation(setup):
    source, store, embed, legacy, before = setup
    raw = "def hello():\r\n    return 'příliš'\r\n".encode()
    for name in ("a.py", "b.py"):
        (source/name).write_bytes(raw)
        result = store.index_manual_file(source, name, embedding_model=embed)
        assert result["chunk_count"] > 0
    with closing(store._connect()) as con:
        for name in ("a.py", "b.py"):
            chunks = con.execute("SELECT text FROM chunks WHERE path=? ORDER BY chunk_no",(name,)).fetchall()
            assert "".join(row[0] for row in chunks).encode()==raw
            assert con.execute("SELECT text FROM chunk_fts WHERE path=? ORDER BY chunk_no",(name,)).fetchall()==chunks
            spans = con.execute("SELECT start_byte,end_byte,context,raw_sha256,retrieval_sha256 FROM rag_structural_spans WHERE path=? ORDER BY chunk_no",(name,)).fetchall()
            input_hashes = []
            for chunk, (start,end,context,digest,retrieval) in zip(chunks,spans):
                assert raw[start:end]==chunk[0].encode()
                assert hashlib.sha256(raw[start:end]).hexdigest()==digest
                assert hashlib.sha256((context+chunk[0]).encode()).hexdigest()==retrieval
                normalized = (context+chunk[0]).replace("\r\n","\n")
                assert normalized in embed.inputs
                input_hashes.append(hashlib.sha256(("passage: "+normalized).encode()).hexdigest())
            expected_hash = stable_hash({"protocol":STRUCTURAL_CONTEXT_PROTOCOL,"identity":store._storage_variant_identity,
                                         "path":name,"source_sha256":hashlib.sha256(raw).hexdigest(),
                                         "embedding_inputs":input_hashes})
            assert con.execute("SELECT content_hash FROM files WHERE path=?",(name,)).fetchone()[0]==expected_hash
        hashes=con.execute("SELECT content_hash FROM files ORDER BY path").fetchall()
        assert len(set(hashes))==2
        cas=con.execute("SELECT chunk_text FROM content_rag_chunks").fetchall()
        assert sorted(row[0] for row in cas)==sorted(embed.inputs)
        assert con.execute("SELECT count(*) FROM project_file_owners").fetchone()[0]==2
    assert snapshot(legacy.db_path.parent)==before
    assert store.indexing_ready is False and not hasattr(store,"search")


def test_update_and_failure_are_atomic(setup, monkeypatch):
    source,store,embed,_,_=setup
    path=source/"a.py"
    path.write_bytes(b"old\r\n")
    first=store.index_manual_file(source,"a.py",embedding_model=embed)
    tables=("chunks","rag_structural_spans","chunk_fts")
    old=[rows(store,t) for t in tables]
    path.write_bytes(b"new\r\n")
    insert=store._insert_chunk_fts_rows
    monkeypatch.setattr(store,"_insert_chunk_fts_rows",lambda *a: (_ for _ in ()).throw(RuntimeError("synthetic insert failure")))
    with pytest.raises(RuntimeError,match="synthetic insert failure"):
        store.index_manual_file(source,"a.py",embedding_model=embed)
    assert [rows(store,t) for t in tables]==old
    monkeypatch.setattr(store,"_insert_chunk_fts_rows",insert)
    second=store.index_manual_file(source,"a.py",embedding_model=embed)
    assert second["generation"]==first["generation"]+1
    assert rows(store,"chunks")[0][4]=="new\r\n"
    path.write_bytes(b"")
    third=store.index_manual_file(source,"a.py",embedding_model=embed)
    assert third["chunk_count"]==0 and third["generation"]==second["generation"]+1
    assert all(not rows(store,t) for t in tables)


def test_same_size_mtime_source_race_preserves_old_index(setup):
    source,store,embed,_,_=setup
    path=source/"a.py"
    path.write_bytes(b"old")
    store.index_manual_file(source,"a.py",embedding_model=embed)
    path.write_bytes(b"new")
    before=path.stat()
    def change():
        path.write_bytes(b"bad")
        os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))
    embed.on_encode=change
    with pytest.raises(RuntimeError,match="source changed"):
        store.index_manual_file(source,"a.py",embedding_model=embed)
    assert rows(store,"chunks")[0][4]=="old"


@pytest.mark.parametrize("override", [
    {"model_revision": "0"*40}, {"model_digest":"0"*64}, {"backend":"sentence-transformers"},
    {"device":"cpu"}, {"degraded":True}, {"embedding_dimension":768},
    {"normalized":False}, {"embeddings":[[0.0]*384]}, {"embedding_space_id":""},
])
def test_bad_observed_route_leaves_no_rows(setup,override):
    source,store,embed,_,_=setup
    (source/"a.py").write_bytes(b"content")
    embed.override=override
    with pytest.raises(RuntimeError):
        store.index_manual_file(source,"a.py",embedding_model=embed)
    assert not rows(store,"chunks") and not rows(store,"rag_structural_spans")


def test_reject_other_space_cap_path_and_legacy_encoder(setup):
    source,store,embed,legacy,_=setup
    (source/"a.py").write_bytes(b"original")
    store.index_manual_file(source,"a.py",embedding_model=embed)
    (source/"b.py").write_bytes(b"second")
    embed.space="2"*64
    with pytest.raises(RuntimeError,match="embedding space"):
        store.index_manual_file(source,"b.py",embedding_model=embed)
    embed.actual_max=128
    with pytest.raises(RuntimeError,match="input cap"):
        store.index_manual_file(source,"b.py",embedding_model=embed)
    with pytest.raises(ValueError):
        store.index_manual_file(source,"../outside",embedding_model=embed)
    with pytest.raises(ValueError,match="isolated shadow"):
        store.index_manual_file(source,"b.py",embedding_model=SyntheticEmbedding(legacy.config))
    assert {row[1] for row in rows(store,"chunks")}=={"a.py"}


def test_missing_tokenizer_and_invalid_utf8_fail_closed(setup,monkeypatch):
    source,store,embed,_,_=setup
    path=source/"a.py"
    path.write_bytes(b"\xff")
    with pytest.raises(ValueError,match="UTF-8"):
        store.index_manual_file(source,"a.py",embedding_model=embed)
    path.write_bytes(b"valid")
    monkeypatch.setattr(embedding_contracts,"local_e5_tokenizer",lambda: (_ for _ in ()).throw(RuntimeError("no local tokenizer")))
    with pytest.raises(RuntimeError,match="no local tokenizer"):
        store.index_manual_file(source,"a.py",embedding_model=embed)
    assert not embed.inputs and not rows(store,"chunks")


def test_external_native_cache_and_network_configuration_rejected(setup):
    source,store,embed,_,_=setup
    (source/"a.py").write_bytes(b"content")
    outside = {**store.config, "openvino": {"cache_dir": str(source/"foreign-cache")}}
    with pytest.raises(ValueError,match="isolated shadow"):
        store.index_manual_file(source,"a.py",embedding_model=SyntheticEmbedding(outside))
    online = {**store.config, "models": {**store.config["models"], "allow_hf_downloads": True}}
    with pytest.raises(ValueError,match="isolated shadow"):
        store.index_manual_file(source,"a.py",embedding_model=SyntheticEmbedding(online))
    assert not embed.inputs and not rows(store,"chunks")


def test_final_source_recheck_after_sql_writes_rolls_back(setup,monkeypatch):
    source,store,embed,_,_=setup
    path=source/"a.py"
    path.write_bytes(b"old")
    store.index_manual_file(source,"a.py",embedding_model=embed)
    path.write_bytes(b"new")
    original=store._insert_chunk_fts_rows
    def changes(con, batch):
        original(con,batch)
        path.write_bytes(b"bad")
    monkeypatch.setattr(store,"_insert_chunk_fts_rows",changes)
    with pytest.raises(RuntimeError,match="source changed"):
        store.index_manual_file(source,"a.py",embedding_model=embed)
    assert rows(store,"chunks")[0][4]=="old"
    assert rows(store,"chunk_fts")[0][3]=="old"
