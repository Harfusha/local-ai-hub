import time

import pytest

from local_ai_hub.search_modes import run_rag_search_with_fallback


def execution(computations, retries):
    return {"scope": "uncached_retrieval", "computations": computations,
            "retry_count": retries, "retry_count_measured": True}


@pytest.mark.parametrize("lexical_hits", [False, True])
@pytest.mark.parametrize("missing", [None, "semantic", "lexical"])
def test_fallback_aggregates_only_complete_execution_evidence(lexical_hits, missing):
    def search(_query, **options):
        lexical = options.get("lexical_only", False)
        kind = "lexical" if lexical else "semantic"
        result = {"success": True, "results": ([{"path": "lexical.py"}] if lexical_hits else [])
                  if lexical else [{"path": "semantic.py"}]}
        if not lexical:
            result.update(degraded=True, fallback="embedding_backend")
        if missing != kind:
            result["retrieval_execution"] = execution(1, 0) if lexical else execution(2, 1)
        return result

    result = run_rag_search_with_fallback(search, "query", {}, time.perf_counter() + 5)
    assert result["results"][0]["path"] == ("lexical.py" if lexical_hits else "semantic.py")
    if missing:
        assert "retrieval_execution" not in result
    else:
        assert result["retrieval_execution"] == execution(3, 1)
