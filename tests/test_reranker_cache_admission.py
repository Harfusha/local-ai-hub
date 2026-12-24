from test_reranker_cache_identity import _RevisionedCrossEncoder, _reranker


def test_cached_reranking_does_not_request_physical_admission(tmp_path, monkeypatch):
    import local_ai_hub.reranker as reranker_module
    from local_ai_hub.request_budget import ExecutionBudget

    model = _RevisionedCrossEncoder("a" * 40, 0.75)
    reranker = _reranker(tmp_path, model)
    admissions = []
    monkeypatch.setattr(reranker, "_admit_pairs", lambda pairs, **_kwargs: admissions.append(pairs) or {})
    first = reranker.rerank("query", ["document"])
    assert first["success"] and admissions and model.predict_calls == 1

    monkeypatch.setattr(reranker_module, "current_execution_budget", lambda: ExecutionBudget.from_request({}))
    monkeypatch.setattr(reranker_module, "auxiliary_preflight", lambda *a, **kw: None)

    def unexpected_admission(*args, **kwargs):
        raise AssertionError("a cache hit must not request physical admission")

    monkeypatch.setattr(reranker, "_admit_pairs", unexpected_admission)
    second = reranker.rerank("query", ["document"])
    assert second["results"] == first["results"]
    assert second["cache_hits"] == 1 and model.predict_calls == 1


def test_rerank_deadline_translates_between_clock_origins(monkeypatch):
    import time
    from types import SimpleNamespace
    import local_ai_hub.reranker as module
    from local_ai_hub.monotonic_deadline import current_deadline

    clock = SimpleNamespace(perf_counter=lambda: time.monotonic() + 1_000_000)
    monkeypatch.setattr(module, "time", clock)

    class Probe:
        def rerank(self, query, documents, **options):
            return {"remaining": current_deadline().remaining_seconds}

    result = module._bounded_rerank(Probe(), "q", ["doc"], {}, clock.perf_counter() + 10, None)
    assert 5 < result["remaining"] <= 10


def test_rerank_honors_inherited_deadline_without_explicit_budget(monkeypatch):
    import threading
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
    from local_ai_hub.reranker import Reranker

    entered, finish, exited = threading.Event(), threading.Event(), threading.Event()
    reranker = Reranker.__new__(Reranker)
    reranker.model_name, reranker.enabled = "fixture", True

    def slow(*args, **kwargs):
        entered.set()
        try:
            assert finish.wait(3)
            return {"success": True, "results": []}
        finally:
            exited.set()

    monkeypatch.setattr(reranker, "_rerank_owned", slow)
    try:
        with deadline_scope(MonotonicDeadline.from_timeout(0.2)):
            result = reranker.rerank("q", ["doc"])
        assert entered.is_set()
        assert result["success"] is False and result.get("timed_out") is True
    finally:
        finish.set()
        assert exited.wait(3)
