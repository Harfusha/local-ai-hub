from __future__ import annotations

from contextlib import closing
import hashlib

import pytest

from local_ai_hub import embedding_contracts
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


@pytest.fixture
def prepared(tmp_path,monkeypatch):
    legacy = RAGStore(config(tmp_path/"state", embedding="BAAI/bge-small-en-v1.5"))
    legacy_hashes = snapshot(legacy.db_path.parent)
    cfg = config(tmp_path/"state")
    store = create_e5_structural_shadow_store(cfg)
    root = tmp_path/"source"
    root.mkdir()
    monkeypatch.setattr(embedding_contracts,"local_e5_tokenizer",RetrievalTokenizer)
    embed = QueryEmbedding(store.config)
    return root,store,embed,legacy,legacy_hashes


def put(root,store,embed,name,raw):
    (root/name).write_bytes(raw)
    return store.index_manual_file(root,name,embedding_model=embed)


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


def test_empty_index_skips_query_embedding(prepared):
    root,store,embed,_,_=prepared
    put(root,store,embed,"empty.txt",b"")
    result=store.search_manual_workspace(root,"text",embedding_model=embed)
    assert result["scored_chunks"]==0 and not result["query_embedding_verified"] and not embed.queries
