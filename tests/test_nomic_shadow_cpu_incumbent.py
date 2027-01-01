"""Offline CPU shadow admission with an unloaded registered BGE incumbent."""
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
import threading
import time

import pytest

from local_ai_hub import auxiliary_execution, nomic_candidate_execution as execution
from local_ai_hub import nomic_managed_owner as native, request_budget
from local_ai_hub.priority_gate import CooperativePriorityGate
from tests.test_nomic_cuda_retrieval_config import configured_nomic


@pytest.fixture
def admission(monkeypatch):
    config = configured_nomic()
    del config["nomic_retrieval"]
    bge = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
    config["models"].update(embedding=bge, embedding_backend="openvino", embedding_device="npu")
    config["models"].pop("embedding_url", None)
    config["nomic_shadow"] = {
        "enabled": True, "device": "cpu", "model_dir": r"C:\AI\synthetic-models",
        "url": "http://127.0.0.1:19005", "runtime_fingerprint": "a" * 64,
        "cpu_capabilities_sha256": "c" * 64,
    }
    scheduler = object()
    embedder = SimpleNamespace(
        config=config, model_name=bge, backend="openvino", device="npu", enabled=True,
        _model=None, _snapshot_pin=None, _nomic_cpu_scheduler=scheduler,
        _nomic_candidate_active=False, _nomic_candidate_hold=False, _nomic_candidate_owner=None,
        _cpu_gate=CooperativePriorityGate(), _encoder_lock=threading.Lock(),
        flight_group=SimpleNamespace(stats=lambda: {"inflight": 0}),
    )
    lost = threading.Event()
    lease = SimpleNamespace(lost=lost, current=lambda: not lost.is_set(),
                            release=lambda **kw: lost.set(), generation="b" * 32, lease_id="fixture")
    acquired, owners, callbacks = [], [], []

    def acquire(actual_scheduler, **kwargs):
        acquired.append((actual_scheduler, kwargs))
        return lease

    class Owner:
        def __init__(self, projected, actual_lease):
            assert actual_lease is lease
            self.config = projected
            self.cleanup_event = threading.Event()
            self._managed_process = None
            self.terminal = None
            owners.append(self)

        def close(self):
            self.cleanup_event.set()
            lost.set()

        @contextmanager
        def candidate_shadow_session(self, deadline, should_stop):
            assert not should_stop()
            try:
                yield self
            finally:
                self.close()
                self.terminal = {"cleanup_confirmed": True, "device": "cpu"}

        def candidate_shadow_terminal_receipt(self):
            return self.terminal

    monkeypatch.setattr(native.NomicCpuCapacityLease, "acquire", acquire)
    monkeypatch.setattr(native, "NomicManagedOwner", Owner)
    monkeypatch.setattr(native, "observe_nomic_cpu_runtime", lambda _: {"runtime_fingerprint": "a" * 64,
                                                                       "cpu_capabilities_sha256": "c" * 64})
    monkeypatch.setattr(execution, "os", SimpleNamespace(
        path=execution.os.path, getpid=execution.os.getpid, stat=lambda _: SimpleNamespace(st_size=123)))
    monkeypatch.setattr(request_budget, "current_execution_budget", lambda: SimpleNamespace(
        deadline=SimpleNamespace(deadline=time.monotonic() + 30), check=lambda _: None))
    monkeypatch.setattr(auxiliary_execution, "auxiliary_preflight", lambda *a, **k: None)
    monkeypatch.setattr(auxiliary_execution, "check_auxiliary_budget", lambda *a, **k: None)

    def callback(owner, *, deadline, should_stop):
        callbacks.append(owner)
        with owner.candidate_shadow_session(deadline, should_stop):
            assert not should_stop()
        return {"success": True, "owner_terminal_receipt": owner.candidate_shadow_terminal_receipt()}

    def run():
        return execution.run_nomic_shadow_index_candidate(
            embedder, priority=2, wait_timeout_seconds=12.0, cancel_event=None, callback=callback)

    return SimpleNamespace(embedder=embedder, config=config, scheduler=scheduler, lease=lease,
                           acquired=acquired, owners=owners, callbacks=callbacks, run=run)


def test_cpu_shadow_uses_private_profile_without_changing_bge(admission):
    before = deepcopy(admission.config)
    result = admission.run()
    assert result["success"] is True, result
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["activation_allowed"] is False
    assert len(admission.callbacks) == len(admission.owners) == len(admission.acquired) == 1
    scheduler, lease_args = admission.acquired[0]
    assert scheduler is admission.scheduler
    assert lease_args["cpu_threads"] == 4
    assert lease_args["allow_during_foreground"] is False
    assert lease_args["required_memory_bytes"] == 123 + 256 * 1024 * 1024
    owner = admission.owners[0]
    settings = owner.config["llama_cpp"]
    model = settings["models"][execution.NOMIC_V2_MOE_MODEL]
    assert (model["threads"], model["threads_batch"], model["gpu_layers"]) == (4, 4, 0)
    assert owner.config["cpu_retrieval"]["embedding_batch_size"] == 8
    assert settings["fallback_to_ollama"] is False
    assert settings["allow_cpu_fallback"] is False
    assert owner.cleanup_event.is_set() and admission.lease.lost.is_set()
    assert admission.embedder._nomic_candidate_owner is None
    assert not admission.embedder._nomic_candidate_active
    assert admission.config == before
    assert admission.embedder.model_name == before["models"]["embedding"]


@pytest.mark.parametrize("fault", ["loaded", "inflight", "missing", "disabled", "drift"])
def test_cpu_shadow_denies_unavailable_or_drifted_incumbent(admission, fault):
    embedder = admission.embedder
    if fault == "loaded":
        embedder._model = object()
    elif fault == "inflight":
        embedder.flight_group.stats = lambda: {"inflight": 1}
    elif fault == "missing":
        del admission.config["nomic_shadow"]
    elif fault == "disabled":
        admission.config["nomic_shadow"]["enabled"] = False
    else:
        @contextmanager
        def drift_slot(*args, **kwargs):
            admission.config["nomic_shadow"]["runtime_fingerprint"] = "d" * 64
            yield
        embedder._cpu_gate = SimpleNamespace(slot=drift_slot)
    result = admission.run()
    assert result["success"] is False, result
    assert not admission.callbacks
    assert not admission.owners
