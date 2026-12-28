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

