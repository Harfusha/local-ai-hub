import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.owned_model import OwnedNLPModel
from local_ai_hub.reranker import Reranker
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.vram_balancer import VRAMBalancer


def test_reclaim_skips_locked_predict_and_only_expires_owned_cuda():
    rank = Reranker({})
    rank.active_backend = "torch"
    rank.active_device = "cuda"
    model = object.__new__(OwnedNLPModel)
    model._worker_lock = threading.Lock()
    model._transport = Mock()
    model._closed = False
    model._worker_ready = True
    model._finalizer = None
    rank._model = model
    rank._predict_lock = threading.Lock()
    with rank._predict_lock:
        assert not rank.expire_idle_cuda_worker()
    with model._worker_lock:
        assert not rank.expire_idle_cuda_worker()
    rank.active_device = "cpu"
    assert not rank.expire_idle_cuda_worker()
    rank.active_device = "cuda"
    transport = model._transport
    transport.close.assert_not_called()
    assert rank.expire_idle_cuda_worker()
    transport.close.assert_called_once()
    assert model._transport is None and not model._closed
    assert rank._model is model


@pytest.mark.parametrize("free,active,stale,expired", [
    (10000, None, False, True), (12000, None, False, False),
    (10000, "mini", False, False), (10000, None, True, False),
])
def test_reclaim_requires_shortage_then_resamples(free, active, stale, expired):
    scheduler = object.__new__(AffinityScheduler)
    scheduler._active_model = active
    scheduler.config = {"llama_cpp": {"managed_with_ollama": True, "managed_model_logicals": ["mini"]},
                        "scheduler": {"model_vram_estimates_bytes": {"mini": 11000 * 1024**2}}}
    scheduler.expire_idle_reranker = Mock(return_value=True)
    balancer = Mock(spec=VRAMBalancer)
    scheduler.runtime = SimpleNamespace(vram_balancer=balancer)
    sample = dict(available=True, vram_total_mb=16000, vram_available_mb=free,
                  sample_age_seconds=0.1, sample_timestamp=time.time(), telemetry_stale=stale)
    scheduler._make_room_for_managed_load("mini", sample, time.monotonic() + 1)
    assert scheduler.expire_idle_reranker.called is expired
    assert balancer.status.called is expired
    if expired:
        assert balancer.status.call_args.kwargs["after_unload"]
    assert sample["vram_available_mb"] == free


@pytest.mark.parametrize("free,verified,attempt", [(4000, True, True), (4000, False, True), (9000, True, False)])
def test_rerank_capacity_reclaims_only_verified_idle_managed_model(monkeypatch, free, verified, attempt):
    from local_ai_hub import gpu_monitor

    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._active_model = "mini"
    scheduler.config = {"llama_cpp": {"managed_with_ollama": True, "managed_model_logicals": ["mini"],
                                     "fallback_to_ollama": False}}
    scheduler.unload_idle_model = Mock(return_value={"unload_verified": verified})
    sample = Mock(side_effect=[
        dict(available=True, vram_total_mb=16000, vram_available_mb=free,
             timestamp=time.time(), capacity_gpu_index=0),
        {"fresh": True},
    ])
    monkeypatch.setattr(gpu_monitor, "get_gpu_telemetry", sample)
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
    with deadline_scope(MonotonicDeadline(3.0)):
        result = scheduler.prepare_reranker_capacity(7000 * 1024**2)
    if attempt:
        assert 0 < scheduler.unload_idle_model.call_args.kwargs["timeout"] <= 3.0
    assert scheduler.unload_idle_model.called is attempt
    assert sample.call_count == 1 + int(attempt and verified)
    assert result == ({"fresh": True} if attempt and verified else None)


@pytest.mark.parametrize("lease,expected", [(7000, True), (1000, False)])
def test_reclaim_counts_auxiliary_lease_ceiling_even_if_device_reports_free(lease, expected):
    scheduler = object.__new__(AffinityScheduler)
    scheduler._active_model = None
    scheduler.config = {"llama_cpp": {"managed_with_ollama": True, "managed_model_logicals": ["mini"]},
                        "scheduler": {"model_vram_estimates_bytes": {"mini": 11000 * 1024**2}}}
    scheduler.expire_idle_reranker = Mock(return_value=True)
    scheduler._external_gpu_store = Mock()
    scheduler._external_gpu_store.capacity_snapshot_with_reason.return_value = (
        {"reservation": None, "leases": [{"requested_bytes": lease * 1024**2}]}, None,
    )
    scheduler.runtime = SimpleNamespace(vram_balancer=Mock(spec=VRAMBalancer))
    sample = dict(available=True, vram_total_mb=16000, vram_available_mb=12000,
                  sample_age_seconds=0.1, sample_timestamp=time.time(), telemetry_stale=False)
    scheduler._make_room_for_managed_load("mini", sample, time.monotonic() + 1)
    assert scheduler.expire_idle_reranker.called is expected
    assert scheduler.runtime.vram_balancer.status.called is expected

