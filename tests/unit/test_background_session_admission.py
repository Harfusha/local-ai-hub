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
