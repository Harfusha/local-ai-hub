"""A damaged speculative preset cannot fall back to target-only GPU accounting."""
from types import SimpleNamespace

import pytest

from local_ai_hub import backend_execution_identity, hardware, llama_cpp, preprocessing_cuda_fit
from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.preprocessing_speculative_presets import short_speculation_parameters


MODEL = "qwen3.5:4b-q4_K_M"


@pytest.mark.parametrize("markers", [
    {"preprocessing_speculative_profile": "long-q4"},
    {"preprocessing_speculative_profile": None},
    {"spec_draft_cache_type_k": "q4_0"},
    {"spec_draft_sampling": "greedy"},
    {"spec_draft_model_sha256": "a" * 64},
    {"spec_draft_model_filename": "draft.gguf"},
])
def test_incomplete_pair_cannot_use_target_only_memory(monkeypatch, markers):
    probes = []

    def estimate(*args, **kwargs):
        probes.append("estimate")
        return {"required_memory_bytes": 2048 * 1024**2}

    monkeypatch.setattr(backend_execution_identity, "inspect_gguf_cpu_memory", estimate)
    monkeypatch.setattr(hardware, "_nvidia", lambda: probes.append("gpu") or [])
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    entry = {"context_length": 4096, "model_filename": "target.gguf", "spec_type": "none", **markers}
    worker._bg_config = {"_preprocessing_cuda": {"model_dir": "unused", "name": "sample"},
                         "llama_cpp": {"models": {MODEL: entry}}}
    assert worker._cuda_preprocessing_required_bytes(MODEL) is None
    assert worker._cuda_preprocessing_fit(MODEL) is False
    assert probes == []


@pytest.mark.parametrize("markers", [
    {"preprocessing_speculative_profile": "short-q4"},
    {"spec_draft_model_sha256": "a" * 64},
    {"spec_draft_model_filename": "draft.gguf"},
    {"spec_type": "draft-dflash2"},
    short_speculation_parameters(MODEL, profile="long-q4"),
])
def test_pair_cannot_enter_single_model_planner_or_receive_target_lease_credit(monkeypatch, markers):
    class Managed:
        cuda_selected = _preprocessing_cuda = True
        llama_config = {"models": {MODEL: {"context_length": 4096, **markers}}, "parallel": 1}

        @property
        def model_dir(self):
            pytest.fail("single-model planner inspected a speculative target")

    managed = Managed()
    assert preprocessing_cuda_fit.plan_shared_cuda_placement(
        managed, MODEL, fit_budget_bytes=3 * 1024**3, device_available_bytes=4 * 1024**3,
    ) is None
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._bg_config = {"llama_cpp": managed.llama_config}
    worker.runtime = SimpleNamespace(llama_cpp=object())
    worker._shared_capacity_lease = {"requested_bytes": 3 * 1024**3}
    monkeypatch.setattr(llama_cpp, "measured_cuda_resident_bytes",
                        lambda *a: pytest.fail("target-only allocation cannot establish pair residency"))
    worker._reconcile_cuda_residency(MODEL, {})
