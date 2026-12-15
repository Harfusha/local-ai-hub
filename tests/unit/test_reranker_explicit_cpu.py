from __future__ import annotations

import time

from local_ai_hub.reranker import Reranker


def _reranker(device: str) -> Reranker:
    result = Reranker({"features": {"reranker": True},
                       "models": {"reranker": "fixture", "reranker_backend": "torch",
                                  "reranker_device": device}})
    result.enabled = True
    result._qualification_is_live = lambda _qualification: True
    result._ensure_model = lambda **_kwargs: True
    result._rerank_uncached = lambda *_args, **_kwargs: {"success": True, "results": []}
    result.active_device = "cpu"
    return result


def test_explicit_cpu_route_is_not_rejected_as_cpu_fallback() -> None:
    reranker = _reranker("cpu")

    result = reranker._rerank_without_admission(
        "query", ["document"], allow_cpu_fallback=False,
        deadline=time.perf_counter() + 1,
    )

    assert result["success"] is True


def test_cpu_fallback_stays_disabled_for_non_cpu_primary_route() -> None:
    reranker = _reranker("cuda")

    result = reranker._rerank_without_admission(
        "query", ["document"], allow_cpu_fallback=False,
        deadline=time.perf_counter() + 1,
    )

    assert result["success"] is False
    assert result["error"] == "CPU reranking disabled for this request"
