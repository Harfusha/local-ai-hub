from __future__ import annotations

import pytest

import local_ai_hub.reranker as reranker_module
from local_ai_hub.fast_reranker import FastRRFReranker
from local_ai_hub.reranker import Reranker
from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope


def test_rrf_ties_and_provenance_are_stable_across_channel_order() -> None:
    reranker = FastRRFReranker(k=60.0)
    channels_forward = {
        "bm25": ["doc-b", "doc-a"],
        "dense": ["doc-a", "doc-b"],
    }
    channels_reversed = {
        "dense": ["doc-a", "doc-b"],
        "bm25": ["doc-b", "doc-a"],
    }

    forward = reranker.rerank(channels_forward, top_k=1)
    reversed_channels = reranker.rerank(channels_reversed, top_k=1)

    assert [item.doc_id for item in forward] == ["doc-a"]
    assert reversed_channels == forward
    assert forward[0].contributing_channels == ("bm25", "dense")
    assert list(forward[0].channel_ranks) == ["bm25", "dense"]
    assert forward[0].rrf_score == round(1 / 61 + 1 / 62, 6)


def _reranker_config(tmp_path):
    return {
        "server": {"state_dir": str(tmp_path)},
        "models": {
            "reranker": "cross-encoder:offline-test",
            "reranker_backend": "torch",
            "reranker_device": "cpu",
            "allow_hf_downloads": True,
        },
        "features": {"rag": True, "reranker": True},
    }


def test_budgeted_runtime_reranker_loads_configured_model_without_qualification(
    tmp_path, monkeypatch,
) -> None:
    reranker = Reranker(_reranker_config(tmp_path))
    monkeypatch.setattr(
        reranker,
        "_rerank_owned",
        lambda *_args, **_kwargs: {"success": True, "results": []},
    )
    monkeypatch.setattr(
        reranker,
        "_ensure_model",
        lambda **_kwargs: True,
    )

    with execution_budget_scope(ExecutionBudget.from_request(reranker.config)):
        result = reranker.rerank("topic", ["matching document"])

    assert result["success"] is True and result["results"] == []


def test_budgeted_runtime_reranker_ignores_stale_qualification_record(tmp_path, monkeypatch):
    reranker = Reranker(_reranker_config(tmp_path))
    monkeypatch.setattr(reranker, "_configured_qualification", lambda: pytest.fail("old records are not consulted"), raising=False)
    monkeypatch.setattr(reranker, "_active_route_matches", lambda *_args: pytest.fail("old route pins are not consulted"))
    monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: True)
    monkeypatch.setattr(reranker, "_rerank_uncached", lambda *_args, **_kwargs: {"success": True, "results": []})
    with execution_budget_scope(ExecutionBudget.from_request(reranker.config)):
        result = reranker.rerank("topic", ["document"], qualification={"generation_id": "old"})

    assert result["success"] is True and result["results"] == []


def test_budgeted_offline_evaluator_dispatches_without_runtime_qualification_or_downloads(
    tmp_path, monkeypatch,
) -> None:
    config = _reranker_config(tmp_path)
    reranker = OfflineEvaluationReranker(config)
    assert reranker.config["models"]["allow_hf_downloads"] is False
    assert config["models"]["allow_hf_downloads"] is True

    monkeypatch.setattr(reranker_module, "auxiliary_preflight", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(reranker, "_configured_qualification", lambda: pytest.fail(
        "offline candidate evaluation must not fabricate or fetch a qualification"
    ), raising=False)
    monkeypatch.setattr(reranker, "_active_route_matches", lambda *_args: pytest.fail(
        "offline candidate evaluation has no qualified runtime route"
    ))
    monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: True)
    monkeypatch.setattr(reranker, "_admit_pairs", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(reranker, "_rerank_uncached", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        reranker,
        "_rerank_without_admission",
        lambda *_args, **_kwargs: {"success": True, "results": [{"index": 0, "score": 1.0}]},
    )
    dispatch: dict[str, bool] = {}

    def fake_run_auxiliary_shared(_group, _key, work, **_kwargs):
        dispatch["budgeted"] = reranker_module.current_execution_budget() is not None
        return work()

    monkeypatch.setattr(reranker_module, "run_auxiliary_shared", fake_run_auxiliary_shared)

    with execution_budget_scope(ExecutionBudget.from_request(reranker.config)):
        result = reranker.rerank("topic", ["matching document"])

    assert dispatch == {"budgeted": True}
    assert result["success"] is True
    assert result["results"] == [{"index": 0, "score": 1.0}]
