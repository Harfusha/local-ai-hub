import json
from contextlib import closing

from local_ai_hub.rag import RAGStore


class _Embeddings:
    model = "semantic-only-test"
    backend = "test"
    device = "cpu"
    model_digest = "a" * 64
    space_id = f"space:{model_digest}"

    def __init__(self):
        self.available = True
        self.inputs = []
        self.options = []

    def embed(self, texts, **kwargs):
        self.inputs.append(list(texts))
        self.options.append(dict(kwargs))
        if not self.available:
            return {"success": False, "error": "offline"}
        return {
            "success": True, "embeddings": [[1.0, 0.0] for _ in texts],
            "embedding_space_id": self.space_id, "model": self.model,
            "backend": self.backend, "device": self.device,
            "model_digest": self.model_digest,
        }


def _synthetic_admitted_route(operation, language=None):
    return {
        "purpose": f"embedding_retrieval.{operation}.v1", "language": language or "en",
        "model": _Embeddings.model, "backend": _Embeddings.backend,
        "device": _Embeddings.device, "model_digest": _Embeddings.model_digest,
        "receipt_id": f"synthetic-{operation}-receipt",
        "host_fingerprint": "synthetic-host", "runtime_fingerprint": "synthetic-runtime",
        "artifact_attestation": {
            "artifact_digest": _Embeddings.model_digest,
            "pin_mode": "immutable_digest", "attestation_id": f"synthetic-{operation}-attestation",
        },
    }


def _store(tmp_path, monkeypatch):
    embeddings = _Embeddings()
    store = RAGStore({"server": {"state_dir": str(tmp_path)},
                      "models": {"embedding_dimension": 2}}, embeddings)
    # Isolate search behavior after admission; this is synthetic test evidence, not capability approval.
    monkeypatch.setattr(
        store, "_embedding_retrieval_route",
        lambda operation, *, language=None: _synthetic_admitted_route(operation, language),
    )
    root = tmp_path / "root"
    root.mkdir()
    (root / "binding.txt").write_text("", encoding="utf-8")
    assert store.index_paths_step(str(root), workspace="test", paths=["binding.txt"])["success"]
    document_route = _synthetic_admitted_route("document", "en")
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id) "
            "VALUES(?,?,?,?,?,?,?,?)",
            ("test", "doc.txt", 1, 7, "hash", "source", "en", store._document_route_id(document_route)),
        )
        con.execute("INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
                    ("test", "doc.txt", 0, "hash", "example", json.dumps([1.0, 0.0]), embeddings.space_id))
        con.commit()
    return store, embeddings


def test_semantic_only_does_not_query_lexical_backend(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch)
    def unexpected(*args, **kwargs):
        raise AssertionError("semantic-only search consulted FTS")
    monkeypatch.setattr(store, "_search_fts_candidates", unexpected)
    result = store.search("example", workspace="test", use_reranker=False, semantic_only=True)
    assert result["success"] and result["results"]
    assert result["hybrid"] is False


def test_semantic_query_uses_observed_vector_identity_without_quality_receipt(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_args, **_kwargs: None)

    result = store.search("example", workspace="test", use_reranker=False, semantic_only=True)

    assert result["success"] is True
    assert result["results"]
    assert result["results"][0]["path"] == "doc.txt"
    assert embeddings.inputs == [["example"]]
    assert "_embedding_operation" not in embeddings.options[-1]
    assert result.get("fallback") is None


def test_hybrid_query_uses_observed_vector_identity_without_quality_receipt(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_args, **_kwargs: None)

    result = store.search("example", workspace="test", use_reranker=False)

    assert result["success"] is True
    assert result["results"]
    assert result["results"][0]["path"] == "doc.txt"
    assert embeddings.inputs == [["example"]]
    assert result.get("fallback") is None


def test_semantic_query_with_different_observed_digest_never_reads_old_vectors(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_args, **_kwargs: None)
    embeddings.model_digest = "b" * 64
    reindex_requests = []
    monkeypatch.setattr(store, "_request_workspace_reindex", lambda *args: reindex_requests.append(args))

    result = store.search("example", workspace="test", use_reranker=False, semantic_only=True)

    assert result["success"] is False
    assert result["results"] == []
    assert result["fallback"] == "document_embedding_identity_mismatch"
    assert result["reindex_required"] is True
    assert reindex_requests == []


def test_semantic_query_without_matching_vector_identity_fails_closed(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *_args, **_kwargs: None)
    embeddings.model_digest = None

    result = store.search("example", workspace="test", use_reranker=False, semantic_only=True)

    assert result["success"] is False
    assert result["results"] == []
    assert result["fallback"] == "document_embedding_identity_mismatch"
    assert result["reindex_required"] is True


def test_semantic_only_does_not_mislabel_lexical_fallback(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    embeddings.available = False
    def unexpected(*args, **kwargs):
        raise AssertionError("semantic-only fallback consulted FTS")
    monkeypatch.setattr(store, "_search_fts_candidates", unexpected)
    result = store.search("example", workspace="test", use_reranker=False, semantic_only=True)
    assert result["success"] is False and result["results"] == []
    assert result["degraded"] and result["fallback"] == "embedding_backend"


def test_semantic_only_has_separate_cache_identity(tmp_path, monkeypatch):
    store, _ = _store(tmp_path, monkeypatch)
    hybrid = store.search("example", workspace="test", use_reranker=False)
    semantic = store.search("example", workspace="test", use_reranker=False, semantic_only=True)
    assert hybrid["success"] and semantic["success"]
    assert semantic["search_cache"]["hit"] is False


def test_semantic_only_recovers_after_embedding_outage(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    embeddings.available = False
    unavailable = store.search("example", workspace="test", use_reranker=False, semantic_only=True)
    embeddings.available = True
    recovered = store.search("example", workspace="test", use_reranker=False, semantic_only=True)
    assert unavailable["degraded"]
    assert recovered["success"] and recovered["results"]


def test_semantic_only_expands_english_install_intent_for_embedding(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    embeddings.inputs.clear()

    result = store.search(
        "Local AI Hub installation", workspace="test", use_reranker=False, semantic_only=True,
    )

    assert result["success"]
    assert embeddings.inputs == [["Local AI Hub installation setup bootstrap getting started"]]


def test_semantic_only_expands_czech_install_intent_for_embedding(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    embeddings.inputs.clear()

    result = store.search(
        "Jak nainstalovat Local AI Hub?", workspace="test", use_reranker=False, semantic_only=True,
    )

    assert result["success"]
    assert embeddings.inputs == [["Jak nainstalovat Local AI Hub install installation setup bootstrap getting started"]]


def test_semantic_only_preserves_exact_identifier_query(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    embeddings.inputs.clear()

    result = store.search(
        "repo_search", workspace="test", use_reranker=False, semantic_only=True,
    )

    assert result["success"]
    assert embeddings.inputs == [["repo_search"]]


def test_hybrid_search_keeps_original_embedding_query(tmp_path, monkeypatch):
    store, embeddings = _store(tmp_path, monkeypatch)
    embeddings.inputs.clear()

    result = store.search("Local AI Hub installation", workspace="test", use_reranker=False)

    assert result["success"]
    assert embeddings.inputs == [["Local AI Hub installation"]]
