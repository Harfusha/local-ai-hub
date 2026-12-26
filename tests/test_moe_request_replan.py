from contextlib import nullcontext
import os
import threading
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
from local_ai_hub.llama_cpp import LlamaCppRouter


def test_replan_decision_uses_observation_without_repeating_io():
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace()
    scheduler._resource_status = lambda: pytest.fail("repeated resource read")
    assert not scheduler._moe_replan_needed("model", {"resource": {}, "reserve": None})


def test_dispatcher_does_not_hold_queue_lock_during_moe_observation(tmp_path):
    runtime = SimpleNamespace(loaded_models=lambda: ["model"],
                              loaded_model_details=lambda **_: [{"name": "model", "context_length": 8192}],
                              prepare_model=lambda *args, **kwargs: ["model"])
    scheduler = AffinityScheduler(runtime, {"server": {"state_dir": str(tmp_path)},
                                           "scheduler": {"max_parallel": 1}})
    scheduler._admission = lambda **_: {"state": "accepted"}
    scheduler._claim_job_capacity = lambda _: True
    scheduler._claim_internal_gpu = lambda: True
    scheduler._external_gpu_blocks_scheduler = lambda: False
    entered, release = threading.Event(), threading.Event()
    results = []

    def observe(_model):
        entered.set()
        release.wait(3)
        return {}

    worker = None
    try:
        assert scheduler.submit("model", source="first", execute=lambda: {"success": True}, wait_timeout=2)["success"]
        scheduler._moe_replan_observation = observe
        worker = threading.Thread(target=lambda: results.append(scheduler.submit(
            "model", source="second", execute=lambda: {"success": True}, wait_timeout=4)))
        worker.start()
        assert entered.wait(2)
        acquired = scheduler._cond.acquire(timeout=0.5)
        if acquired:
            scheduler._cond.release()
        assert acquired, "queue lock held during ownership observation"
    finally:
        release.set()
        if worker is not None:
            worker.join(5)
        scheduler.close()
    assert results and results[0]["success"]


def test_dispatcher_refits_adaptive_moe_before_next_request(tmp_path):
    events = []
    runtime = SimpleNamespace(
        loaded_models=lambda: ["model"],
        loaded_model_details=lambda **_kwargs: [{"name": "model", "context_length": 8192}],
        prepare_model=lambda *_args, **_kwargs: ["model"],
        moe_replan_reserve_mib=lambda _model: 2048,
        moe_ram_replan_budget=lambda _model: None,
        moe_gpu_replan_enabled=lambda _model: True,
    )

    def replan(model, *, post_unload_admission, **_kwargs):
        events.append("refit")
        assert model == "model"
        admission = post_unload_admission()
        assert admission["state"] == "admitted"
        return [model]

    runtime.replan_moe_model = replan
    scheduler = AffinityScheduler(runtime, {
        "server": {"state_dir": str(tmp_path)},
        "scheduler": {"max_parallel": 1, "idle_timeout_seconds": 60},
        "_hardware": {"gpus": [{"vendor": "nvidia", "name": "RTX 5070 Ti"}]},
    })
    resource = {
        "available": True, "vendor": "nvidia", "gpu_name": "RTX 5070 Ti",
        "sample_age_seconds": 0, "telemetry_stale": False,
        "vram_total_mb": 16384, "vram_available_mb": 1500,
    }
    scheduler._active_model = "model"
    scheduler._verified_resident_model = "model"
    scheduler._active_since = time.monotonic()
    scheduler._resource_status = lambda: resource
    scheduler._admission = lambda **_kwargs: {"state": "accepted"}
    scheduler._claim_internal_gpu = lambda: True
    scheduler._external_gpu_blocks_scheduler = lambda: False
    scheduler._external_gpu_reserved = lambda: False
    scheduler._capacity_sharing_active = lambda: False
    scheduler._post_unload_vram_admission = lambda *_args, **_kwargs: events.append("admit") or {"state": "admitted"}

    try:
        result = scheduler.submit(
            "model", source="foreground", execute=lambda: events.append("generate") or {"success": True},
            wait_timeout=3,
        )
    finally:
        scheduler.close()

    assert result["success"] is True, (result.get("error"), result.get("result"), events)
    assert events == ["refit", "admit", "generate"]


def test_fixed_gpu_placement_can_refit_owned_ram_cache_only():
    router = object.__new__(LlamaCppRouter)
    router.settings = {"mode": "on"}
    router.config = {"ollama": {"enabled": False}}
    router.managed_runtime = SimpleNamespace(_moe_ram_cache_plan={
        "requested_mib": 1024, "effective_mib": 1024, "reserve_mib": 4096})
    router._entry = lambda model: ({"context_length": 8192, "n_cpu_moe": 11,
                                    "moe_cache_mib": 1024, "fit": "off"}, "http://owned") if model == "model" else None
    router._owned_exclusive_inventory_route = lambda url: url == "http://owned"
    router.adaptive_moe_fit_for_model = lambda _: False
    assert router.moe_replan_reserve_mib("model") == 2048
    assert router.moe_ram_replan_budget("model")["effective_mib"] == 1024
    assert not router.moe_gpu_replan_enabled("model")
    assert router.moe_replan_reserve_mib("other") is None
    router._owned_exclusive_inventory_route = lambda _: None
    assert router.moe_ram_replan_budget("model") is None


def test_fixed_gpu_placement_does_not_reload_for_gpu_pressure():
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(
        moe_replan_reserve_mib=lambda _: 2048, replan_moe_model=lambda *_a, **_kw: None,
        moe_gpu_replan_enabled=lambda _: False,
        moe_ram_replan_budget=lambda _: {"effective_mib": 1024, "requested_mib": 1024, "reserve_mib": 4096},
    )
    scheduler.config = {"_hardware": {"gpus": [{"vendor": "nvidia", "name": "RTX"}]}}
    scheduler._moe_replan_latch = None
    now = time.time()
    scheduler._resource_status = lambda: {"available": True, "vendor": "nvidia", "gpu_name": "RTX",
        "sample_age_seconds": 0, "vram_available_mb": 1000, "host_ram_total_bytes": 32 * 1024**3,
        "host_ram_available_bytes": 8 * 1024**3, "host_ram_sample_timestamp": now,
        "host_commit_available_bytes": 8 * 1024**3, "host_commit_sample_timestamp": now,
        "host_commit_sample_state": "available"}
    assert not scheduler._moe_replan_needed("model")


def test_host_pressure_refits_only_observed_cache_between_requests():
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(
        moe_replan_reserve_mib=lambda _: 2048,
        replan_moe_model=lambda *_a, **_kw: None,
        moe_ram_replan_budget=lambda _: {"effective_mib": 1024, "reserve_mib": 4096},
    )
    scheduler._moe_replan_latch = scheduler._moe_host_replan_latch = None
    scheduler.config = {"_hardware": {"gpus": [{"vendor": "nvidia", "name": "RTX"}]}}
    now = time.time()
    sample = {"available": True, "vendor": "nvidia", "gpu_name": "RTX", "sample_age_seconds": 0,
              "vram_available_mb": 8192, "host_ram_total_bytes": 32 * 1024**3,
              "host_ram_available_bytes": 5 * 1024**3, "host_ram_sample_timestamp": now,
              "host_commit_available_bytes": 3 * 1024**3, "host_commit_sample_timestamp": now,
              "host_commit_sample_state": "available"}
    scheduler._resource_status = lambda: sample
    sample["host_ram_sample_timestamp"] = 0
    assert not scheduler._moe_replan_needed("model")
    sample["host_ram_sample_timestamp"] = now
    if os.name != "nt":
        sample["host_ram_available_bytes"] = 3 * 1024**3
    assert scheduler._moe_replan_needed("model")
    assert not scheduler._moe_replan_needed("model")
    sample["host_ram_available_bytes"] = sample["host_commit_available_bytes"] = 8 * 1024**3
    assert not scheduler._moe_replan_needed("model")
    sample["host_ram_available_bytes"] = sample["host_commit_available_bytes"] = 3 * 1024**3
    assert scheduler._moe_replan_needed("model")
    scheduler.runtime.moe_ram_replan_budget = lambda _: {"effective_mib": 0, "reserve_mib": 4096}
    assert not scheduler._moe_replan_needed("model")


def test_host_cache_growth_requires_distinct_samples_and_cooldown():
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(
        moe_replan_reserve_mib=lambda _: 2048, replan_moe_model=lambda *_a, **_kw: None,
        moe_ram_replan_budget=lambda _: {"effective_mib": 0, "requested_mib": 1024, "reserve_mib": 4096},
    )
    scheduler.config = {"_hardware": {"gpus": [{"vendor": "nvidia", "name": "RTX"}]}}
    scheduler._moe_replan_latch = scheduler._moe_host_replan_latch = None
    scheduler._moe_host_refit_at = time.monotonic()
    now = time.time()
    sample = {"available": True, "vendor": "nvidia", "gpu_name": "RTX", "sample_age_seconds": 0,
              "vram_available_mb": 8192, "host_ram_total_bytes": 32 * 1024**3,
              "host_ram_available_bytes": 8 * 1024**3, "host_ram_sample_timestamp": now - 1,
              "host_commit_available_bytes": 8 * 1024**3, "host_commit_sample_timestamp": now,
              "host_commit_sample_state": "available"}
    scheduler._resource_status = lambda: sample
    assert not scheduler._moe_replan_needed("model")
    scheduler._moe_host_refit_at = time.monotonic() - 61
    assert not scheduler._moe_replan_needed("model")
    assert not scheduler._moe_replan_needed("model")
    sample["host_ram_sample_timestamp"] = now
    assert scheduler._moe_replan_needed("model")


@pytest.mark.parametrize("gpu", [
    {"available": False},
    {"available": True, "vendor": "intel", "integrated": True, "shared_memory": True},
])
@pytest.mark.parametrize("available", [0, 3 * 1024**3])
def test_host_pressure_does_not_require_cuda_telemetry(gpu, available):
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(
        moe_replan_reserve_mib=lambda _: None, replan_moe_model=lambda *_a, **_kw: None,
        moe_ram_replan_budget=lambda _: {"effective_mib": 1024, "reserve_mib": 4096},
    )
    scheduler.config = {}
    now = time.time()
    sample = {**gpu, "host_ram_total_bytes": 32 * 1024**3,
              "host_ram_available_bytes": available, "host_ram_sample_timestamp": now,
              "host_commit_available_bytes": available, "host_commit_sample_timestamp": now,
              "host_commit_sample_state": "available"}
    scheduler._resource_status = lambda: sample
    assert scheduler._moe_replan_needed("model")
    assert not scheduler._moe_replan_needed("model")
    sample["host_ram_sample_timestamp"] = 0
    assert not scheduler._moe_replan_needed("model")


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


def test_refit_preserves_host_pressure_cap_during_reload():
    runtime, router, _ = make_runtime()
    managed = router.managed_runtime
    managed._moe_ram_cache_plan = {"effective_mib": 1024}
    managed._plan_moe_ram_cache = lambda _: {"effective_mib": 0}
    managed._moe_ram_cache_cap_mib = None
    def load(*_args, **_kwargs):
        assert managed._moe_ram_cache_cap_mib == 0
        return True
    router.ensure_model.side_effect = load
    runtime.replan_moe_model("model", post_unload_admission=lambda: {"state": "admitted"},
                             should_stop=lambda: False)
    assert managed._moe_ram_cache_cap_mib is None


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
