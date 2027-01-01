import threading

import pytest

from local_ai_hub import config, state_paths
from local_ai_hub import recipe_preprocessing_activation as activation
from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.qualified_preprocessing_runtime import QualifiedPreprocessingRuntime


def test_cuda_projection_is_explicit_and_disables_cpu_marker(tmp_path, monkeypatch):
    path = tmp_path / "hub.toml"
    path.write_text("# fixture", encoding="utf-8")
    plan = {"plan_sha256": "a" * 64, "profile_id": "qwen-cuda-short-q4-dflash2-n7",
            "actual_capability": {}, "qualified_version": "b" * 64}
    hardware = {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}
    monkeypatch.setattr(config, "load_config", lambda *a, **k: {"preprocessing": {
        "model": activation.stock._profile(plan["profile_id"])["model"], "qualified_cpu_recipe": {"enabled": True}}})
    monkeypatch.setattr(config, "runtime_override_revision", lambda _: "c" * 64)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(activation, "plan_local_qualified_stock_installation",
                        lambda *a, **k: {"plan": plan, "hardware_evidence": hardware})
    binding = {"qualified_version": "b" * 64, "recipe_sha256": "d" * 64,
               "smoke_memory_limit_mib": 1024, "smoke_gpu_limit_mib": 4096,
               "cuda_device": {"compute_capability": 120, "minimum_dedicated_vram_mib": 8192}}
    monkeypatch.setattr(activation, "preprocessing_install_binding", lambda *a, **k: binding)
    args = dict(expected_plan_sha256="a" * 64, install_receipt_sha256="e" * 64, memory_limit_mib=1024)
    with pytest.raises(ValueError, match="plan_or_model_mismatch"):
        activation.preview_preprocessing_activation(path, tmp_path, **args)
    result = activation.preview_preprocessing_activation(path, tmp_path, **args, device="cuda")
    sections = result["desired_sections"]["preprocessing"]
    assert sections["qualified_cpu_recipe"] == {"enabled": False}
    assert sections["qualified_cuda_recipe"]["plan_sha256"] == "a" * 64
    binding.pop("smoke_gpu_limit_mib")
    with pytest.raises(ValueError, match="cuda_smoke_required"):
        activation.preview_preprocessing_activation(path, tmp_path, **args, device="cuda")


def test_cuda_worker_reload_and_preemption(monkeypatch):
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._setup_lock = threading.RLock()
    worker._cpu_slot = threading.Lock()
    worker._cancel = threading.Event()
    worker._closed = False
    worker._cpu_lease = False
    worker._cpu_stop_unconfirmed = False
    worker._unqualified_cpu_route_unavailable = True
    worker._unqualified_cpu_fallback_enabled = False
    worker._unqualified_enabled = False
    worker._primary_structured_model_unsupported = False
    worker._unqualified_cpu_config = {"preprocessing": {"model": "qwen"}}
    worker.config = {"_config_path": "unused", "preprocessing": {"model": "qwen"}}
    worker.cfg = {"enabled": True}
    worker.model, worker.scheduler, worker.cpu_runtime = "qwen", object(), object()
    marker = {"enabled": True, "plan_sha256": "a" * 64, "install_receipt_sha256": "b" * 64,
              "memory_limit_mib": 1024}
    monkeypatch.setattr(config, "load_config", lambda *a, **k: {"preprocessing": {
        "model": "qwen", "qualified_cuda_recipe": marker}})
    worker.request_qualified_cpu_reload()
    assert worker._reload_qualified_cpu_at_batch_boundary()
    assert isinstance(worker.cpu_runtime, QualifiedPreprocessingRuntime)
    assert worker._qualified_cuda_selected() and worker.cpu_fallback_enabled
    assert worker._cpu_config["_preprocessing_cuda"]["qualified"]
    worker.cpu_runtime.owner = object()
    worker._cpu_slot.acquire()
    try:
        assert worker.preempt_foreground() is False
        assert worker._cancel.is_set()
    finally:
        worker._cpu_slot.release()
    worker._stop_and_release_cpu = lambda: True
    assert worker.preempt_foreground() is True


def test_cuda_settings_roundtrip_and_rollback(tmp_path, monkeypatch):
    path = tmp_path / "hub.toml"
    model = activation.stock._profile("qwen-cuda-short-q4-dflash2-n7")["model"]
    path.write_text(f'[local_ai_hub]\nconfig_schema_version = 1\n[preprocessing]\nmodel = "{model}"\n',
                    encoding="utf-8")
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_a, **_k: tmp_path)
    monkeypatch.setattr(activation, "plan_local_qualified_stock_installation", lambda *_a, **_k: {
        "plan": {"plan_sha256": "a" * 64, "profile_id": "qwen-cuda-short-q4-dflash2-n7",
                 "actual_capability": {}},
        "hardware_evidence": {"static_capabilities": {"installed_physical_ram_bytes": 8 * 1024**3}}})
    monkeypatch.setattr(activation, "preprocessing_install_binding", lambda *_a, **_k: {
        "qualified_version": "b" * 64, "recipe_sha256": "c" * 64, "smoke_gpu_limit_mib": 4096,
        "cuda_device": {"compute_capability": 120, "minimum_dedicated_vram_mib": 8192}})
    args = dict(expected_plan_sha256="a" * 64, install_receipt_sha256="d" * 64,
                memory_limit_mib=1024, device="cuda")
    projection = activation.preview_preprocessing_activation(path, tmp_path, **args)
    receipt = activation.apply_preprocessing_activation(path, tmp_path, **args,
        expected_projection_sha256=projection["projection_sha256"], settings_write_authorized=True)
    effective = config.load_config(path, probe_hardware=False, include_capability_evidence=False)
    assert effective["preprocessing"]["qualified_cuda_recipe"]["plan_sha256"] == "a" * 64
    activation.rollback_preprocessing_activation(path, receipt, settings_write_authorized=True)
    effective = config.load_config(path, probe_hardware=False, include_capability_evidence=False)
    assert effective["preprocessing"].get("qualified_cuda_recipe") is None
