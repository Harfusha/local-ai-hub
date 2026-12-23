import time
import json

import pytest

from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_search_helpers import fts_query_terms
from local_ai_hub.services import LocalAIServices
from local_ai_hub.external_tools import ExternalCodeIntelligence, MCPSoftTimeoutError
from local_ai_hub.request_budget import ExecutionBudget
from local_ai_hub.service_generation import _settle_generation_reservation
from local_ai_hub.semantic_quality import assess_review_consistency
from local_ai_hub.search_modes import (
    rag_search_deadlines, run_rag_search_with_fallback, should_use_rag_lexical_fallback,
)


def test_review_requests_bounded_finding_text():
    service = object.__new__(LocalAIServices)
    captured = {}

    def delegate(payload):
        captured.update(payload)
        return {"success": False, "output_truncated": True}

    service.delegate = delegate
    result = service.review({"code": "pass"})
    passed, failed = captured["format"]["anyOf"]
    finding = failed["properties"]["findings"]["items"]["properties"]
    assert finding["title"]["maxLength"] == 140
    assert finding["body"]["maxLength"] == 800
    assert passed["properties"]["findings"]["maxItems"] == 0
    assert failed["properties"]["findings"]["minItems"] == 1
    assert result["success"] is False
    assert result["output_truncated"] is True


def test_concurrent_serena_success_does_not_clear_timeout_cooldown():
    intelligence = ExternalCodeIntelligence({})
    try:
        intelligence._record_failure("serena", MCPSoftTimeoutError("timeout"), operation="search", root="repo-a")
        intelligence._record_success("serena", root="repo-b", probe=True)
        assert not intelligence._allowed("serena", "repo-b")
        assert intelligence._backend_health["serena"]["failure_active"]
    finally:
        intelligence.close()


def test_completed_generation_budget_overrun_preserves_backend_completion():
    budget = ExecutionBudget.from_request(
        {"hardware": {"profile": "high"}, "server": {"request_timeout_seconds": 300}},
        {"execution_budget": {"max_output_tokens": 10}},
    )
    ticket = budget.reserve("test-model", 1, 5)
    result = _settle_generation_reservation(ticket, {"done": True, "eval_count": 11})
    assert result["error_code"] == "execution_budget_exceeded"
    assert result["_lah_backend_completed"] is True
    assert result["completed_cleanly_with_app_error"] is True
    assert not result.get("outcome_unknown")


def test_rag_deadline_reserves_time_for_safe_lexical_fallback():
    semantic, overall = rag_search_deadlines(100, 30)
    assert (semantic, overall) == (125, 130)
    assert should_use_rag_lexical_fallback({"success": True, "fallback": "deadline_exceeded"})
    assert should_use_rag_lexical_fallback({
        "success": False, "degraded": True, "fallback": "deadline_exceeded",
    })
    assert not should_use_rag_lexical_fallback({"success": False, "fallback": "deadline_exceeded"})
    assert not should_use_rag_lexical_fallback({
        "success": True, "fallback": "deadline_exceeded", "outcome_unknown": True,
    })
    assert should_use_rag_lexical_fallback({
        "success": False, "degraded": True, "fallback": "deadline_exceeded", "timed_out": True,
    })


def test_rag_search_returns_marked_lexical_results_after_semantic_deadline():
    calls = []

    def search(query, **options):
        calls.append(options)
        if options.get("semantic_only"):
            return {"success": False, "degraded": True, "fallback": "deadline_exceeded"}
        return {"success": True, "results": [{"path": "guide.md"}]}

    result = run_rag_search_with_fallback(search, "query", {
        "semantic_only": True, "use_reranker": True, "deadline": 128,
    }, deadline=time.perf_counter() + 10)
    assert result["semantic_fallback_used"] is True
    assert result["semantic_fallback"] == "deadline_exceeded"
    assert result["results"] == [{"path": "guide.md"}]
    assert calls[1]["lexical_only"] is True
    assert calls[1]["use_reranker"] is False
    assert calls[1]["deadline"] > time.perf_counter()


def test_fts_fallback_uses_content_words_before_question_words():
    terms = fts_query_terms("How are RAG document embedding failures handled during incremental indexing?")
    assert terms == ["RAG", "document", "embedding", "failures", "handled", "incremental", "indexing"]
    assert fts_query_terms("_qualified_document_routes_for_query") == ["_qualified_document_routes_for_query"]


def test_review_flags_unverified_syntax_claim_on_parseable_excerpt():
    diff = ("--- a/bounds.py\n+++ b/bounds.py\n@@ -1,2 +1,2 @@\n"
            " def valid_index(index, items):\n-    return index < len(items)\n"
            "+    return index <= len(items)\n")
    report = {"verdict": "fail", "findings": [{"title": "Syntax Error", "body": "Function is missing",
              "citation": {"path": "bounds.py", "line": 2, "quote": "    return index <= len(items)"}}]}
    quality = assess_review_consistency({"text": json.dumps(report)}, ["bounds.py"], source_diff=diff)
    assert quality["usable"] is False
    assert quality["reason"] == "syntax_claim_unverified"


def test_review_does_not_accept_empty_pass_after_length_boundary_expansion():
    diff = ("--- a/bounds.py\n+++ b/bounds.py\n@@ -1,2 +1,2 @@\n"
            " def valid_index(index, items):\n-    return index < len(items)\n"
            "+    return index <= len(items)\n")
    quality = assess_review_consistency({"text": '{"verdict":"pass","findings":[]}'},
                                        ["bounds.py"], source_diff=diff)
    assert quality["usable"] is False
    assert quality["reason"] == "boundary_change_requires_review"


def test_review_allows_unrelated_length_comparison_changes():
    diff = ("--- a/bounds.py\n+++ b/bounds.py\n@@ -1 +1 @@\n"
            "-return index < len(items)\n+return index <= len(other_items)\n")
    quality = assess_review_consistency({"text": '{"verdict":"pass","findings":[]}'},
                                        ["bounds.py"], source_diff=diff)
    assert quality["len_boundary_expanded"] is False


def test_rag_untyped_embedding_failure_is_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None: {
            "operation": operation, "language": language, "model": "test-embedding-model",
            "backend": "test-backend", "device": "cpu", "model_digest": "a" * 64,
        },
    )

    class FailedEmbedding:
        def embed(self, *_args, **_kwargs):
            return {"success": False, "error": "backend failed"}

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "guide.md").write_text("A document for embedding. " * 30, encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=FailedEmbedding(),
    )
    result = store.index(str(repo))
    assert result["success"] is False
    assert result["error_code"] == "document_embedding_failed"
    assert result["retryable"] is False
    assert not store.indexed_paths(workspace=store.workspace_id(str(repo)), paths=["guide.md"])
