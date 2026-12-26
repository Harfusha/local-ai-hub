from contextlib import nullcontext
import os
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.ollama_models import (
    ModelPreparationAdmissionRejected,
    ModelPreparationCancelled,
    OllamaModelsMixin,
)
from local_ai_hub.scheduler import AffinityScheduler


def test_pressure_refit_is_fresh_device_specific_and_hysteretic():
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(
        moe_replan_reserve_mib=lambda _model: 2048, replan_moe_model=lambda *_a, **_kw: None
    )
    scheduler.config = {"_hardware": {"gpus": [{"vendor": "nvidia", "name": "RTX"}]}}
    scheduler._moe_replan_latch = None
    sample = {"available": True, "vendor": "nvidia", "gpu_name": "RTX",
              "sample_age_seconds": 0, "vram_available_mb": 1500}
    scheduler._resource_status = lambda: sample
    sample["telemetry_stale"] = True
    assert not scheduler._moe_replan_needed("model")
    sample["telemetry_stale"] = False
    sample["gpu_name"] = "other"
    assert not scheduler._moe_replan_needed("model")
    sample["gpu_name"] = "RTX"
    assert scheduler._moe_replan_needed("model")
    assert not scheduler._moe_replan_needed("model")
    sample["vram_available_mb"] = 2100
    assert not scheduler._moe_replan_needed("model")
    sample["vram_available_mb"] = 2560
    assert not scheduler._moe_replan_needed("model")
    sample["vram_available_mb"] = 1500
    assert scheduler._moe_replan_needed("model")


def make_runtime():
    row = {
        "name": "model", "endpoint_url": "http://127.0.0.1:1234", "status": "loaded",
        "placement_observed": True, "context_length": 8192, "runner_memory_effective_state": "observed",
        "runner_memory_effective": {"context_length": 8192, "devices": [
            {"kind": "device", "name": "CUDA0", "model_bytes": 100, "context_bytes": 20,
             "compute_bytes": 10, "total_bytes": 1000, "free_bytes": 800}
        ]},
    }
    router = SimpleNamespace(
        moe_replan_reserve_mib=lambda _model: 2048,
        _managed_slot=lambda *_args: nullcontext(True),
        _entry=lambda _model: ({"context_length": 8192}, "http://127.0.0.1:1234"),
        managed_runtime=SimpleNamespace(current_device=lambda: "CUDA0"),
        _owned_exclusive_inventory_route=lambda _url: True,
        loaded_model_inventory=lambda **_kw: {"complete": True, "models": [row]},
        _quiesce_for_recovery=Mock(return_value=True), ensure_model=Mock(return_value=True),
    )
    runtime = object.__new__(OllamaModelsMixin)
    runtime.llama_cpp = router
    return runtime, router, row


def test_refit_requires_unload_then_admission_then_reload():
    runtime, router, _ = make_runtime()
    events = []
    router._quiesce_for_recovery.side_effect = lambda *_a: events.append("unload") or True
    router.ensure_model.side_effect = lambda *_a, **_kw: events.append("load") or True
    def admit():
        events.append("admit")
        return {"state": "admitted"}
    assert runtime.replan_moe_model("model", post_unload_admission=admit, should_stop=lambda: False) == ["model"]
    assert events == ["unload", "admit", "load"]


def test_refit_rejection_does_not_reload():
    runtime, router, _ = make_runtime()
    with pytest.raises(ModelPreparationAdmissionRejected) as exc:
        runtime.replan_moe_model("model", post_unload_admission=lambda: {"state": "rejected"},
                                 should_stop=lambda: False)
    assert exc.value.evicted_models == ["model"]
    router.ensure_model.assert_not_called()


def test_refit_unknown_placement_uses_ordinary_preparation():
    runtime, router, row = make_runtime()
    row["placement_observed"] = False
    runtime.prepare_model = Mock(return_value=[])
    assert runtime.replan_moe_model("model", post_unload_admission=Mock(), should_stop=lambda: False) == []
    router._quiesce_for_recovery.assert_not_called()
    runtime.prepare_model.assert_called_once()


def test_refit_cancelled_before_unload():
    runtime, router, _ = make_runtime()
    with pytest.raises(ModelPreparationCancelled):
        runtime.replan_moe_model("model", post_unload_admission=Mock(), should_stop=lambda: True)
    router._quiesce_for_recovery.assert_not_called()


@pytest.mark.parametrize("phase", ["unload", "load"])
def test_unconfirmed_refit_is_an_uncertain_failure(phase):
    runtime, router, _ = make_runtime()
    if phase == "unload":
        router._quiesce_for_recovery.return_value = False
    else:
        router.ensure_model.return_value = False
    with pytest.raises(RuntimeError, match="unconfirmed") as exc:
        runtime.replan_moe_model("model", post_unload_admission=lambda: {"state": "admitted"},
                                 should_stop=lambda: False)
    assert not isinstance(exc.value, ModelPreparationAdmissionRejected)
    if phase == "unload":
        router.ensure_model.assert_not_called()


def test_refit_does_not_reuse_old_placement_as_new_requirement():
    now = time.time()
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(
        vram_balancer=SimpleNamespace(status=lambda **_kw: {
            "available": True, "vram_total_mb": 8192, "vram_available_mb": 4096,
            "sample_age_seconds": 0, "telemetry_stale": False,
            "host_ram_total_bytes": 32 * 1024**3,
            "host_ram_available_bytes": 8 * 1024**3,
            "host_ram_sample_timestamp": now,
            **({
                "host_commit_available_bytes": 8 * 1024**3,
                "host_commit_sample_timestamp": now,
                "host_commit_sample_state": "available",
            } if os.name == "nt" else {}),
        }),
        adaptive_moe_fit_for_model=lambda *_a, **_kw: True,
    )
    scheduler._admission_estimates = lambda *_a, **_kw: (6 * 1024**3, None, None)
    assert scheduler._post_unload_vram_admission("model")["state"] == "rejected"
    assert scheduler._post_unload_vram_admission("model", adaptive_refit=True)["state"] == "admitted"
