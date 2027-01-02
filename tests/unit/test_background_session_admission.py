from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.background_gpu import IdleGPUWorker, _native_preprocessing_alias
from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("state", ["missing", "different", "unavailable", "offloaded"])
def test_warm_session_rechecks_actual_model_without_reloading(tmp_path, shared, state):
    model = "qwen3.5:4b-q4_K_M"
    scheduler = SimpleNamespace(
        acquire_background_gpu=lambda _: True,
        foreground_busy=lambda: False,
        foreground_shared_capacity_needs_drain=lambda: False,
    )
    worker = IdleGPUWorker(
        {"server": {"state_dir": str(tmp_path)}, "models": {"background_code": model}}, scheduler,
    )
    worker.enabled = True
    worker._lease = True
    worker._resident_model = model
    worker._model_details = [{"name": model}]
    worker._shared_capacity_lease = {"state": "admitted"} if shared else None
    worker._shared_cuda_mode = lambda: shared
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    worker.runtime = runtime
    runtime.is_online = lambda: True
    runtime.prepare_model = Mock(side_effect=AssertionError("unexpected reload"))
    worker._bg_config = {}
    rows = []
    if state in ("different", "offloaded"):
        rows.append({"name": model if state == "offloaded" else "other", "cpu_offload_fraction": 0.75})
    if shared:
        alias = _native_preprocessing_alias(model)
        endpoint = "http://127.0.0.1:1234"
        worker._bg_config = {
            "_preprocessing_cuda": {"name": "NVIDIA"},
            "llama_cpp": {"models": {model: {"served_model": alias, "url": endpoint}}},
        }
        for row in rows:
            row.update(status="loaded", backend="llama.cpp-cuda", served_model=alias,
                       endpoint_url=endpoint, model=row["name"])
        probe = Mock(return_value={"complete": True, "models": rows})
        runtime.llama_cpp = SimpleNamespace(loaded_model_inventory=probe)
    else:
        probe = Mock(return_value=rows)
        runtime.loaded_model_details = probe
    if state == "unavailable":
        probe.side_effect = TimeoutError("inventory unavailable")

    assert worker._acquire_session() is (state == "offloaded")
    probe.assert_called_once_with(force_refresh=True)
    runtime.prepare_model.assert_not_called()
    assert worker._lease


def test_npu_start_uses_owned_runtime_before_generic_ollama_profile(tmp_path):
    """The NPU owner loads first; actual placement remains a post-load gate."""
    import threading

    model = "gemma4:e2b-it-qat-q4_0"
    runtime = SimpleNamespace(
        is_online=Mock(return_value=True),
        ensure_running=Mock(return_value=True),
        managed_profile_status=Mock(return_value={"managed": False}),
        prepare_model=Mock(),
    )
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.model = model
    worker.enabled = True
    worker._closed = False
    worker._stop_unconfirmed = False
    worker._setup_lock = threading.RLock()
    worker._lock = threading.RLock()
    worker._lease = False
    worker._cancel = threading.Event()
    worker._retry_after = 0.0
    worker._last_error = None
    worker._active = 0
    worker._startup_state_blocked = lambda _state: False
    worker._current_startup_state = lambda: "idle"
    worker._select_startup_route_locked = lambda _model: None
    worker._shared_cuda_mode = lambda: False
    worker._shared_capacity_lease = None
    worker._shared_yield_requested = False
    worker._bg_config = {"_preprocessing_npu": {"device": "OPENVINO2"}}
    worker._stats = {"sessions": 0}
    worker.runtime = runtime
    worker.supports_preprocessing_model = lambda _model: True
    worker._igpu_preprocessing_fit = lambda *_args, **_kwargs: True
    worker._foreground_requested = lambda: False
    worker._verified_background_model_details = lambda _model: [{"name": model, "backend": "llama.cpp-openvino"}]
    worker._npu_placement_verified = Mock(return_value=True)
    worker._verify_shared_fit_placement = lambda _row: True
    worker._paired_qwen_owner_start_evidence = lambda *_args: None
    worker._defer_gpu_start = Mock()
    worker._stop_and_release_gpu = Mock()

    assert worker._acquire_session() is True
    runtime.ensure_running.assert_called_once_with()
    runtime.prepare_model.assert_called_once_with(model, unload_others=True)
    runtime.managed_profile_status.assert_not_called()
    worker._npu_placement_verified.assert_called_once()
    assert worker._lease is True
    assert worker._stats["sessions"] == 1
    worker._defer_gpu_start.assert_not_called()
    worker._stop_and_release_gpu.assert_not_called()


def _npu_inventory_worker(inventory_rows):
    model = "gemma4:e2b-it-qat-q4_0"
    alias = _native_preprocessing_alias(model)
    endpoint = "http://127.0.0.1:12442"
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._bg_config = {
        "_preprocessing_npu": {"device": "OPENVINO2"},
        "llama_cpp": {"models": {model: {"served_model": alias, "url": endpoint}}},
    }
    probe = Mock(return_value={"complete": True, "models": inventory_rows})
    worker.runtime = SimpleNamespace(llama_cpp=SimpleNamespace(loaded_model_inventory=probe))
    return worker, model, alias, endpoint, probe


def test_npu_inventory_accepts_one_loaded_model_with_unloaded_oom_preset():
    model = "gemma4:e2b-it-qat-q4_0"
    alias = _native_preprocessing_alias(model)
    endpoint = "http://127.0.0.1:12442"
    worker, model, alias, endpoint, probe = _npu_inventory_worker([
        {
            "name": alias, "model": alias, "served_model": alias, "status": "loaded",
            "backend": "llama.cpp-sycl", "endpoint_url": endpoint,
        },
        {
            "name": "lah-oom-recovery", "model": "lah-oom-recovery",
            "served_model": "lah-oom-recovery", "status": "unloaded",
            "backend": "llama.cpp-openvino-npu", "endpoint_url": endpoint,
        },
    ])

    details = worker._verified_background_model_details(model)

    assert len(details) == 1
    assert details[0]["name"] == model
    assert details[0]["model"] == model
    assert details[0]["served_model"] == alias
    assert details[0]["backend"] == "llama.cpp-sycl"
    assert worker._npu_inventory_diagnostic == "loaded_1_unloaded_only"
    probe.assert_called_once_with(force_refresh=True)


def test_npu_inventory_reports_identity_mismatch_field_without_values():
    model = "gemma4:e2b-it-qat-q4_0"
    alias = _native_preprocessing_alias(model)
    endpoint = "http://127.0.0.1:12442"
    worker, model, _alias, _endpoint, _probe = _npu_inventory_worker([
        {
            "name": alias, "model": alias, "served_model": alias, "status": "loaded",
            "backend": "llama.cpp-openvino-npu", "endpoint_url": endpoint,
        },
    ])
    worker._bg_config["llama_cpp"]["models"][model]["url"] = "http://127.0.0.1:12443"

    assert worker._verified_background_model_details(model) == []
    assert worker._npu_inventory_diagnostic == "loaded_row_identity_mismatch:endpoint"


@pytest.mark.parametrize("extra_status", ["loaded", "loading", "failed", "unavailable", "unknown"])
def test_npu_inventory_rejects_non_dormant_extra_preset(extra_status):
    model = "gemma4:e2b-it-qat-q4_0"
    alias = _native_preprocessing_alias(model)
    endpoint = "http://127.0.0.1:12442"
    worker, model, alias, endpoint, _probe = _npu_inventory_worker([
        {
            "name": alias, "model": alias, "served_model": alias, "status": "loaded",
            "backend": "llama.cpp-openvino-npu", "endpoint_url": endpoint,
        },
        {
            "name": "other", "model": "other", "served_model": "other", "status": extra_status,
            "backend": "llama.cpp-openvino-npu", "endpoint_url": endpoint,
        },
    ])

    assert worker._verified_background_model_details(model) == []
    assert worker._npu_inventory_diagnostic.startswith("loaded_")
