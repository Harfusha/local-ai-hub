"""Verified resident score cache must not reserve an unused GPU."""
from __future__ import annotations

from contextlib import nullcontext

import pytest

from local_ai_hub import gpu_sharing, reranker as module
from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
from test_reranker_cache_identity import _RevisionedCrossEncoder, _reranker


def _cuda(tmp_path, monkeypatch):
    model = _RevisionedCrossEncoder("a" * 40, 0.75)
    runtime = _reranker(tmp_path, model)
    runtime.device = runtime.active_device = "cuda"
    runtime.config["models"]["reranker_device"] = "cuda"
    claims = []
    allowed = [True]
    probes = []
    original_candidates = runtime._candidate_specs

    def candidates():
        probes.append(True)
        return original_candidates()

    monkeypatch.setattr(runtime, "_candidate_specs", candidates)
    monkeypatch.setattr(runtime, "_claim_gpu_reservation", lambda: claims.append(True) or (None if allowed[0] else False))
    monkeypatch.setattr(runtime, "_admit_pairs", lambda *_a, **_kw: {})
    monkeypatch.setattr(gpu_sharing, "ordinary_cuda_route_allowed", lambda *_a, **_kw: True)
    first = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    assert first["success"] and model.predict_calls == 1 and len(claims) == 1
    allowed[0] = False
    return runtime, model, first, claims, probes


@pytest.mark.parametrize("budgeted", [False, True])
def test_exact_resident_cuda_cache_hit_skips_gpu_admission(tmp_path, monkeypatch, budgeted):
    runtime, model, first, claims, probes = _cuda(tmp_path, monkeypatch)
    before_cache = runtime._cache_hits
    before_probes = len(probes)
    budget = ExecutionBudget.from_request(runtime.config, {"execution_budget": {"max_auxiliary_calls": 2}})
    with execution_budget_scope(budget) if budgeted else nullcontext():
        actual = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    assert actual["success"] and actual["results"] == first["results"]
    assert actual["cache_hits"] == 1 and actual["computed"] == 0
    assert actual["backend"] == "torch" and actual["device"] == "cuda"
    assert runtime._cache_hits == before_cache + 1
    assert model.predict_calls == 1 and len(claims) == 1 and len(probes) == before_probes
    if budgeted:
        assert budget.snapshot()["usage"]["auxiliary_calls"] == 0
        assert budget.snapshot()["usage"]["physical_calls"] == 0
    else:
        assert actual["reranker_backend"] == "torch" and actual["reranker_device"] == "cuda"


def test_cache_miss_still_requires_gpu_admission(tmp_path, monkeypatch):
    runtime, model, _, claims, _ = _cuda(tmp_path, monkeypatch)
    result = runtime.rerank("query", ["document", "new document"], allow_cpu_fallback=False)
    assert not result["success"] and result["error_code"] == "gpu_reserved"
    assert model.predict_calls == 1 and len(claims) == 2


def test_drifted_loaded_revision_does_not_authorize_cache(tmp_path, monkeypatch):
    runtime, model, _, claims, _ = _cuda(tmp_path, monkeypatch)
    model.model.config._commit_hash = "b" * 40
    result = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    assert not result["success"] and result["error_code"] == "gpu_reserved"
    assert model.predict_calls == 1 and len(claims) == 2


@pytest.mark.parametrize("drift", ["model", "revision", "fingerprint", "configured-route"])
def test_owner_changed_during_lookup_does_not_publish_cached_score(tmp_path, monkeypatch, drift):
    runtime, model, _, claims, _ = _cuda(tmp_path, monkeypatch)
    original = runtime.cache.get_many
    owner_swaps = []

    def changed(keys):
        result = original(keys)
        if drift == "model":
            runtime._model = _RevisionedCrossEncoder("a" * 40, 0.25)
        elif drift == "revision":
            model.model.config._commit_hash = "b" * 40
        elif drift == "fingerprint":
            runtime._runtime_fingerprint_value = "f" * 64
        else:
            runtime.device = "cuda:1"
        owner_swaps.append(True)
        return result

    monkeypatch.setattr(runtime.cache, "get_many", changed)
    before = runtime._cache_hits
    result = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    assert not result["success"] and result["error_code"] == "gpu_reserved"
    assert owner_swaps and runtime._cache_hits == before and model.predict_calls == 1 and len(claims) == 2


def test_cache_only_cannot_bypass_existing_budgeted_authority(tmp_path, monkeypatch):
    runtime, model, _, claims, _ = _cuda(tmp_path, monkeypatch)
    checks = []

    def deny(*_a, **_kw):
        checks.append(True)
        raise AuxiliaryAdmissionError({"success": False, "error_code": "execution_contract_mismatch"})

    monkeypatch.setattr(module, "auxiliary_preflight", deny)
    budget = ExecutionBudget.from_request(runtime.config, {})
    before = runtime._cache_hits
    with execution_budget_scope(budget):
        result = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    assert not result["success"] and result["error_code"] == "execution_contract_mismatch"
    assert len(checks) == 1 and len(claims) == 1 and runtime._cache_hits == before and model.predict_calls == 1


def test_busy_owner_lock_does_not_wait_or_publish_stale_cache(tmp_path, monkeypatch):
    runtime, model, _, claims, _ = _cuda(tmp_path, monkeypatch)
    assert runtime._predict_lock.acquire(blocking=False)
    try:
        result = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    finally:
        runtime._predict_lock.release()
    assert not result["success"] and result["error_code"] == "gpu_reserved"
    assert model.predict_calls == 1 and len(claims) == 2


def test_unknown_revision_or_disabled_cache_never_preauthorizes_gpu_hit(tmp_path, monkeypatch):
    runtime, model, _, claims, _ = _cuda(tmp_path, monkeypatch)
    model.model.config._commit_hash = None
    result = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    assert not result["success"] and result["error_code"] == "gpu_reserved"
    model.model.config._commit_hash = "a" * 40
    runtime.cache_enabled = False
    result = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    assert not result["success"] and result["error_code"] == "gpu_reserved"
    assert model.predict_calls == 1 and len(claims) == 3


def test_direct_hit_preserves_metadata_only_collector_outside_owner_lock(tmp_path, monkeypatch):
    from types import SimpleNamespace
    runtime, model, _, claims, _ = _cuda(tmp_path, monkeypatch)
    observed = []

    def observe(kind):
        acquired = runtime._predict_lock.acquire(blocking=False)
        assert acquired
        runtime._predict_lock.release()
        observed.append(kind)

    runtime.training_collector = SimpleNamespace(observe_metadata=observe)
    result = runtime.rerank("query", ["document"], allow_cpu_fallback=False)
    assert result["success"] and observed == ["retrieval"]
    assert model.predict_calls == 1 and len(claims) == 1
