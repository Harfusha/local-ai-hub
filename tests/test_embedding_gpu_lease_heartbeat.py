from __future__ import annotations
import pytest

import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace

from local_ai_hub.cache import SingleFlightGroup
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


class _Cache:
    def get_many(self, keys):
        return {}

    def set_many(self, _values):
        return None


def test_embedding_renews_gpu_fence_until_long_inference_finishes(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.config = {"models": {"embedding": "test", "embedding_backend": "sentence-transformers"}}
    model.model_name = "test"
    model.backend = "sentence-transformers"
    model.device = "cuda"
    model.active_backend = None
    model.active_device = "cpu"
    model._active_cache_identity = "sentence-transformers:cuda:test"
    model._active_embedding_dimension = 2
    model._ollama_model_name = "test"
    model.cache = _Cache()
    model.cache_enabled = False
    model.flight_group = SingleFlightGroup(shards=1, default_timeout_seconds=2)
    model._execution_local = threading.local()
    model._gpu_reservation_path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(model._gpu_reservation_path, ttl_seconds=0.12)
    model._gpu_reservation_store = store
    observation = {}
    original_renew = store.renew
    renewals = 0

    def track_renewal(*args, **kwargs):
        nonlocal renewals
        renewed = original_renew(*args, **kwargs)
        if renewed:
            renewals += 1
        return renewed

    store.renew = track_renewal

    def long_inference(_texts, **_kwargs):
        before = renewals
        time.sleep(0.3)
        active = store.read()
        observation["active"] = active
        observation["renewals_during_inference"] = renewals - before
        return {"success": True, "embeddings": [[1.0, 0.0]]}

    model._encode_request_key = lambda _texts, _query: "long-inference"
    model._encode_uncached = long_inference
    monkeypatch.setattr("local_ai_hub.embeddings.uses_torch_cuda", lambda *_args: True)
    # This test verifies the lease heartbeat, not physical GPU discovery.
    # Simulate a valid VRAM budget on GPU-free CI workers.
    monkeypatch.setattr(
        "local_ai_hub.external_gpu_reservation.conservative_gpu_capacity_budget_bytes",
        lambda: 1024 * 1024 * 1024,
    )

    result = model.encode(["slow query"], query=True)

    assert result["success"] is True
    assert observation["active"] is not None
    assert observation["active"]["state"] == "active"
    assert observation["renewals_during_inference"] >= 1
    assert store.read() is None


@pytest.mark.parametrize("result,should_release", [
    ({"success": False, "error": "CPU fallback finished without a vector"}, True),
    ({"success": False, "outcome_unknown": True}, False),
    ({"success": False, "timed_out": True}, False),
    ({"success": False, "partial": True}, False),
    ({"success": False, "preempted": True}, False),
])
@pytest.mark.parametrize("raised", [False, True])
def test_embedding_releases_terminal_cpu_fallback_but_retains_uncertain_lease(monkeypatch, result, should_release, raised):
    import local_ai_hub.embeddings as module

    model = EmbeddingModel.__new__(EmbeddingModel)
    model.config = {"models": {"embedding": "fixture/embedding"}}
    model.model_name = "fixture/embedding"
    model.backend = "sentence-transformers"
    model.device = "cuda"
    model.active_backend = "sentence-transformers"
    model.active_device = "cpu"
    model._model = None
    model._snapshot_pin = None
    model._st_candidates = None
    model._st_candidate_index = 0
    model.cache_enabled = False
    model.flight_group = SingleFlightGroup(shards=1, default_timeout_seconds=1)
    model._execution_local = threading.local()
    model._claim_embedding_gpu = lambda: ("fixture-lease", "fixture-generation")
    model._gpu_reservation_store = None
    model._encode_request_key = lambda _texts, _query: "fixture-request"
    model._candidate_specs = lambda **_kwargs: [("sentence-transformers", "cuda")]
    release_calls = []
    model._release_embedding_gpu = lambda reservation: release_calls.append(reservation) or True
    def encode_fixture(*_args, **_kwargs):
        if raised:
            raise module.AuxiliaryAdmissionError(result)
        return result

    model._encode_uncached = encode_fixture
    monkeypatch.setattr(module, "uses_torch_cuda", lambda _backend, device: device == "cuda")
    monkeypatch.setattr(module, "_uses_gpu_route", lambda _backend, device: device == "cuda")

    output = model._encode_owned_impl(["fixture input"])

    assert output["success"] is False
    assert bool(release_calls) is should_release


pytestmark = pytest.mark.slow


@pytest.mark.parametrize("error,should_release", [
    ("model process cleanup unconfirmed", False),
    ("model load failed before startup", True),
])
def test_embedding_startup_keeps_lease_when_worker_cleanup_is_unconfirmed(monkeypatch, error, should_release):
    import local_ai_hub.embeddings as module

    model = EmbeddingModel.__new__(EmbeddingModel)
    model.config = {"models": {}}
    model.backend = "sentence-transformers"
    model.device = "cuda"
    model._model = None
    model._st_candidates = None
    model._st_candidate_index = -1
    model._load_error = None
    model._execution_local = threading.local()
    model._encoder_lock = threading.RLock()
    model._embedding_gpu_gate = SimpleNamespace(slot=lambda *_a, **_kw: nullcontext())
    model._gpu_reservation_store = None
    model._cpu_gate = None
    model.flight_group = SingleFlightGroup(shards=1, default_timeout_seconds=1)
    model._candidate_specs = lambda: [("sentence-transformers", "cuda")]
    model._claim_embedding_gpu = lambda: ("fixture-lease", "fixture-generation")
    releases = []
    model._release_embedding_gpu = lambda lease: releases.append(lease) or True

    def failed_load():
        model._load_error = error
        return False

    model._ensure_model = failed_load
    monkeypatch.setattr(module, "_uses_gpu_route", lambda _backend, device: device == "cuda")
    result = model._load_model_for_request(1)
    assert result["success"] is False
    assert bool(releases) is should_release
