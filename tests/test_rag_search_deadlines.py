import threading
import time
import sqlite3
from types import SimpleNamespace

import pytest

from local_ai_hub.search_modes import rag_search_deadlines, run_rag_search_with_fallback
from local_ai_hub.rag_search import RAGSearchMixin


def test_rag_fallback_preserves_measured_retrieval_retries():
    def search(_query, **options):
        lexical = options.get("lexical_only", False)
        return {
            "success": True, "results": [{"path": "example.py"}] if lexical else [],
            **({} if lexical else {"degraded": True, "fallback": "embedding_backend"}),
            "retrieval_execution": {
                "scope": "uncached_retrieval", "computations": 1 if lexical else 2,
                "retry_count": 0 if lexical else 1, "retry_count_measured": True,
            },
        }

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 5)
    assert result["semantic_fallback_used"] is True
    assert result["retrieval_execution"] == {
        "scope": "uncached_retrieval", "computations": 3,
        "retry_count": 1, "retry_count_measured": True,
    }


def test_fts_query_is_interrupted_when_its_deadline_expires():
    class Connection:
        progress = None

        def set_progress_handler(self, callback, interval):
            assert interval == 1000
            self.progress = callback

        def execute(self, *_args):
            assert self.progress is not None
            assert self.progress() == 1
            raise sqlite3.OperationalError("interrupted")

        def close(self):
            pass

    store = SimpleNamespace(
        _connect=Connection,
        _search_path_exclusion=lambda *_args: "",
        _fts_error_status=lambda _exc: "SQL_ERROR",
    )
    with pytest.raises(TimeoutError, match="FTS5"):
        RAGSearchMixin._search_fts_candidates(
            store, "indexed term", "workspace", deadline=0.0,
        )


def test_semantic_deadline_leaves_time_for_lexical_fallback():
    semantic, total = rag_search_deadlines(100.0, 30.0)
    assert semantic == 125.0
    assert total == 130.0
    assert rag_search_deadlines(100.0, 1.0) == (100.8, 101.0)


def test_timed_out_semantic_search_uses_remaining_budget():
    calls = []

    def search(query, **options):
        calls.append(options)
        if options.get("semantic_only"):
            return {"success": False, "degraded": True, "timed_out": True, "fallback": "deadline_exceeded"}
        return {"success": True, "results": [{"path": "example.py"}]}

    semantic, total = rag_search_deadlines(time.perf_counter(), 30.0)
    result = run_rag_search_with_fallback(search, "query", {"semantic_only": True, "deadline": semantic}, total)
    assert result["semantic_fallback_used"] is True
    assert result["semantic_fallback"] == "deadline_exceeded"
    assert calls[0]["deadline"] == semantic
    assert calls[1]["deadline"] == total
    assert calls[1]["lexical_only"] is True
    assert calls[1]["use_reranker"] is False


@pytest.mark.parametrize("flag", ["outcome_unknown", "in_progress", "cancelled", "cleanup_unconfirmed"])
def test_uncertain_semantic_search_is_never_repeated(flag):
    calls = []
    value = {"success": False, "degraded": True, "fallback": "deadline_exceeded", flag: True}

    def search(query, **options):
        calls.append(options)
        return value

    assert run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10) is value
    assert len(calls) == 1


def test_lexical_hits_preserve_embedding_failure_metadata_only():
    def search(query, **options):
        if options.get("lexical_only"):
            return {"success": True, "results": [{"path": "example.py"}]}
        return {
            "success": True, "fallback": "embedding_backend", "reason": "gpu_reserved",
            "embedding_error_code": "gpu_reserved", "embedding_retryable": True,
            "embedding_failure_kind": "QueueFullError", "error": "internal details",
        }

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    assert result["results"] == [{"path": "example.py"}]
    assert result["embedding_error_code"] == "gpu_reserved"
    assert result["embedding_retryable"] is True
    assert result["embedding_failure_kind"] == "QueueFullError"
    assert "error" not in result and "retryable" not in result


def test_cancelled_search_does_not_start_lexical_fallback():
    cancel = threading.Event()
    calls = []

    def search(query, **options):
        calls.append(options)
        cancel.set()
        return {"success": True, "fallback": "embedding_backend"}

    run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10, cancel)
    assert len(calls) == 1

@pytest.mark.parametrize("state", [{"waiting": True}, {"state": "queued"}, {"state": "running"}])
def test_waiting_semantic_result_never_starts_lexical(state):
    calls = []

    def search(query, **options):
        calls.append(options)
        return {"success": True, "fallback": "embedding_backend", **state}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    assert result["success"] is False
    assert len(calls) == 1


def test_cancellation_before_dispatch_runs_no_search():
    cancel = threading.Event()
    cancel.set()
    result = run_rag_search_with_fallback(lambda *_a, **_kw: pytest.fail("unexpected search"),
                                          "query", {}, time.perf_counter() + 10, cancel)
    assert result["cancelled"] is True


def test_lexical_unknown_outcome_is_preserved():
    def search(query, **options):
        if options.get("lexical_only"):
            return {"success": True, "outcome_unknown": True, "results": [{"path": "partial"}]}
        return {"success": True, "fallback": "embedding_backend"}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    assert result["outcome_unknown"] is True
    assert result["results"] == []
    assert result["success"] is False
    assert "semantic_fallback_used" not in result


@pytest.mark.parametrize("refusal", [
    {"terminal": True}, {"retryable": False}, {"status_code": 403},
    {"status_code": 401}, {"status_code": 409, "error_code": "index_changed_during_search"},
])
def test_refusal_with_embedding_hint_does_not_dispatch_lexical(refusal):
    calls = []
    denied = {"success": False, "degraded": True, "fallback": "embedding_backend", **refusal}

    def search(query, **options):
        calls.append(options)
        return denied

    assert run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10) is denied
    assert len(calls) == 1


@pytest.mark.parametrize("failure", [
    {"status_code": 403, "terminal": True, "retryable": False},
    {"status_code": 409, "retryable": True, "error_code": "index_changed_during_search"},
    {"timed_out": True, "error_code": "deadline_exceeded"},
])
def test_lexical_failure_is_not_replaced_with_semantic_acknowledgement(failure):
    def search(query, **options):
        if options.get("lexical_only"):
            return {"success": False, "results": [], **failure}
        return {"success": True, "degraded": True, "fallback": "embedding_backend", "results": []}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    assert result["success"] is False
    assert all(result[k] == v for k, v in failure.items())
    assert "semantic_fallback_used" not in result


@pytest.mark.parametrize("outcome", [{"status_code": 403}, {"status_code": 409}, {"waiting": True}])
def test_stopped_semantic_result_discards_unverified_hits(outcome):
    raw = {"success": True, "fallback": "embedding_backend", "results": [{"path": "partial.py"}],
           "fully_indexed": True, **outcome}
    result = run_rag_search_with_fallback(lambda *_a, **_kw: raw, "query", {}, time.perf_counter() + 10)
    assert result["success"] is False and result["results"] == []
    assert result.get("fully_indexed") is not True
    assert raw["results"] == [{"path": "partial.py"}]


def test_exhausted_total_search_budget_starts_no_work():
    result = run_rag_search_with_fallback(
        lambda *_a, **_kw: pytest.fail("unexpected search"), "query", {}, time.perf_counter() - 1,
    )
    assert result["success"] is False and result["timed_out"] is True
    assert result["error_code"] == "deadline_exceeded"


@pytest.mark.parametrize("outcome", [
    {"success": False}, {"success": False, "timed_out": True}, {"success": True},
])
def test_empty_lexical_page_keeps_only_completed_semantic_matches(outcome):
    semantic = {"degraded": True, "fallback": "deadline_exceeded", "results": [{"path": "match.py"}],
                **outcome}

    def search(query, **options):
        return {"success": True, "results": []} if options.get("lexical_only") else semantic

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    if outcome["success"]:
        assert result == semantic
    else:
        assert result["success"] is True and result["results"] == []
        assert result["semantic_fallback_used"] is True


def test_empty_lexical_page_reports_completed_fallback_without_claiming_semantic_coverage():
    def search(query, **options):
        if options.get("lexical_only"):
            return {"success": True, "retrieval_mode": "lexical", "results": [], "fully_indexed": True}
        return {"success": False, "degraded": True, "fallback": "embedding_backend",
                "embedding_error_code": "embedding_disabled", "results": []}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    assert result["success"] is True and result["results"] == []
    assert result["degraded"] is True and result["fully_indexed"] is False
    assert result["semantic_fallback_used"] is True and result["retrieval_mode"] == "lexical"
    assert result["embedding_error_code"] == "embedding_disabled"


@pytest.mark.parametrize("reply", [None, {}, {"success": True}, {"success": True, "results": "bad"}])
def test_invalid_lexical_page_cannot_claim_success(reply):
    def search(query, **options):
        if options.get("lexical_only"):
            return reply
        return {"success": True, "degraded": True, "fallback": "embedding_backend", "results": []}

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 10)
    assert result["success"] is False and result["results"] == []
    assert result["error_code"] == "invalid_lexical_response"


def _pinned_auxiliary(role, *, model=None, enabled=True):
    from local_ai_hub.trained_models import TRAINED_BGE_EMBEDDER, TRAINED_BGE_REVISION, TRAINED_BGE_WEIGHT_SHA256
    from local_ai_hub.reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256
    names = {"embedding": (TRAINED_BGE_EMBEDDER, TRAINED_BGE_REVISION, TRAINED_BGE_WEIGHT_SHA256),
             "reranker": (BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256)}
    name, revision, digest = names[role]
    return SimpleNamespace(enabled=enabled, model_name=name, backend="auto", device="cuda", _model=model,
        config={"models": {role: name, f"{role}_revision": revision, f"{role}_sha256": digest}})


def _owned_nlp_worker(*, alive):
    from local_ai_hub.owned_model import OwnedNLPModel
    model = object.__new__(OwnedNLPModel)
    model._closed = False
    model._transport = SimpleNamespace(process=SimpleNamespace(poll=lambda: None if alive else 0))
    return model


def test_ordinary_rag_cold_roles_get_existing_load_allowance_with_strict_caps():
    from local_ai_hub.search_modes import adaptive_rag_search_timeout
    config = {"server": {"request_timeout_seconds": 210}}
    embedding = _pinned_auxiliary("embedding", model=_owned_nlp_worker(alive=True))
    reranker = _pinned_auxiliary("reranker")
    options = dict(config=config, embedding=embedding, reranker=reranker, use_reranker=True)
    # The observed ~15.2s preceding cold BGE no longer consumes its startup budget.
    timeout = adaptive_rag_search_timeout(30, **options, caller_budget_header="120")
    assert timeout == 120
    semantic, overall = rag_search_deadlines(100, timeout)
    assert semantic == 215 and overall == 220 and semantic - 115.2 > 8.8
    assert adaptive_rag_search_timeout(30, **options) == 150
    embedding._model = _owned_nlp_worker(alive=False)  # wrapper survives native idle expiry
    assert adaptive_rag_search_timeout(30, **options) == 210  # sequential two cold roles, default server cap
    assert adaptive_rag_search_timeout(30, **{**options, "config": {"server": {"request_timeout_seconds": 900}}}) == 270
    assert adaptive_rag_search_timeout(30, **options, caller_budget_header="12.5") == 12.5
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
    with deadline_scope(MonotonicDeadline.from_timeout(3.0)):
        assert 2.9 < adaptive_rag_search_timeout(30, **options) <= 3.0
    assert adaptive_rag_search_timeout(3, **options) == 3  # configured shorter policy
    reranker._model = _owned_nlp_worker(alive=True)
    embedding._model = _owned_nlp_worker(alive=True)
    assert adaptive_rag_search_timeout(30, **options) == 30
    assert adaptive_rag_search_timeout(30, **options, caller_budget_header="5") == 5
    reranker._model = None
    assert adaptive_rag_search_timeout(30, **{**options, "use_reranker": False}) == 30
    reranker.config["models"]["reranker_sha256"] = "foreign"
    assert adaptive_rag_search_timeout(30, **options) == 30
    reranker.config = _pinned_auxiliary("reranker").config
    reranker.device = "NPU"
    assert adaptive_rag_search_timeout(30, **options) == 30


@pytest.mark.parametrize("header", ["", "NaN", "inf", "-1", "0", "two"])
def test_rag_caller_budget_rejects_malformed_or_nonpositive_values(header):
    from local_ai_hub.search_modes import adaptive_rag_search_timeout
    with pytest.raises(ValueError):
        adaptive_rag_search_timeout(30, config={}, embedding=None, reranker=None,
                                    use_reranker=True, caller_budget_header=header)
