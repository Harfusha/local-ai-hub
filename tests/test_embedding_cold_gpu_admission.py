from contextlib import contextmanager
import threading
import pytest
from local_ai_hub import embeddings as module
from local_ai_hub import gpu_sharing
from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

class Gate:
    def __init__(self, owner, name, events, *, busy=False, cancelled=False):
        self.owner, self.name, self.events = owner, name, events
        self.busy, self.cancelled = busy, cancelled
        self.held = False
        self.foreground_priority = 3

    @contextmanager
    def slot(self, priority, timeout):
        assert timeout >= 0 and not self.held
        if self.name == "gpu":
            assert not self.owner._encoder_lock._is_owned()
            assert not self.owner._cpu_gate.held
            if self.busy:
                raise TimeoutError("fixture GPU occupied")
            if self.cancelled:
                CURRENT_REQUEST_CANCEL_EVENT.get().set()
        self.held = True
        self.events.append(self.name + "-enter")
        try:
            yield
        finally:
            self.held = False
            self.events.append(self.name + "-exit")

def fixture(tmp_path, monkeypatch, *, prior=False, deny=False, busy=False,
            cancelled=False, allow_cpu=True, candidates=None):
    model = module.EmbeddingModel({"server": {"state_dir": str(tmp_path)}, "models": {
        "embedding": "fixture/embedding", "embedding_backend": "auto" if allow_cpu else "openvino",
        "embedding_device": "auto",
    }, "openvino": {"cpu_fallback": allow_cpu}})
    events, attempted = [], []
    selected = candidates or [("openvino", "NPU"), ("openvino", "GPU"), ("sentence-transformers", "cpu")]
    monkeypatch.setattr(model, "_candidate_specs", lambda **kw: list(selected))
    model._cpu_gate = Gate(model, "cpu", events)
    model._embedding_gpu_gate = Gate(model, "gpu", events, busy=busy, cancelled=cancelled)
    if prior:
        model._st_candidates = list(selected)
        model._st_candidate_index = 0
        model._load_error = "prior constructor failure"
    lease = threading.Event()
    lost = threading.Event()
    def claim():
        assert model._embedding_gpu_gate.held and not model._cpu_gate.held
        assert model._encoder_lock._is_owned()
        events.append("claim")
        return False if deny else ("fixture", "generation")
    @contextmanager
    def guard(store, digest, generation):
        assert (digest, generation) == ("fixture", "generation")
        lease.set()
        try:
            yield lost
        finally:
            lease.clear()
    def physical(backend, device):
        # The real _load_candidate has reached its constructor preparation.
        # Fail before any import/download/model work.
        attempted.append((device, model._embedding_gpu_gate.held, lease.is_set()))
        assert model._cpu_gate.held
        raise RuntimeError("fixture constructor failure")
    monkeypatch.setattr(model, "_claim_embedding_gpu", claim)
    monkeypatch.setattr(model, "_release_embedding_gpu", lambda reservation: events.append("release"))
    monkeypatch.setattr(gpu_sharing, "capacity_guard", guard)
    monkeypatch.setattr(gpu_sharing, "ordinary_cuda_route_allowed", lambda *a: True)
    monkeypatch.setattr(module, "_limit_embedding_cpu_threads", physical)
    return model, attempted, events

@pytest.mark.parametrize("prior", [False, True])
def test_cold_fallback_enters_gpu_lease_before_constructor(tmp_path, monkeypatch, prior):
    model, attempted, events = fixture(tmp_path, monkeypatch, prior=prior)
    result = model._load_model_for_request(5)
    assert result["success"] is False
    assert attempted == ([] if prior else [("NPU", False, False)]) + [
        ("GPU", True, True), ("cpu", True, True)]
    assert events.count("claim") == events.count("release") == 1

def test_busy_gpu_does_not_run_constructor_or_repeat_npu(tmp_path, monkeypatch):
    model, attempted, events = fixture(tmp_path, monkeypatch, busy=True)
    result = model._load_model_for_request(5)
    assert result["error_code"] == "embedding_admission_timeout"
    assert attempted == [("NPU", False, False)]
    assert "claim" not in events and model._st_candidate_index == 0

def test_denied_gpu_can_try_only_unattempted_nongpu(tmp_path, monkeypatch):
    model, attempted, events = fixture(tmp_path, monkeypatch, deny=True)
    result = model._load_model_for_request(5)
    assert result["success"] is False
    assert attempted == [("NPU", False, False), ("cpu", True, False)]
    assert events.count("claim") == 1 and "release" not in events

def test_cancel_before_claim_runs_no_gpu_constructor(tmp_path, monkeypatch):
    model, attempted, events = fixture(tmp_path, monkeypatch, cancelled=True)
    result = model._load_model_for_request(5)
    assert result["cancelled"] is True
    assert attempted == [("NPU", False, False)] and "claim" not in events

def test_denied_gpu_without_cpu_policy(tmp_path, monkeypatch):
    model, attempted, events = fixture(tmp_path, monkeypatch, deny=True, allow_cpu=False)
    result = model._load_model_for_request(5)
    assert result["error_code"] == "gpu_reserved"
    assert attempted == [("NPU", False, False)]
    assert model._st_candidate_index == 0

def test_constructor_rechecks_candidate_before_mutating_generation(tmp_path, monkeypatch):
    model, attempted, _ = fixture(tmp_path, monkeypatch, candidates=[("openvino", "GPU")])
    model._execution_local.cold_gpu_load_admitted = False
    with pytest.raises(module._EmbeddingGPUAdmissionRequired):
        model._load_candidate(0)
    assert model._st_candidate_index == -1 and model._st_candidates is None
    assert attempted == []
