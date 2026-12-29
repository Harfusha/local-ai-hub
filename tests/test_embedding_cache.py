from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from local_ai_hub.cache import SingleFlightGroup, TieredCache
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.services import LocalAIServices


class _EmbeddingBackend:
    def __init__(self):
        self.calls = []

    def encode(self, texts, **_kwargs):
        batch = list(texts)
        self.calls.append(batch)
        return {"success": True, "embeddings": [[float(len(text)), 1.0] for text in batch]}


class _Cache:
    def __init__(self):
        self.values = {}
        self.writes = []

    def get(self, key):
        return self.values.get(key)

    def get_many(self, keys: list[str]) -> dict[str, object]:
        return {key: self.values[key] for key in keys if key in self.values}

    def set(self, key, value):
        self.values[key] = value
        self.writes.append((key, value))

    def set_many(self, values: dict[str, object]) -> None:
        self.values.update(values)
        self.writes.extend(values.items())

    def stats(self):
        return {"entries": len(self.values)}


def _lease_runtime(model, request):
    model.config = {}
    model.model_name = model._ollama_model_name
    model.backend = getattr(model, "backend", "ollama")
    # Match EmbeddingModel.__init__: a configured logical name exists before
    # native Ollama routing/admission selects the transport model name.
    model.model_name = model._ollama_model_name
    model._model = None
    model._admit_embedding_batch = lambda *_args, **_kwargs: {}
    model._auxiliary_ollama_runtime = SimpleNamespace(request=request)


def _embedding_model(cache, *, provider="ollama", model_name="test-model", dimension=2, delay=0):
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.config = {
        "models": {"embedding": model_name, "embedding_backend": provider, "embedding_dimension": dimension},
        "cache": {"embeddings": True},
    }
    model.model_name = model_name
    model.backend = provider
    model.device = "cpu"
    model.active_backend = None
    model.active_device = "cpu"
    model._snapshot_pin = None
    model._active_cache_identity = (
        f"ollama:{model_name}" if provider == "ollama" else f"{provider}:cpu:{model_name}"
    )
    model._active_embedding_dimension = dimension
    model._model_provenance_lock = threading.Lock()
    model._model_provenance_by_identity = {}
    model._model_instance_epochs = {}
    model._ollama_model_name = model_name
    model._auxiliary_ollama_runtime = SimpleNamespace(model_digest=lambda *_args, **_kwargs: "a" * 64)
    model._loaded_model_name = model_name
    model.cache = cache
    model.cache_enabled = True
    model.flight_group = SingleFlightGroup(shards=16, default_timeout_seconds=3)
    model.batch_size = 32
    model._memory_hits = 0
    model._computed = 0
    model._batch_deduplicated = 0
    model._load_error = None
    model.calls = 0
    model.started = threading.Event()
    model.release = threading.Event()

    def encode_ollama(texts, **_kwargs):
        model.calls += 1
        model.started.set()
        if delay:
            model.release.wait(timeout=3)
        return [[float(len(text)), 1.0][:dimension] + [0.5] * max(0, dimension - 2) for text in texts]

    def encode_st(texts, **_kwargs):
        model.calls += 1
        return encode_ollama_vectors(texts), provider

    def encode_ollama_vectors(texts):
        return [[float(len(text)), 1.0][:dimension] + [0.5] * max(0, dimension - 2) for text in texts]

    model._encode_ollama = encode_ollama
    model._encode_st_batch = encode_st
    return model


def test_failed_embedding_load_releases_exclusive_lease_after_confirmed_cleanup(tmp_path, monkeypatch):
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

    monkeypatch.setattr("local_ai_hub.external_gpu_reservation.conservative_gpu_capacity_budget_bytes",
                        lambda: 2 * 1024**3)
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    model = _embedding_model(_Cache(), provider="sentence-transformers")
    model.device = "cuda"
    model._encoder_lock = threading.RLock()
    model._model = SimpleNamespace(cleanup_event=threading.Event())
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation", ttl_seconds=30)
    model._gpu_reservation_store = store
    reservation = model._claim_embedding_gpu()
    assert isinstance(reservation, tuple)
    assert store.read()["state"] == "active"
    model._model.cleanup_event.set()
    drained = model._defer_failed_owned_load(reservation, model._model)
    assert drained.wait(timeout=3)
    assert store.read() is None


def test_ollama_embedding_gpu_call_uses_expiring_owner_lease(tmp_path, monkeypatch):
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

    monkeypatch.setattr(
        "local_ai_hub.external_gpu_reservation.conservative_gpu_capacity_budget_bytes",
        lambda: 2 * 1024 * 1024 * 1024,
    )
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.backend = "ollama"
    model.device = "cuda"
    model._gpu_reservation_path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(model._gpu_reservation_path, ttl_seconds=30)
    model._gpu_reservation_store = store
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    model._ollama_model_name = "test-embedding-model"
    model.ollama_url = "http://127.0.0.1:11434"
    model._execution_local = threading.local()
    model._execution_local.gpu_fence_digest = None

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"embeddings":[[0.1,0.2]]}'

    def urlopen(_request, *, timeout):
        assert timeout == 30.0
        record = store.read()
        assert record is not None
        assert record["owner"].startswith("embedding:")
        assert record["state"] == "active"
        assert record["expires_at"] > time.time()
        return _Response()

    _lease_runtime(model, lambda _endpoint, _payload, **kwargs: {"embeddings": [[0.1, 0.2]]}
                   if urlopen(None, timeout=kwargs["timeout"]) else None)

    assert model._encode_ollama(["hello"]) == [[0.1, 0.2]]
    assert store.read() is None
    assert not model._gpu_reservation_path.exists()
    assert not getattr(model._execution_local, "ollama_gpu_fenced", False)


def test_failed_ollama_embedding_keeps_active_lease_only_until_ttl(tmp_path, monkeypatch):
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

    monkeypatch.setattr(
        "local_ai_hub.external_gpu_reservation.conservative_gpu_capacity_budget_bytes",
        lambda: 2 * 1024 * 1024 * 1024,
    )
    now = [time.time()]
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.device = "cuda"
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    model._gpu_reservation_path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(
        model._gpu_reservation_path, ttl_seconds=30, clock=lambda: now[0]
    )
    model._gpu_reservation_store = store
    model._ollama_model_name = "test-embedding-model"
    model.ollama_url = "http://127.0.0.1:11434"
    model._execution_local = threading.local()
    model._execution_local.gpu_fence_digest = None

    def timeout(_request, *, timeout):
        assert timeout == 30.0
        raise TimeoutError("embedding backend timed out")

    _lease_runtime(model, lambda _endpoint, _payload, **kwargs: timeout(None, timeout=kwargs["timeout"]))

    assert model._encode_ollama(["hello"]) is None
    record = store.read()
    assert record is not None
    assert record["state"] == "active"
    assert record["expires_at"] == now[0] + 30

    now[0] += 31
    assert store.reap_expired() is True
    assert store.read() is None


def test_terminal_ollama_embedding_http_error_releases_active_lease(tmp_path, monkeypatch):
    from urllib.error import HTTPError

    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

    monkeypatch.setattr(
        "local_ai_hub.external_gpu_reservation.conservative_gpu_capacity_budget_bytes",
        lambda: 2 * 1024 * 1024 * 1024,
    )
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.backend = "ollama"
    model.device = "cuda"
    model._gpu_reservation_path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(model._gpu_reservation_path, ttl_seconds=30)
    model._gpu_reservation_store = store
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    model._ollama_model_name = "test-embedding-model"
    model.ollama_url = "http://127.0.0.1:11434"
    model._execution_local = threading.local()
    model._execution_local.gpu_fence_digest = None

    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError

    def terminal_http_error(_endpoint, _payload, **kwargs):
        assert kwargs["timeout"] == 30.0
        return {"success": False, "error": "unavailable", "operation_not_started": True}

    _lease_runtime(model, terminal_http_error)
    with pytest.raises(AuxiliaryAdmissionError):
        model._encode_ollama(["hello"])
    assert store.read() is None
    assert not model._gpu_reservation_path.exists()
    assert not getattr(model._execution_local, "ollama_gpu_fenced", False)


@pytest.mark.parametrize(
    ("backend_result", "reservation_remains"),
    [
        pytest.param({"success": False, "error": "embedding model disabled"}, False, id="terminal-failure"),
        pytest.param({"success": False, "outcome_unknown": True}, True, id="unknown-outcome"),
        pytest.param({"success": True, "timed_out": True}, True, id="timeout-even-with-success"),
    ],
)
def test_sentence_transformers_gpu_lease_release_requires_terminal_outcome(
    tmp_path, monkeypatch, backend_result, reservation_remains,
):
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

    monkeypatch.setattr(
        "local_ai_hub.external_gpu_reservation.conservative_gpu_capacity_budget_bytes",
        lambda: 2 * 1024**3,
    )
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    model = _embedding_model(_Cache(), provider="sentence-transformers")
    model.device = "cuda"
    model._gpu_reservation_path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(model._gpu_reservation_path, ttl_seconds=30)
    model._gpu_reservation_store = store
    model._execution_local = threading.local()
    model._execution_local.gpu_fence_digest = None
    monkeypatch.setattr("local_ai_hub.embeddings.uses_torch_cuda", lambda _backend, _device: True)
    calls = []
    physical_calls = []
    drained = threading.Event()
    released = threading.Event()
    model._model = SimpleNamespace(cleanup_event=drained)
    release = model._release_embedding_gpu

    def release_and_signal(reservation):
        success = release(reservation)
        if success:
            released.set()
        return success

    monkeypatch.setattr(model, "_release_embedding_gpu", release_and_signal)

    def physical_encode(texts, *, query, priority, cache_only=False):
        if cache_only:
            return None
        record = store.read()
        assert record is not None and record["state"] == "active"
        assert model._execution_local.gpu_fence_digest
        calls.append((texts, record))
        physical_calls.append((texts, query, priority))
        # A returned uncertain receipt is not a drain acknowledgement.
        model._execution_local.gpu_cleanup_event_bound = True
        model._execution_local.gpu_cleanup_event = drained
        return backend_result

    monkeypatch.setattr(model, "_encode_uncached", physical_encode)
    try:
        # Exercise actual physical SingleFlightGroup owner callback.
        result = model.encode(["hello"], query=True)

        assert result["success"] is backend_result["success"]
        assert len(calls) == 1 and calls[0][0] == ["hello"]
        assert calls[0][1]["state"] == "active"
        assert physical_calls == [(["hello"], True, 3)]
        assert model.flight_group.coalesced_calls == 0
        assert (store.read() is not None) is reservation_remains
        assert model._gpu_reservation_path.exists() is reservation_remains
    finally:
        drained.set()
    assert released.wait(timeout=3)
    if reservation_remains:
        deadline = time.monotonic() + 2
        while store.read() is not None and time.monotonic() < deadline:
            time.sleep(0.001)
        assert store.read() is None
        assert not model._gpu_reservation_path.exists()


@pytest.mark.parametrize(
    "backend_result",
    [
        pytest.param({"success": False, "outcome_unknown": True}, id="unknown-outcome"),
        pytest.param({"success": True, "timed_out": True}, id="timeout-even-with-success"),
    ],
)
def test_sentence_transformers_coalesced_uncertain_result_releases_unused_gpu_lease(
    tmp_path, monkeypatch, backend_result,
):
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore

    monkeypatch.setattr(
        "local_ai_hub.external_gpu_reservation.conservative_gpu_capacity_budget_bytes",
        lambda: 2 * 1024**3,
    )
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    model = _embedding_model(_Cache(), provider="sentence-transformers")
    model.device = "cuda"
    model._gpu_reservation_path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(model._gpu_reservation_path, ttl_seconds=30)
    model._gpu_reservation_store = store
    model._execution_local = threading.local()
    monkeypatch.setattr("local_ai_hub.embeddings.uses_torch_cuda", lambda _backend, _device: True)

    def unexpected_physical_encode(*_args, cache_only=False, **_kwargs):
        if cache_only:
            return None
        pytest.fail("the coalesced waiter must not dispatch its physical callback")

    monkeypatch.setattr(model, "_encode_uncached", unexpected_physical_encode)
    owner_started = threading.Event()
    release_owner = threading.Event()
    key = model._encode_request_key(["hello"], True)

    def existing_flight():
        owner_started.set()
        assert release_owner.wait(timeout=3)
        return backend_result

    # Use the actual SingleFlightGroup waiter path. The earlier synthetic
    # flight does not claim this caller's external lease; the caller must
    # acquire and release its own otherwise-unused reservation.
    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(model.flight_group.do, key, existing_flight)
        try:
            assert owner_started.wait(timeout=2)
            waiter = pool.submit(model.encode, ["hello"], query=True)
            deadline = time.monotonic() + 2
            while model.flight_group.coalesced_calls == 0 and time.monotonic() < deadline:
                time.sleep(0.001)
            assert model.flight_group.coalesced_calls == 1
            record = store.read()
            assert record is not None and record["state"] == "active"
        finally:
            release_owner.set()
        assert owner.result(timeout=3) == (backend_result, False)
        result = waiter.result(timeout=3)

    assert result["success"] is backend_result["success"]
    assert all(result[field] == value for field, value in backend_result.items())
    assert store.read() is None
    assert not model._gpu_reservation_path.exists()


def test_embed_defers_sentence_transformer_caching_to_embedding_model():
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {
        "models": {"embedding_backend": "sentence-transformers", "embedding": "test-model"},
        "cache": {"embeddings": True},
    }
    service.embeddings = _EmbeddingBackend()
    service.embedding_cache = _Cache()

    first = service.embed(["alpha", "beta"])
    second = service.embed(["beta", "alpha"])

    assert first["embeddings"] == [[5.0, 1.0], [4.0, 1.0]]
    assert second["embeddings"] == [[4.0, 1.0], [5.0, 1.0]]
    assert service.embeddings.calls == [["alpha", "beta"], ["beta", "alpha"]]
    assert not service.embedding_cache.values


def test_embedding_model_cache_hit_skips_backend_and_reports_latency():
    model = _embedding_model(_Cache())
    # Persistent cache reads require verified model provenance.
    model._model_provenance_by_identity[model._active_cache_identity] = {"digest": "a" * 64}

    started = time.perf_counter()
    first = model.encode(["same input"])
    first_seconds = time.perf_counter() - started
    started = time.perf_counter()
    second = model.encode(["same input"])
    repeat_seconds = time.perf_counter() - started

    assert first["embeddings"] == second["embeddings"]
    assert first["computed"] == 1
    assert second["cache_hits"] == 1
    assert model.calls == 1
    print(
        f"embedding-cache latency first={first_seconds * 1000:.3f}ms "
        f"repeat={repeat_seconds * 1000:.3f}ms backend_calls={model.calls}"
    )


@pytest.mark.parametrize(
    ("first_provider", "first_model", "first_dimension", "second_provider", "second_model", "second_dimension"),
    [
        ("ollama", "model-a", 2, "sentence-transformers", "model-a", 2),
        ("ollama", "model-a", 2, "ollama", "model-b", 2),
        ("ollama", "model-a", 2, "ollama", "model-a", 3),
    ],
)
def test_cache_identity_invalidates_provider_model_or_dimension(
    first_provider, first_model, first_dimension, second_provider, second_model, second_dimension
):
    cache = _Cache()
    first_model_instance = _embedding_model(
        cache, provider=first_provider, model_name=first_model, dimension=first_dimension
    )
    second_model_instance = _embedding_model(
        cache, provider=second_provider, model_name=second_model, dimension=second_dimension
    )

    first_model_instance.encode(["same input"])
    second = second_model_instance.encode(["same input"])

    assert second["cache_hits"] == 0
    assert second_model_instance.calls == 1
    assert len(cache.values) == 2


def test_cache_key_distinguishes_normalized_and_raw_provider_vectors():
    cache = _Cache()
    ollama = _embedding_model(cache, provider="ollama")
    sentence_transformers = _embedding_model(cache, provider="sentence-transformers")

    assert ollama._embedding_normalized(ollama._active_cache_identity) is False
    assert sentence_transformers._embedding_normalized(sentence_transformers._active_cache_identity) is True
    assert ollama._embedding_cache_key(ollama._active_cache_identity, False, "text") != (
        sentence_transformers._embedding_cache_key(
            sentence_transformers._active_cache_identity, False, "text"
        )
    )


def test_concurrent_identical_encode_calls_share_one_backend_execution():
    model = _embedding_model(_Cache(), delay=0.1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(model.encode, ["same input"])
        assert model.started.wait(timeout=1)
        second = pool.submit(model.encode, ["same input"])
        deadline = time.monotonic() + 1
        while model.flight_group.coalesced_calls == 0 and time.monotonic() < deadline:
            time.sleep(0.001)
        assert model.flight_group.coalesced_calls == 1
        model.release.set()
        first_result, second_result = first.result(timeout=2), second.result(timeout=2)

    assert first_result["embeddings"] == second_result["embeddings"]
    assert model.calls == 1
    assert model.flight_group.coalesced_calls == 1


def test_concurrent_distinct_provider_dimensions_do_not_cross_contaminate_cache_identity():
    cache = _Cache()
    model = _embedding_model(cache)
    model.backend = "auto"
    model._active_cache_identity = None
    model._active_embedding_dimension = None
    # This fixture checks cache isolation across provider identities; leave the
    # model dimension unconfigured so each provider's output remains valid.
    model.config["models"].pop("embedding_dimension", None)
    first_at_store = threading.Event()
    release_first = threading.Event()
    original_key = model._embedding_cache_key

    def barrier_key(identity, query, text):
        key = original_key(identity, query, text)
        if text == "request-a":
            first_at_store.set()
            assert release_first.wait(timeout=2)
        return key

    model._embedding_cache_key = barrier_key
    model._encode_ollama = lambda texts, **_kwargs: [[1.0, 0.0] for _ in texts] if texts == ["request-a"] else None
    model._encode_st_batch = lambda texts, **_kwargs: ([[0.0, 1.0, 0.0] for _ in texts], "sentence-transformers")

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(model.encode, ["request-a"])
        assert first_at_store.wait(timeout=1)
        second = pool.submit(model.encode, ["request-b"])
        try:
            second_result = second.result(timeout=1)
        finally:
            release_first.set()
        first_result = first.result(timeout=1)

    first_key = original_key("ollama:test-model", False, "request-a")
    first_entry = cache.values[first_key]
    assert first_result["embeddings"] == [[1.0, 0.0]]
    assert second_result["embeddings"] == [[0.0, 1.0, 0.0]]
    assert first_entry["identity"] == "ollama:test-model"
    assert first_entry["dimension"] == 2
    assert len(first_entry["vector"]) == 2


def test_cancelled_inflight_encode_is_removed_and_can_retry():
    cache = _Cache()
    model = _embedding_model(cache)
    calls = 0

    def cancel_then_encode(texts, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise KeyboardInterrupt("cancelled")
        return [[1.0, 0.0] for _ in texts]

    model._encode_ollama = cancel_then_encode
    with pytest.raises(KeyboardInterrupt, match="cancelled"):
        model.encode(["retry after cancellation"])

    result = model.encode(["retry after cancellation"])

    assert result["success"] is True
    assert calls == 2
    assert len(cache.values) == 1
    assert model.flight_group.stats()["inflight"] == 0


def test_non_finite_backend_output_is_rejected_without_caching():
    cache = _Cache()
    model = _embedding_model(cache)
    model._encode_ollama = lambda texts, **_kwargs: [[float("nan"), 0.0] for _ in texts]
    model._encode_st_batch = lambda *_args, **_kwargs: (None, "cpu")

    result = model.encode(["invalid vector"])

    assert result["success"] is False
    assert cache.values == {}

def test_zero_norm_backend_output_is_rejected_without_caching():
    cache = _Cache()
    model = _embedding_model(cache)
    model._encode_ollama = lambda texts, **_kwargs: [[0.0, 0.0] for _ in texts]
    model._encode_st_batch = lambda *_args, **_kwargs: (None, "cpu")

    result = model.encode(["zero vector"])

    assert result["success"] is False
    assert cache.values == {}


def test_backend_fallback_is_reported_as_degraded():
    model = _embedding_model(_Cache(), provider="ollama")
    model._encode_ollama = lambda _texts, **_kwargs: None
    model._encode_st_batch = lambda texts, **_kwargs: ([[float(len(text)), 1.0] for text in texts], "sentence-transformers")

    result = model.encode(["fallback embedding"])

    assert result["success"] is True
    assert result["degraded"] is True
    assert result["fallback"] == "sentence-transformers"
    assert result["device"] == "cpu"


def test_auto_sentence_transformers_cuda_route_is_not_reported_as_fallback():
    model = _embedding_model(_Cache(), provider="auto", model_name="BAAI/bge-small-en-v1.5")
    model.device = "cuda"
    model.active_backend = "sentence-transformers"
    model.active_device = "cuda"
    model._active_cache_identity = "sentence-transformers:cuda:BAAI/bge-small-en-v1.5"
    model._claim_embedding_gpu = lambda: None
    model._encode_st_batch = lambda texts, **_kwargs: (
        [[float(len(text)), 1.0] for text in texts], "sentence-transformers",
    )

    result = model.encode(["CUDA route"])

    assert result["success"] is True
    assert result["backend"] == "sentence-transformers"
    assert result["device"] == "cuda"
    assert result["degraded"] is False
    assert result["fallback"] is None


def test_backend_fallback_reports_embedding_space_of_backend_that_encoded_vectors():
    cache = _Cache()
    model = _embedding_model(cache, provider="ollama")
    ollama_identity = "ollama:test-model"
    cache.set(
        model._embedding_cache_key(ollama_identity, False, "cached item"),
        {"identity": ollama_identity, "dimension": 2, "vector": [0.0, 1.0]},
    )
    model._encode_ollama = lambda _texts, **_kwargs: None
    model._encode_st_batch = lambda texts, **_kwargs: ([[float(len(text)), 1.0] for text in texts], "sentence-transformers")

    result = model.encode(["cached item", "fallback identity"])

    fallback_identity = "sentence-transformers:cpu:test-model"
    assert result["embedding_space_id"] == model.embedding_space_id(fallback_identity)
    assert model._active_cache_identity == fallback_identity
    assert result["embeddings"][0] == [float(len("cached item")), 1.0]
    fallback_cached = cache.get(model._embedding_cache_key(fallback_identity, False, "cached item"))
    assert fallback_cached == {
        "identity": fallback_identity,
        "dimension": 2,
        "vector": [float(len("cached item")), 1.0],
    }


def test_embedding_cache_key_changes_with_digest_and_revision():
    model = _embedding_model(_Cache())
    identity = model._active_cache_identity
    original = model._embedding_cache_key(identity, False, "same text")
    model.config["models"]["embedding_digest"] = "sha256:first"
    with_digest = model._embedding_cache_key(identity, False, "same text")
    model.config["models"]["embedding_revision"] = "revision-two"
    with_revision = model._embedding_cache_key(identity, False, "same text")

    assert with_digest != original
    assert with_revision != with_digest


@pytest.mark.parametrize("partial", [True, False])
def test_failed_or_partial_backend_output_never_enters_cache(partial):
    cache = _Cache()
    model = _embedding_model(cache)
    if partial:
        model._encode_ollama = lambda texts, **_kwargs: [[1.0, 0.0]]
    else:
        model._encode_ollama = lambda texts, **_kwargs: [[1.0, 0.0], [0.0, 1.0, 0.0]]
    model._encode_st_batch = lambda *_args, **_kwargs: (None, "cpu")

    result = model.encode(["first", "second"])

    assert result["success"] is False
    assert cache.values == {}


def test_embedding_l1_cache_evicts_at_configured_bound_and_reports_memory_entries():
    l2 = _Cache()
    cache = TieredCache(l2, l1_entries=16, l1_ttl_seconds=60)
    model = _embedding_model(cache)

    model.encode([f"unique-{index}" for index in range(128)])
    stats = cache.stats()["l1"]

    assert stats["entries"] <= stats["max_entries"]
    assert stats["evictions"] > 0
    print(f"embedding-cache L1 entries={stats['entries']}/{stats['max_entries']} evictions={stats['evictions']}")


def test_sentence_transformers_cuda_inference_error_retries_on_cpu(monkeypatch):
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.config = {"models": {"embedding": "test-embedding"}}
    model.model_name = "test-embedding"
    model.backend = "sentence-transformers"
    model.device = "cuda"
    model.active_backend = "sentence-transformers"
    model.active_device = "cuda"
    model._loaded_model_name = "test-embedding"
    model._model = None
    model._st_candidates = None
    model._st_candidate_index = -1
    model._load_error = None
    model._load_error_time = 0.0
    model.batch_size = 8
    model._cpu_gate = type("Gate", (), {"slot": lambda *_args, **_kwargs: nullcontext()})()
    model._model_provenance = lambda _identity: {"revision": "test", "digest": "test"}
    model._model_provenance_lock = threading.Lock()
    model._model_provenance_by_identity = {}
    model._model_instance_epochs = {}

    class BrokenCudaModel:
        prompts = {}

        def encode(self, *_args, **_kwargs):
            raise RuntimeError("CUDA inference failed")

    class CpuModel:
        prompts = {}

        def encode(self, *_args, **_kwargs):
            return [[0.6, 0.8]]

    cuda_model = BrokenCudaModel()
    cpu_model = CpuModel()
    loads = []

    def ensure_st_model(*, ollama_fallback=False):
        loads.append(model._st_candidate_index)
        if model._st_candidate_index == -1:
            model._st_candidates = model._candidate_specs()
            model._st_candidate_index = 0
            model._model = cuda_model
            model.active_backend = "sentence-transformers"
            model.active_device = "cuda"
            return True
        if model._st_candidates == model._candidate_specs() and model._st_candidate_index == 0:
            model._st_candidate_index = 1
            model._model = cpu_model
            model.active_backend = "sentence-transformers"
            model.active_device = "cpu"
            return True
        return False

    monkeypatch.setattr(model, "_ensure_st_model", ensure_st_model)
    monkeypatch.setattr(model, "_embedding_input_tokens", lambda *_a, **_k: 1)
    monkeypatch.setattr(model, "_admit_embedding_batch", lambda *_a, **_k: None)
    monkeypatch.setattr("local_ai_hub.embeddings.release_model", lambda *_args, **_kwargs: None)

    vectors, backend = model._encode_st_batch_locked(["hello"], query=False, priority=0)

    assert vectors == [[0.6, 0.8]]
    assert backend == "sentence-transformers"
    assert model.active_device == "cpu"
    assert loads == [-1, 0]


def test_embedding_cpu_route_caps_torch_threads(monkeypatch):
    import sys
    from types import SimpleNamespace

    import local_ai_hub.embeddings as embeddings

    calls = []
    fake_torch = SimpleNamespace(
        get_num_threads=lambda: 96,
        set_num_threads=calls.append,
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setattr(embeddings.os, "cpu_count", lambda: 8)

    embeddings._limit_embedding_cpu_threads("sentence-transformers", "cpu")

    assert calls == [4]


def test_embedding_gpu_route_does_not_change_torch_threads(monkeypatch):
    import builtins

    import local_ai_hub.embeddings as embeddings

    original_import = builtins.__import__

    def tracked_import(name, *args, **kwargs):
        if name == "torch":
            raise AssertionError("GPU route must not configure CPU thread count")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", tracked_import)

    embeddings._limit_embedding_cpu_threads("sentence-transformers", "cuda:0")


def test_embedding_cpu_thread_cap_is_best_effort(monkeypatch):
    import sys
    from types import SimpleNamespace

    import local_ai_hub.embeddings as embeddings

    fake_torch = SimpleNamespace(
        get_num_threads=lambda: 96,
        set_num_threads=lambda _count: (_ for _ in ()).throw(RuntimeError("thread pool locked")),
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setattr(embeddings.os, "cpu_count", lambda: 8)

    embeddings._limit_embedding_cpu_threads("sentence-transformers", "cpu")


def test_embedding_trust_remote_code_default_is_false():
    import tomllib
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    defaults = tomllib.loads((root / "defaults.toml").read_text(encoding="utf-8"))
    pkg_defaults = tomllib.loads((root / "src" / "local_ai_hub" / "defaults.toml").read_text(encoding="utf-8"))

    assert defaults["cpu_retrieval"]["embedding_trust_remote_code"] is False
    assert pkg_defaults["cpu_retrieval"]["embedding_trust_remote_code"] is False


def test_embedding_trust_remote_code_fails_closed_without_pinned_review():
    cfg = {
        "cpu_retrieval": {"embedding_trust_remote_code": True},
        "models": {"embedding": "some/unverified-model"},
    }
    model = EmbeddingModel(cfg)
    assert model.trust_remote_code is False


def test_embedding_trust_remote_code_stays_disabled_with_pinned_hash_only():
    cfg = {
        "cpu_retrieval": {"embedding_trust_remote_code": True},
        "models": {
            "embedding": "some/verified-model",
            "embedding_sha256": "abc1234567890abcdef1234567890abcdef1234567890abcdef1234567890def",
        },
    }
    model = EmbeddingModel(cfg)
    assert model.trust_remote_code is False


def test_embedding_trust_remote_code_enabled_with_operator_override():
    cfg = {
        "cpu_retrieval": {"embedding_trust_remote_code": True},
        "models": {
            "embedding": "some/model",
            "trusted_remote_code_operator_override": True,
        },
    }
    model = EmbeddingModel(cfg)
    assert model.trust_remote_code is True



def test_embedding_preflight_rejection_releases_unstarted_gpu_lease(tmp_path, monkeypatch):
    from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError

    monkeypatch.setattr(
        "local_ai_hub.external_gpu_reservation.conservative_gpu_capacity_budget_bytes",
        lambda: 2 * 1024 * 1024 * 1024,
    )
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    model = EmbeddingModel.__new__(EmbeddingModel)
    model.device = "cuda"
    model._gpu_reservation_path = tmp_path / "external-gpu-reservation"
    store = ExternalGpuReservationStore(model._gpu_reservation_path, ttl_seconds=30)
    model._gpu_reservation_store = store
    model._ollama_model_name = "test-embedding-model"
    model._execution_local = threading.local()

    def unexpected_request(*_args, **_kwargs):
        pytest.fail("preflight rejection must not dispatch")

    def reject(*_args, **_kwargs):
        raise AuxiliaryAdmissionError({"success": False, "operation_not_started": True})

    _lease_runtime(model, unexpected_request)
    model._admit_embedding_batch = reject
    with pytest.raises(AuxiliaryAdmissionError):
        model._encode_ollama(["hello"])
    assert store.read() is None
    assert not getattr(model._execution_local, "ollama_gpu_fenced", False)
