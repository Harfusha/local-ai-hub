from __future__ import annotations

import pytest

import threading
import time
from types import SimpleNamespace

import local_ai_hub.external_gpu_reservation as gpu_reservation_module
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore
import local_ai_hub.reranker as reranker_module
from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker


def _cuda_reranker(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: False)
    reranker = OfflineEvaluationReranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker_backend": "torch", "reranker_device": "cuda"},
    })
    reranker.active_backend = "torch"
    reranker.active_device = "cuda"
    monkeypatch.setattr(reranker_module, "uses_torch_cuda", lambda backend, device: str(device).lower() == "cuda")
    monkeypatch.setattr(gpu_reservation_module, "conservative_gpu_capacity_budget_bytes", lambda: 2 * 1024**3)
    monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: True)
    monkeypatch.setattr(reranker, "_rerank_uncached", lambda *_args, **_kwargs: {"success": True, "results": []})
    return reranker


def test_opencode_reranker_respects_capacity_and_releases_after_prediction(tmp_path, monkeypatch):
    from local_ai_hub import gpu_sharing

    reranker = _cuda_reranker(tmp_path, monkeypatch)
    monkeypatch.setattr("local_ai_hub.opencode_priority.opencode_has_priority", lambda: True)
    monkeypatch.setattr("local_ai_hub.gpu_monitor.get_gpu_telemetry", lambda: {})
    monkeypatch.setattr(reranker, "_local_snapshot_for_model", lambda: tmp_path)
    (tmp_path / "model.safetensors").write_bytes(b"fixture")
    needed = gpu_sharing.estimate_weight_budget(7)
    available = needed - 1
    monkeypatch.setattr(gpu_sharing, "sharing_budget", lambda *_: (2 * needed, available))
    calls = []

    def predict(*args, **kwargs):
        calls.append(True)
        return {"success": True, "results": []}

    monkeypatch.setattr(reranker, "_rerank_uncached", predict)
    denied = reranker.rerank("query", ["document"])
    assert denied["error_code"] == "gpu_reserved" and not calls
    available = needed
    for query in ("first", "second"):
        assert reranker.rerank(query, ["document"])["success"]
    assert len(calls) == 2


def test_cuda_reranker_uses_shared_gpu_reservation(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)

    result = reranker.rerank("query", ["document"])

    assert result["success"] is True
    assert not (tmp_path / "external-gpu-reservation").exists()
    assert not (tmp_path / "external-gpu-reservation.lease.json").exists()


@pytest.mark.parametrize("flags,release", [
    ({}, True),
    ({"timed_out": True}, False),
    ({"cancelled": True}, False),
    ({"preempted": True}, False),
    ({"partial": True}, False),
    ({"outcome_unknown": True}, False),
])
@pytest.mark.parametrize("raised", [False, True])
def test_reranker_capacity_release_requires_terminal_result(tmp_path, monkeypatch, flags, release, raised):
    from contextlib import contextmanager
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError
    from local_ai_hub import gpu_sharing

    reranker = _cuda_reranker(tmp_path, monkeypatch)
    monkeypatch.setattr(reranker, "_needs_gpu_admission", lambda: True)
    monkeypatch.setattr(reranker, "_claim_gpu_reservation", lambda: ("fixture", "generation"))
    calls = []
    monkeypatch.setattr(reranker, "_release_gpu_reservation", calls.append)

    @contextmanager
    def guard(*_args):
        yield threading.Event()

    def execute(*_args, **_kwargs):
        result = {"success": False, **flags}
        if raised:
            raise AuxiliaryAdmissionError(result)
        return result

    monkeypatch.setattr(gpu_sharing, "capacity_guard", guard)
    monkeypatch.setattr(reranker, "_rerank_admitted", execute)
    result = reranker._rerank_owned("query", ["document"])

    assert result["success"] is False
    assert bool(calls) is release


def test_budgeted_cuda_reranker_admits_before_loading(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    monkeypatch.setattr(reranker_module, "current_execution_budget", lambda: SimpleNamespace(
        deadline=SimpleNamespace(deadline=time.monotonic() + 60)))
    monkeypatch.setattr(reranker, "_claim_gpu_reservation", lambda: False)
    loads = []
    monkeypatch.setattr(reranker, "_ensure_model", lambda **kwargs: loads.append(True))

    result = reranker.rerank("query", ["document"])

    assert result["error_code"] == "gpu_reserved"
    assert not loads


def test_budgeted_cuda_reranker_holds_reservation_during_execution(
    tmp_path, monkeypatch, synthetic_torch_distribution,
):
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope

    reranker = _cuda_reranker(tmp_path, monkeypatch)
    reranker.cache_enabled = False
    observed = []
    subscriber_leases = []

    class Model:
        def predict(self, pairs, **_kwargs):
            observed.append(reranker._gpu_reservation_store.read())
            return [.5] * len(pairs)

    reranker._model = Model()
    reranker._runtime_fingerprint_value = "e" * 64
    monkeypatch.setattr(reranker, "_rerank_uncached",
                        reranker_module.Reranker._rerank_uncached.__get__(reranker))
    original = reranker._rerank_budgeted

    def subscribe(*args, **kwargs):
        subscriber_leases.append(reranker._gpu_reservation_store.read())
        return original(*args, **kwargs)

    monkeypatch.setattr(reranker, "_rerank_budgeted", subscribe)
    with execution_budget_scope(ExecutionBudget.from_request(reranker.config, {})):
        result = reranker.rerank("query", ["document"], allow_cpu_fallback=False)
    assert result["success"] and result["results"][0]["score"] == .5
    assert subscriber_leases == [None]
    assert len(observed) == 1 and observed[0]["state"] == "active"
    assert reranker._gpu_reservation_store.read() is None


def test_resident_cuda_storage_is_counted_once_and_only_on_active_device(tmp_path, monkeypatch):
    from local_ai_hub.owned_model import cuda_storage_bytes

    def tensor(device, pointer, size):
        storage = SimpleNamespace(data_ptr=lambda: pointer, nbytes=lambda: size)
        return SimpleNamespace(device=device, untyped_storage=lambda: storage)

    first = tensor("cuda:0", 123, 100)
    module = SimpleNamespace(parameters=lambda: iter([first, tensor("cuda:1", 456, 200)]),
                             buffers=lambda: iter([first, tensor("cpu", 789, 300)]))
    model = SimpleNamespace(model=module)
    assert cuda_storage_bytes(model, "cuda:0") == 100
    assert cuda_storage_bytes(model, "cpu") == 0


def test_shared_capacity_credits_residency_only_after_fresh_sample(monkeypatch):
    from local_ai_hub import gpu_sharing

    requests = []
    sample = {"timestamp": 9}
    monkeypatch.setattr("local_ai_hub.gpu_monitor.get_gpu_telemetry", lambda **kwargs: sample)
    monkeypatch.setattr(gpu_sharing, "sharing_budget", lambda *_: (1000, 1000))
    store = SimpleNamespace(acquire_capacity_lease=lambda **kw: requests.append(kw["requested_bytes"])
                            or {"lease_id": "id", "owner": "owner", "generation": "gen"})
    assert gpu_sharing.claim_shared_capacity(store, 500, {}, "reranker", resident_bytes=100, resident_since=10)
    sample["timestamp"] = 11
    assert gpu_sharing.claim_shared_capacity(store, 500, {}, "reranker", resident_bytes=100, resident_since=10)
    assert requests == [500, 400]


def test_cuda_prewarm_requires_and_releases_admission(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    loads = []

    def load(**kwargs):
        loads.append(reranker._gpu_reservation_store.read())
        return True

    claim = reranker._claim_gpu_reservation
    monkeypatch.setattr(reranker, "_ensure_model", load)
    monkeypatch.setattr(reranker, "_claim_gpu_reservation", lambda: False)
    assert not reranker.prewarm()
    assert not loads
    monkeypatch.setattr(reranker, "_claim_gpu_reservation", claim)
    assert reranker.prewarm()
    assert loads[0]["state"] == "active"
    assert reranker._gpu_reservation_store.read() is None


@pytest.mark.parametrize("raises", [False, True])
def test_cuda_prewarm_retains_lease_on_unconfirmed_worker_cleanup(tmp_path, monkeypatch, raises):
    reranker = _cuda_reranker(tmp_path, monkeypatch)

    def failed_load():
        reranker._load_error = "model process cleanup unconfirmed"
        if raises:
            raise RuntimeError(reranker._load_error)
        return False

    monkeypatch.setattr(reranker, "_ensure_model", failed_load)
    if raises:
        with pytest.raises(RuntimeError, match="cleanup unconfirmed"):
            reranker.prewarm()
    else:
        assert not reranker.prewarm()
    assert reranker._gpu_reservation_store.read() is not None


def test_pre_cancelled_cuda_reranker_skips_gpu_admission(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    admission_calls = []
    monkeypatch.setattr(reranker, "_claim_gpu_reservation", lambda: admission_calls.append(True))
    cancel_event = threading.Event()
    cancel_event.set()

    result = reranker.rerank("query", ["document"], cancel_event=cancel_event)

    assert result["success"] is False
    assert result["cancelled"] is True
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert admission_calls == []
    assert not (tmp_path / "external-gpu-reservation").exists()


def test_cuda_reranker_marks_shared_reservation_active_until_call_returns(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    store = ExternalGpuReservationStore(tmp_path / "external-gpu-reservation")
    started = threading.Event()
    finish = threading.Event()

    def hold_rerank(*_args, **_kwargs):
        started.set()
        assert finish.wait(2)
        return {"success": True, "results": []}

    reranker._rerank_uncached = hold_rerank
    worker = threading.Thread(target=reranker.rerank, args=("query", ["document"]))
    worker.start()
    try:
        assert started.wait(1)
        record = store.read()
        assert record is not None
        assert record["state"] == "active"
        assert store.reserve("b" * 64, owner_vram_budget_bytes=16 * 1024**3, owner="second-reranker") is None
    finally:
        finish.set()
        worker.join(2)
    assert not worker.is_alive()
    assert store.read() is None


def test_cuda_reranker_renews_shared_reservation_during_long_call(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    store = reranker._gpu_reservation_store
    store.ttl_seconds = 0.12
    observed = {}
    original_renew = store.renew
    renewals = 0

    def track_renewal(*args, **kwargs):
        nonlocal renewals
        renewed = original_renew(*args, **kwargs)
        if renewed:
            renewals += 1
        return renewed

    store.renew = track_renewal

    def hold_rerank(*_args, **_kwargs):
        before = renewals
        time.sleep(0.3)
        observed["lease"] = store.read()
        observed["renewals_during_call"] = renewals - before
        return {"success": True, "results": []}

    reranker._rerank_uncached = hold_rerank

    result = reranker.rerank("query", ["document"])

    assert result["success"] is True
    assert observed["lease"] is not None
    assert observed["renewals_during_call"] >= 1
    assert store.read() is None


def test_cuda_reranker_fails_closed_when_gpu_is_reserved(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    reservation = tmp_path / "external-gpu-reservation"
    reservation.write_text("a" * 64, encoding="ascii")

    result = reranker.rerank("query", ["document"])

    assert result["success"] is False
    assert result["error_code"] == "gpu_reserved"
    assert result["retryable"] is True
    assert reservation.read_text(encoding="ascii") == "a" * 64


def test_cuda_reranker_releases_its_idle_reservation_when_activation_fails(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    store = reranker._gpu_reservation_store
    write_metadata = store._write_metadata
    uncached_calls = []

    def fail_activation(record):
        if record.get("state") == "active":
            return False
        return write_metadata(record)

    monkeypatch.setattr(store, "_write_metadata", fail_activation)
    reranker._rerank_uncached = lambda *_args, **_kwargs: uncached_calls.append(True)

    result = reranker.rerank("query", ["document"])

    assert result["success"] is False
    assert result["error_code"] == "gpu_reserved"
    assert result["retryable"] is True
    assert uncached_calls == []
    assert store.read() is None


def test_cuda_reranker_releases_reservation_after_completed_failure(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    reranker._rerank_uncached = lambda *_args, **_kwargs: {"success": False, "error": "uncertain"}

    result = reranker.rerank("query", ["document"])

    assert result["success"] is False
    assert not (tmp_path / "external-gpu-reservation").exists()


def test_cuda_reranker_preserves_reservation_when_call_raises(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)

    def raise_error(*_args, **_kwargs):
        raise RuntimeError("inference failed")

    reranker._rerank_uncached = raise_error

    try:
        reranker.rerank("query", ["document"])
    except RuntimeError:
        pass
    else:
        raise AssertionError("reranker exception was swallowed")

    record = reranker._gpu_reservation_store.read()
    assert record is not None and record["state"] == "active"


def test_disabled_cuda_reranker_does_not_claim_gpu(tmp_path, monkeypatch):
    reranker = _cuda_reranker(tmp_path, monkeypatch)
    reranker.enabled = False

    result = reranker.rerank("query", ["document"])

    assert isinstance(result, dict)
    assert not (tmp_path / "external-gpu-reservation").exists()

@pytest.mark.parametrize("case,expected_calls,expected_request", [
    ("recent_after", [False], 400),
    ("before", [False, True], 400),
    ("still_before", [False, True], 500),
    ("stale", [False, True], 400),
    ("unknown", [False, True], None),
    ("unknown_residency", [False, True], 500),
])
def test_shared_capacity_reuses_only_actual_recent_post_residency_sample(
        monkeypatch,case,expected_calls,expected_request):
    import time
    from local_ai_hub import gpu_sharing

    now=time.time();resident_since=now-.2
    valid={"available":True,"live_metrics":True,"timestamp":now-.1,
           "vram_total_mb":16384,"vram_available_mb":8192}
    cached=dict(valid);fresh=dict(valid)
    if case=="before":cached["timestamp"]=now-.3
    if case=="still_before":
        cached["timestamp"]=now-.3;fresh["timestamp"]=now-.3
    if case=="stale":cached["timestamp"]=now-10
    if case=="unknown":
        cached={"available":False};fresh={"available":False}
    if case=="unknown_residency":resident_since=None
    calls=[]
    def telemetry(*,refresh=False):
        calls.append(refresh)
        return fresh if refresh else cached
    monkeypatch.setattr("local_ai_hub.gpu_monitor.get_gpu_telemetry",telemetry)
    requests=[]
    store=SimpleNamespace(acquire_capacity_lease=lambda **kw: requests.append(kw["requested_bytes"])
                          or {"lease_id":"id","owner":"owner","generation":"gen"})
    result=gpu_sharing.claim_shared_capacity(store,500,{},"reranker",resident_bytes=100,resident_since=resident_since)
    assert calls==expected_calls
    if expected_request is None:
        assert result is False and requests==[]
    else:
        assert isinstance(result,tuple) and requests==[expected_request]
