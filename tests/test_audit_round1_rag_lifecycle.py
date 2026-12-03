from __future__ import annotations

import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from local_ai_hub.services import LocalAIServices
from local_ai_hub.rag import RAGStore


def test_embedding_space_mismatch_yields_reindex_required_without_blocking(tmp_path):
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})
    store.services = MagicMock()
    store.services.space_id = "new_embedding_space_v2"
    store._embedding_retrieval_route = lambda operation, *, language=None: {
        "purpose": "embedding_retrieval.query.v1", "model": "test-embedding",
        "model_digest": "a" * 64, "backend": "sentence-transformers", "device": "cpu",
        "language": language, "receipt_id": "test-only-route", "host_fingerprint": "h" * 64,
        "runtime_fingerprint": "r" * 64,
    } if operation == "query" and language == "en" else None
    workspace = "known-stale-space"

    with closing(store._connect()) as con:
        store._store_workspace_embedding_space(con, workspace, "old_embedding_space_v1")
        con.commit()

    res = store._search_uncached("test query", workspace, top_k=2, semantic_only=True, embedding_language="en")
    assert res.get("success") is True
    assert res.get("degraded") is True
    assert res.get("fallback") == "embedding_space_mismatch"
    assert res.get("reindex_required") is True


def test_hybrid_search_falls_back_cleanly_on_rag_mismatch(tmp_path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    (repo_dir / "guide.md").write_text("installation guide content\n", encoding="utf-8")

    mock_repo_tools = MagicMock()
    mock_repo_tools.search.return_value = {
        "success": True,
        "results": [{"path": "guide.md", "text": "installation guide content"}],
        "total_matches": 1,
        "count_exact": True,
        "has_more": False,
    }

    services = LocalAIServices(
        config={"server": {"state_dir": str(tmp_path / "state")}, "features": {"rag": True}},
        runtime=MagicMock(),
        scheduler=MagicMock(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=mock_repo_tools,
        repo_state=MagicMock(),
    )

    # Simulate RAG returning embedding_space_mismatch
    services._repo_rag_search = MagicMock(return_value=([], {
        "success": True,
        "degraded": True,
        "fallback": "embedding_space_mismatch",
        "reindex_required": True,
        "reason": "embedding_space_mismatch",
    }))

    result = services.repo_search(str(repo_dir), "installation guide", search_mode="hybrid")
    assert result.get("success") is True
    assert result.get("degraded") is True
    assert result.get("degradation_reason") == "embedding_space_mismatch"
    # Lexical fallback results must be preserved
    assert len(result.get("results", [])) > 0
    assert result["results"][0]["path"] == "guide.md"


def test_repo_rag_search_passes_configured_deadline(tmp_path):
    import time

    class StubRag:
        def __init__(self):
            self.search_kwargs = None

        def workspace_id(self, _root):
            return "workspace"

        def require_workspace_root(self, **_kwargs):
            return None

        def has_workspace_chunks(self, **_kwargs):
            return True

        def search(self, *_args, **kwargs):
            self.search_kwargs = kwargs
            return {"success": False, "error": "test fallback"}

    repo = tmp_path / "repo"
    repo.mkdir()
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {
        "features": {"rag": True, "reranker": False},
        "resilience": {"repository_search_timeout_seconds": 0.5},
    }
    services.rag = StubRag()

    started = time.perf_counter()
    services._repo_rag_search(str(repo), "needle", 8)

    deadline = services.rag.search_kwargs["deadline"]
    assert started + 0.4 <= deadline <= started + 0.7


def test_rag_search_passes_deadline_without_joining_singleflight(tmp_path, monkeypatch):
    import time

    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}})
    store.services = MagicMock()
    store._embedding_space_cache_identity_known = lambda: True
    store._embedding_space_id = lambda *_args, **_kwargs: "space"
    store._embedding_dimension_cache_identity = lambda: {"dimension": 3}
    route = {
        "purpose": "embedding_retrieval.query.v1", "model": "test-embedding",
        "model_digest": "a" * 64, "backend": "sentence-transformers", "device": "cpu",
        "language": "en", "receipt_id": "test-only-route", "host_fingerprint": "h" * 64,
        "runtime_fingerprint": "r" * 64,
    }
    store._embedding_retrieval_route = lambda operation, *, language=None: (
        route if operation == "query" and language == "en" else None
    )
    store._qualified_document_routes_for_query = lambda *_args, **_kwargs: ([], "documents", False)
    observed_deadlines = []
    store._search_uncached = lambda *_args, **kwargs: (
        observed_deadlines.append(kwargs["deadline"]) or {"success": True, "results": []}
    )
    monkeypatch.setattr(
        store.search_flight, "get_or_compute",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("deadline search joined singleflight")),
    )
    deadline = time.perf_counter() + 0.5
    store.search("needle", workspace="workspace", deadline=deadline, semantic_only=True, language="en")

    assert observed_deadlines == [deadline]


def test_auto_embedding_receives_search_wait_timeout(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    services = LocalAIServices.__new__(LocalAIServices)
    services.config = {"models": {"embedding_backend": "auto", "embedding": "test-model"}}
    services.embeddings = MagicMock()
    services.embeddings.encode.return_value = {"success": True, "embeddings": [[0.1]]}
    monkeypatch.setattr(matrix, "current_embedding_retrieval_route", lambda *_args, **_kwargs: {
        "purpose": "embedding_retrieval.query.v1", "model": "test-model",
        "model_digest": "a" * 64, "backend": "sentence-transformers", "device": "cpu",
        "language": "en", "receipt_id": "test-only-route", "host_fingerprint": "h" * 64,
        "runtime_fingerprint": "r" * 64,
    })

    services.embed(["needle"], query=True, wait_timeout=0.25, _embedding_operation="query", language="en")

    services.embeddings.encode.assert_called_once_with(
        ["needle"], query=True, priority=3, wait_timeout_seconds=0.25,
    )
