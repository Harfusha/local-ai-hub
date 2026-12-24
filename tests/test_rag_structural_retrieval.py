from __future__ import annotations

from contextlib import closing
import hashlib

import pytest

from local_ai_hub import embedding_contracts, reranker_contracts
from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_structural_store import create_e5_structural_shadow_store
from test_rag_structural_index import SyntheticEmbedding, SyntheticTokenizer
from test_rag_structural_store import config, snapshot


class RetrievalTokenizer(SyntheticTokenizer):
    def __call__(self, text, **kwargs):
        return {"offset_mapping": [(i,i+1) for i in range(len(text))]}


class QueryEmbedding(SyntheticEmbedding):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.queries = []

    def encode(self, texts, *, query, priority):
        if query:
            self.queries.extend(texts)
        return super().encode(texts, query=False, priority=priority)


class SyntheticReranker:
    def __init__(self, cfg, on_rank=None):
        self.config = cfg
        self.model_name = reranker_contracts.BGE_RERANKER
        self.max_length = 512
        self.inputs = []
        self.on_rank = on_rank

    def rag_window_tokenizer(self):
        return RetrievalTokenizer()

    def rag_window_identity_matches(self):
        return True

    def rerank(self, query, documents, **options):
        assert options["top_k"] is None and options["allow_cpu_fallback"] is False
        self.inputs.extend(documents)
        if self.on_rank:
            self.on_rank()
        return {"success":True,"model": self.model_name,"backend":"openvino","device":"NPU",
                "results":[{"index":i,"score":1/(i+1)} for i in range(len(documents))]}


@pytest.fixture
def prepared(tmp_path,monkeypatch):
    legacy = RAGStore(config(tmp_path/"state", embedding="BAAI/bge-small-en-v1.5"))
    legacy_hashes = snapshot(legacy.db_path.parent)
    cfg = config(tmp_path/"state",
                 reranker=reranker_contracts.BGE_RERANKER,
                 reranker_revision=reranker_contracts.BGE_REVISION,
                 reranker_backend="openvino",reranker_device="NPU")
    store = create_e5_structural_shadow_store(cfg)
    root = tmp_path/"source"
    root.mkdir()
    monkeypatch.setattr(embedding_contracts,"local_e5_tokenizer",RetrievalTokenizer)
    monkeypatch.setattr(reranker_contracts,"local_bge_reranker_tokenizer",RetrievalTokenizer)
    embed = QueryEmbedding(store.config)
    return root,store,embed,legacy,legacy_hashes


def put(root,store,embed,name,raw):
    (root/name).write_bytes(raw)
    return store.index_manual_file(root,name,embedding_model=embed)


def test_semantic_and_stock_rerank_returns_raw_source_only(prepared):
    root,store,embed,legacy,legacy_hashes=prepared
    raw="def hello():\r\n    return 'příliš'\r\n".encode()
    put(root,store,embed,"a.py",raw)
    put(root,store,embed,"b.py",b"other")
    rr=SyntheticReranker(store.config)
    result=store.search_manual_workspace(root,"hello\r\nworld",embedding_model=embed,reranker=rr,top_k=2)
    assert embed.queries==["hello\nworld"]
    assert result["generation"]==2 and result["scored_chunks"]>=2 and result["coverage"]=="recorded_manual_shadow"
    assert result["reranked"] is True and result["whole_source_current_verified"] is False
    a=next(row for row in result["results"] if row["path"]=="a.py")
    assert a["text"].encode()==raw[a["start_byte"]:a["end_byte"]]
    assert hashlib.sha256(raw).hexdigest()==a["source_sha256"]
    assert a["source_current_verified"] is True
    assert "File: a.py" not in a["text"] and "context" not in a
    assert any("File: a.py" in doc for doc in rr.inputs)
    window=a["rerank_window"]
    assert window["text"].encode()==raw[window["start_byte"]:window["end_byte"]]
    assert window["coordinate_space"]=="original_source"
    assert snapshot(legacy.db_path.parent)==legacy_hashes and store.indexing_ready is False


def test_context_only_window_never_fabricates_raw_excerpt(prepared):
    root,store,embed,_,_=prepared
    name="a"+"x"*89+".txt"
    put(root,store,embed,name,b"actual source")
    rr=SyntheticReranker(store.config)
    result=store.search_manual_workspace(root,"q"*430,embedding_model=embed,reranker=rr)
    row=result["results"][0]
    assert row["text"]=="actual source"
    assert row["rerank_context_only"] is True and row["rerank_window"] is None
    assert len(rr.inputs)>1 and "actual source" not in rr.inputs[0]


@pytest.mark.parametrize("sql",[
    "UPDATE rag_structural_spans SET context='invented'",
    "UPDATE rag_structural_spans SET start_byte=1",
    "DELETE FROM rag_structural_spans",
    "UPDATE content_rag_chunks SET chunk_text='different'",
    "UPDATE files SET source_hash='bad'",
    "UPDATE chunks SET embedding_space='foreign'",
    "DELETE FROM project_file_owners",
])
def test_invalid_recorded_evidence_fails_before_query(prepared,sql):
    root,store,embed,_,_=prepared
    put(root,store,embed,"a.py",b"original")
    with closing(store._connect()) as con:
        con.execute(sql);con.commit()
    with pytest.raises(RuntimeError,match="shadow"):
        store.search_manual_workspace(root,"test",embedding_model=embed)
    assert not embed.queries


def test_wrong_query_space_long_query_and_bound(prepared,monkeypatch):
    root,store,embed,_,_=prepared
    put(root,store,embed,"a.py",b"original")
    put(root,store,embed,"b.py",b"other")
    with pytest.raises(ValueError,match="token"):
        store.search_manual_workspace(root,"x"*512,embedding_model=embed)
    assert not embed.queries
    from local_ai_hub import rag_structural_retrieval as retrieval
    monkeypatch.setattr(retrieval,"_MAX_ROWS",1)
    with pytest.raises(RuntimeError,match="bounded"):
        store.search_manual_workspace(root,"test",embedding_model=embed)
    assert not embed.queries
    monkeypatch.setattr(retrieval,"_MAX_ROWS",4096)
    embed.space="2"*64
    with pytest.raises(RuntimeError,match="embedding space"):
        store.search_manual_workspace(root,"test",embedding_model=embed)


def test_selected_current_source_only_and_generation_races(prepared,monkeypatch):
    root,store,embed,_,_=prepared
    put(root,store,embed,"a.py",b"original")
    put(root,store,embed,"b.py",b"other")
    from local_ai_hub import rag_structural_retrieval as retrieval
    reads=[]
    original=retrieval._read_source
    def witness(root,path):
        reads.append(path.name)
        return original(root,path)
    monkeypatch.setattr(retrieval,"_read_source",witness)
    result=store.search_manual_workspace(root,"test",embedding_model=embed,top_k=1)
    assert reads==["a.py"] and result["results"][0]["path"]=="a.py"
    rr=SyntheticReranker(store.config,lambda:(root/"a.py").write_bytes(b"changed"))
    with pytest.raises(RuntimeError,match="source changed"):
        store.search_manual_workspace(root,"test",embedding_model=embed,reranker=rr,top_k=1)
    (root/"a.py").write_bytes(b"original")
    rr=SyntheticReranker(store.config,lambda:put(root,store,embed,"c.py",b"unrelated new source"))
    with pytest.raises(RuntimeError,match="publication changed"):
        store.search_manual_workspace(root,"test",embedding_model=embed,reranker=rr,top_k=1)


def test_partial_unicode_window_maps_to_original_byte_and_char_offsets(prepared):
    root,store,embed,_,_=prepared
    raw=("ž"*75+"\r\n"+"é"*35).encode()
    put(root,store,embed,"unicode.txt",raw)
    class LastWins(SyntheticReranker):
        def rerank(self, query, documents, **options):
            result=super().rerank(query,documents,**options)
            for item in result["results"]:
                item["score"]=item["index"]
            return result
    rr=LastWins(store.config)
    result=store.search_manual_workspace(root,"q"*400,embedding_model=embed,reranker=rr)
    row=result["results"][0]
    window=row["rerank_window"]
    assert len(rr.inputs)>1 and window["start_char"]>row["start_char"]
    assert window["text"]==raw.decode()[window["start_char"]:window["end_char"]]
    assert window["text"].encode()==raw[window["start_byte"]:window["end_byte"]]
    assert window["start_byte"]>window["start_char"]


def test_empty_index_and_reranker_actual_route_mismatch(prepared):
    root,store,embed,_,_=prepared
    put(root,store,embed,"empty.txt",b"")
    result=store.search_manual_workspace(root,"text",embedding_model=embed)
    assert result["scored_chunks"]==0 and not result["query_embedding_verified"] and not embed.queries
    put(root,store,embed,"a.py",b"content")
    class WrongDevice(SyntheticReranker):
        def rerank(self,query,documents,**options):
            result=super().rerank(query,documents,**options)
            result["device"]="cpu"
            return result
    with pytest.raises(RuntimeError,match="observed route differs"):
        store.search_manual_workspace(root,"text",embedding_model=embed,reranker=WrongDevice(store.config))
