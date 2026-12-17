from test_reranker_cache_identity import _RevisionedCrossEncoder, _reranker


def test_cached_reranking_does_not_request_physical_admission(tmp_path, monkeypatch):
    import local_ai_hub.reranker as reranker_module

    model = _RevisionedCrossEncoder("a" * 40, 0.75)
    reranker = _reranker(tmp_path, model)
    admissions = []
    monkeypatch.setattr(reranker, "_admit_pairs", lambda pairs: admissions.append(pairs) or {})
    first = reranker.rerank("query", ["document"])
    assert first["success"] and admissions and model.predict_calls == 1

    monkeypatch.setattr(reranker_module, "current_execution_budget", lambda: object())
    monkeypatch.setattr(reranker_module, "auxiliary_preflight", lambda *a, **kw: None)
    monkeypatch.setattr(reranker_module, "installed_policy", lambda config: True)

    def unexpected_admission(*args, **kwargs):
        raise AssertionError("a cache hit must not request physical admission")

    monkeypatch.setattr(reranker, "_admit_pairs", unexpected_admission)
    second = reranker.rerank("query", ["document"])
    assert second["results"] == first["results"]
    assert second["cache_hits"] == 1 and model.predict_calls == 1
