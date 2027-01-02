import time
from types import SimpleNamespace

import pytest

from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.scheduler import admission_rejection_message
from local_ai_hub.vram_balancer import VRAMBalancer


def test_post_unload_respects_external_gpu_leases():
    class Balancer:
        def status(self, **kwargs):
            return {"available": True, "vram_total_mb": 8192, "vram_available_mb": 4096,
                    "telemetry_stale": False, "sample_age_seconds": 0.1}

    scheduler = scheduler_with_balancer(Balancer())
    scheduler._external_gpu_store = SimpleNamespace(
        capacity_snapshot_with_reason=lambda **_: ({"leases": [{"requested_bytes": 7 * 1024**3}]}, ""))
    scheduler._model_vram_bytes = {"target-model": 2 * 1024**3}
    result = scheduler._post_unload_vram_admission("target-model")
    assert result["state"] == "rejected", result
    assert result["vram_admission_budget_bytes"] == 1024**3


@pytest.mark.parametrize("active_model", [None, "target-model"])
def test_mixed_backend_requires_admission_for_initial_or_same_name_switch(active_model):
    import threading
    from collections import Counter

    calls = []
    class Runtime:
        def supports_post_unload_admission(self, _model):
            return True
        def requires_post_unload_admission(self, _model):
            return True
        def resource_status(self):
            return {
                "available": True,
                "vram_total_mb": 8192,
                "vram_available_mb": 6144,
                "telemetry_stale": False,
                "sample_age_seconds": 0.1,
            }
        def loaded_model_details(self):
            return []
        def prepare_model(self, _model, *, post_unload_admission, **_kwargs):
            calls.append(post_unload_admission()["state"])
            return []

    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = Runtime()
    scheduler.config = {"scheduler": {"model_vram_estimates_bytes": {"target-model": 1024**3}}}
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._model_vram_bytes = {}
    scheduler._active_model = active_model
    scheduler._active_since = 1.0
    scheduler._active_dispatched = 0
    scheduler._last_switch = 0.0
    scheduler._switch_sequence = 0
    scheduler._stats = Counter()
    scheduler._internal_gpu_uncertain = False
    scheduler._internal_gpu_uncertain_since = None
    scheduler._model_blocked_until = {}
    scheduler._model_last_error = {}
    scheduler.switch_failure_cooldown = 1.0
    scheduler.unload_others = True
    assert scheduler._perform_switch("target-model") is True
    assert calls == ["admitted"]


def test_required_mixed_admission_fails_closed_without_telemetry():
    import threading
    from collections import Counter

    calls = []
    runtime = SimpleNamespace(requires_post_unload_admission=lambda _model: True,
                              supports_post_unload_admission=lambda _model: True,
                              loaded_model_details=lambda: [],
                              prepare_model=lambda *_a, **_kw: calls.append("load"))
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime, scheduler.config = runtime, {}
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._model_vram_bytes = {}
    scheduler._active_model = None
    scheduler._active_since = 1.0
    scheduler._active_dispatched = 0
    scheduler._last_switch = 0.0
    scheduler._switch_sequence = 0
    scheduler._stats = Counter()
    scheduler._internal_gpu_uncertain = False
    scheduler._internal_gpu_uncertain_since = None
    scheduler._model_blocked_until = {}
    scheduler._model_last_error = {}
    scheduler.switch_failure_cooldown = 1.0
    scheduler.unload_others = True
    assert scheduler._perform_switch("target-model") is False
    assert calls == []


@pytest.mark.parametrize("failure_kind", ["admission_rejected", "operation_not_started", "ambiguous"])
def test_preparation_result_preserves_gpu_certainty(failure_kind):
    import threading
    from collections import Counter

    class PreparationFailure(RuntimeError):
        pass

    class Runtime:
        def requires_post_unload_admission(self, _model):
            return failure_kind == "admission_rejected"

        def supports_post_unload_admission(self, _model):
            return failure_kind == "admission_rejected"

        def loaded_model_details(self):
            return []

        def resource_status(self):
            return {"available": True, "vram_total_mb": 8192, "vram_available_mb": 6144}

        def prepare_model(self, _model, *, post_unload_admission=None, **_kwargs):
            if failure_kind == "admission_rejected":
                admission = post_unload_admission()
                assert admission["operation_not_started"] is True
                assert admission["retryable"] is False
                admission.update(state="rejected", reason="capacity")
                exc = PreparationFailure("admission rejected")
                exc.admission = admission
            elif failure_kind == "ambiguous":
                raise PreparationFailure("adapter outcome unavailable")
            else:
                exc = PreparationFailure("preparation cancelled")
                exc.operation_not_started = True
                exc.preparation_cancelled = True
            raise exc

    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = Runtime()
    scheduler._post_unload_vram_admission = lambda *_a, **_kw: {
        "state": "rejected", "reason": "capacity",
    }
    scheduler.config = {}
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._model_vram_bytes = {}
    scheduler._active_model = "old-model"
    scheduler._active_since = 1.0
    scheduler._active_dispatched = 0
    scheduler._last_switch = 0.0
    scheduler._switch_sequence = 0
    scheduler._stats = Counter()
    scheduler._internal_gpu_uncertain = False
    scheduler._internal_gpu_uncertain_since = None
    scheduler._model_blocked_until = {}
    scheduler._model_last_error = {}
    scheduler._switch_not_started = False
    scheduler.switch_failure_cooldown = 1.0
    scheduler.unload_others = True

    assert scheduler._perform_switch("target-model") is False
    known_not_started = failure_kind != "ambiguous"
    assert scheduler._switch_not_started is known_not_started
    assert scheduler._internal_gpu_uncertain is not known_not_started


def scheduler_with_balancer(balancer):
    import threading

    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._vram_context_gaps = {}
    scheduler.runtime = SimpleNamespace(vram_balancer=balancer)
    scheduler.config = {
        "scheduler": {"model_vram_estimates_bytes": {"target-model": 1024**3}},
    }
    scheduler._model_vram_bytes = {}
    return scheduler


def test_vram_measurement_must_cover_requested_context_and_all_runners():
    scheduler = scheduler_with_balancer(None)
    scheduler.model_policy = SimpleNamespace(profile=lambda _: SimpleNamespace(num_ctx=32768))
    rows = [{"name": "target-model", "vram_bytes": 1000, "context_length": 8192, "placement_observed": True}]
    scheduler.runtime.loaded_model_details = lambda **_: rows
    assert scheduler._observe_model_vram_bytes("target-model") == 1000
    assert scheduler._admission_estimates("target-model") == (None, None, True)
    rows.append({"name": "target-model", "vram_bytes": 2000, "context_length": 32768, "placement_observed": True})
    assert scheduler._observe_model_vram_bytes("target-model") == 3000
    assert scheduler._admission_estimates("target-model") == (None, None, True)
    rows.pop(0)
    assert scheduler._observe_model_vram_bytes("target-model") == 2000
    assert scheduler._model_vram_bytes == {"target-model": 2000}


def test_background_admission_uses_its_own_calibrated_context():
    from local_ai_hub.model_policy import ModelExecutionPolicy

    scheduler = scheduler_with_balancer(None)
    scheduler.model_policy = ModelExecutionPolicy({
        "model_execution": {"background": {
            "context_tokens": 8192, "background_context_tokens": 8192,
        }},
    })
    scheduler.config["scheduler"]["model_vram_estimate_calibrations"] = {
        "target-model": {"bytes": 1024**3, "context_tokens": 8192},
    }
    scheduler._vram_context_gaps["target-model"] = "short"
    assert scheduler._admission_estimates("target-model", background=True) == (None, 1024**3, False)
    assert scheduler._admission_estimates("target-model", background=False) == (None, None, True)


def test_model_vram_calibration_uses_explicit_task_strategy_context():
    from local_ai_hub.model_policy import ModelExecutionPolicy

    scheduler = scheduler_with_balancer(None)
    scheduler.model_policy = ModelExecutionPolicy({
        "model_execution": {
            "fast": {"context_tokens": 8192, "large_context_tokens": 8192},
            "smart": {"context_tokens": 16384, "large_context_tokens": 16384},
        },
    })
    scheduler.config["scheduler"]["model_vram_estimate_calibrations"] = {
        "target-model": {"bytes": 1024**3, "context_tokens": 8192},
    }

    assert scheduler._admission_estimates("target-model", task_strategy="fast") == (
        None, 1024**3, False,
    )
    assert scheduler._admission_estimates("target-model", task_strategy="smart") == (
        None, None, True,
    )


def test_post_unload_rejects_unscoped_estimate_after_small_context_sample():
    class Balancer:
        def status(self, **kwargs):
            return {
                "available": True,
                "vram_total_mb": 8192,
                "vram_available_mb": 4096,
                "telemetry_stale": False,
                "sample_age_seconds": 0.1,
            }

    scheduler = scheduler_with_balancer(Balancer())
    scheduler.model_policy = SimpleNamespace(
        profile=lambda _: SimpleNamespace(num_ctx=32768),
    )
    scheduler.runtime.loaded_model_details = lambda **_: [
        {"name": "target-model", "vram_bytes": 1000, "context_length": 8192, "placement_observed": True},
    ]

    scheduler._model_vram_bytes["target-model"] = 1024**3
    scheduler.config["scheduler"]["model_vram_estimates_bytes"]["other"] = 1024**3
    assert scheduler._observe_model_vram_bytes("target-model") == 1000
    assert scheduler._post_unload_vram_admission("other")["state"] == "admitted"
    scheduler.runtime.loaded_model_details = lambda **_: []
    assert scheduler._observe_model_vram_bytes("target-model") is None
    for result in (
        scheduler._admission(background=False, model="TARGET-MODEL"),
        scheduler._post_unload_vram_admission("target-model"),
    ):
        assert result["vram_admission"] == "rejected"
        assert result["reason"] == "target_vram_estimate_unavailable"
        assert result["vram_estimate_source"] == "unknown"
        assert "vram_incremental_required_bytes" not in result

    scheduler.runtime.loaded_model_details = lambda **_: [
        {"name": "target-model", "vram_bytes": 2 * 1024**3, "context_length": 32768, "placement_observed": True},
    ]
    assert scheduler._observe_model_vram_bytes("target-model") == 2 * 1024**3
    result = scheduler._post_unload_vram_admission("target-model")
    assert result["state"] == "admitted"
    assert result["vram_incremental_required_bytes"] == 2 * 1024**3


@pytest.mark.parametrize(("name", "expected"), [
    ("qwen2.5-coder:1.5b", None),
    ("qwen2.5-coder:3b", 3075452435),
    ("QWEN2.5-CODER:7b-instruct-q4_k_m", None),
    ("qwen2.5-coder:3b-instruct-q4_K_M", 3075452435),
    ("qwen3.5:9b", 6096900060),
])
def test_configured_context_coverage_for_cold_start(name, expected):
    import tomllib
    from pathlib import Path

    class Balancer:
        def status(self, **kwargs):
            return {"available": True, "vram_total_mb": 12288, "vram_available_mb": 8192,
                    "telemetry_stale": False, "sample_age_seconds": 0.1}

    scheduler = scheduler_with_balancer(Balancer())
    scheduler.config = tomllib.loads((Path(__file__).parents[1] / "defaults.toml").read_text(encoding="utf8"))
    scheduler.model_policy = SimpleNamespace(profile=lambda _: SimpleNamespace(num_ctx=32768))
    for result in (scheduler._admission(background=False, model=name),
                   scheduler._post_unload_vram_admission(name)):
        if expected is None:
            assert result["vram_admission"] == "rejected"
            assert result["reason"] == "target_vram_estimate_unavailable"
        else:
            assert result["vram_admission"] == "admitted"
            assert result["vram_incremental_required_bytes"] == expected


def test_smaller_resident_measurement_cannot_override_configured_budget():
    class Balancer:
        def status(self, **kwargs):
            return {"available": True, "vram_total_mb": 8192, "vram_available_mb": 640,
                    "telemetry_stale": False, "sample_age_seconds": 0.1}

    scheduler = scheduler_with_balancer(Balancer())
    scheduler._model_vram_bytes["target-model"] = 512 * 1024**2
    scheduler._active_model = None
    for result in (
        scheduler._admission(background=False, model="target-model"),
        scheduler._post_unload_vram_admission("target-model"),
    ):
        assert result["vram_admission"] == "rejected"
        assert result["vram_incremental_required_bytes"] == 1024**3


@pytest.mark.parametrize("before,after,expected", [(256, 6144, "admitted"), (6144, 256, "rejected")])
def test_post_unload_bypasses_cached_gpu_capacity(monkeypatch, before, after, expected):
    from local_ai_hub import gpu_monitor, vram_balancer

    def sample(free):
        return {"available": True, "vendor": "nvidia", "gpu_name": "Test GPU",
                "vram_total_mb": 8192, "vram_used_mb": 8192 - free,
                "vram_available_mb": free, "timestamp": time.time()}

    monkeypatch.setattr(gpu_monitor, "_GPU_CACHE", sample(before))
    monkeypatch.setattr(gpu_monitor, "_GPU_CACHE_TIME", time.time())
    monkeypatch.setattr(gpu_monitor, "_nvidia_live", lambda: sample(after))
    monkeypatch.setattr(vram_balancer, "get_host_resource_telemetry", lambda: {})
    assert gpu_monitor.get_gpu_telemetry()["vram_available_mb"] == before
    result = scheduler_with_balancer(VRAMBalancer())._post_unload_vram_admission("target-model")
    assert result["state"] == expected
    assert result["vram_available_bytes"] == after * 1024**2
    assert gpu_monitor.get_gpu_telemetry()["vram_available_mb"] == after


def test_post_unload_discards_probe_started_before_unload(monkeypatch):
    import threading
    from local_ai_hub import vram_balancer

    started = threading.Event()
    release = threading.Event()
    calls = []

    def probe(*, refresh=False):
        calls.append(refresh)
        if not refresh:
            started.set()
            assert release.wait(2)
        free = 256 if refresh else 6144
        return {"available": True, "vendor": "nvidia", "gpu_name": "Test GPU",
                "vram_total_mb": 8192, "vram_used_mb": 8192 - free,
                "vram_available_mb": free, "timestamp": time.time()}

    monkeypatch.setattr(vram_balancer, "get_gpu_telemetry", probe)
    monkeypatch.setattr(vram_balancer, "get_host_resource_telemetry", lambda: {})
    balancer = VRAMBalancer()
    assert balancer.status()["telemetry_error"] == "sample_pending"
    assert started.wait(1)
    # Hold the condition until post-unload admission joins the first probe.
    with balancer._condition:
        release.set()
        result = scheduler_with_balancer(balancer)._post_unload_vram_admission(
            "target-model", deadline=time.monotonic() + 2,
        )
    assert calls == [False, True]
    assert result["reason"] == "vram_budget_after_unload"
    assert result["vram_available_bytes"] == 256 * 1024**2


def test_post_unload_waits_for_actual_balancer_sample(monkeypatch):
    import local_ai_hub.vram_balancer as module

    monkeypatch.setattr(module, "get_gpu_telemetry", lambda *, refresh: {
        "available": True, "gpu_name": "Test GPU", "vendor": "nvidia",
        "vram_total_mb": 8192.0, "vram_used_mb": 2048.0,
        "vram_available_mb": 6144.0, "timestamp": time.time(),
    })
    scheduler = scheduler_with_balancer(VRAMBalancer())

    result = scheduler._post_unload_vram_admission("target-model")

    assert result["state"] == "admitted"
    assert result["vram_available_bytes"] == 6144 * 1024**2


@pytest.mark.parametrize("sample", [
    {"available": False, "vram_total_mb": 8192.0, "vram_available_mb": 6144.0},
    {"available": False},
    {"available": "false", "vram_total_mb": 8192.0, "vram_available_mb": 6144.0},
    {"vram_total_mb": 8192.0, "vram_available_mb": 6144.0},
])
def test_post_unload_rejects_explicitly_unavailable_measurement(sample):
    class Balancer:
        def status(self, force=False):
            return dict(sample)

    result = scheduler_with_balancer(Balancer())._post_unload_vram_admission("target-model")

    assert result["state"] == "rejected"
    assert result["reason"] == "post_unload_vram_unavailable"


@pytest.mark.parametrize(
    ("telemetry", "expected_reason"),
    [
        ({"telemetry_stale": True, "sample_age_seconds": 0.2}, "vram_telemetry_stale"),
        ({"telemetry_stale": False, "sample_age_seconds": 5.1}, "vram_telemetry_stale"),
        ({"telemetry_stale": False}, "vram_telemetry_unavailable"),
        ({"telemetry_stale": None, "sample_age_seconds": 0.2}, "vram_telemetry_unavailable"),
        ({"telemetry_stale": False, "sample_age_seconds": float("nan")}, "vram_telemetry_unavailable"),
    ],
)
def test_post_unload_rejects_stale_or_unknown_sample_age(telemetry, expected_reason):
    class Balancer:
        def status(self, force=False):
            return {
                "available": True,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 7168.0,
                **telemetry,
            }

    result = scheduler_with_balancer(Balancer())._post_unload_vram_admission("target-model")

    assert result["state"] == "rejected"
    assert result["reason"] == expected_reason
    assert result["vram_admission"] == "rejected"
    assert result["vram_admission_phase"] == "post_unload"


def test_normal_admission_rejects_unavailable_capacity_even_with_retained_stale_numbers():
    class Balancer:
        def status(self, force=False):
            return {
                "available": False,
                "pressure_level": "unknown",
                "context_budget_factor": 0.25,
                "throttle_background": True,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 7168.0,
                "telemetry_stale": True,
                "telemetry_wait_timed_out": True,
            }

    result = scheduler_with_balancer(Balancer())._admission(
        background=False,
        model="target-model",
    )

    assert result["state"] == "rejected"
    assert result["reason"] == "vram_telemetry_unavailable"
    assert result["vram_admission"] == "unknown"
    assert "vram_available_bytes" not in result


def test_foreground_admission_coalesces_with_pending_gpu_sample_once():
    class Balancer:
        def __init__(self):
            self.calls = []

        def status(self, force=False, *, max_wait_seconds=None):
            self.calls.append((force, max_wait_seconds))
            if not force:
                return {
                    "available": True,
                    "pressure_level": "unknown",
                    "context_budget_factor": 0.25,
                    "throttle_background": True,
                    "vram_total_mb": 8192.0,
                    "vram_available_mb": 4096.0,
                    "telemetry_stale": True,
                    "telemetry_error": "sample_pending",
                    "sample_age_seconds": 0.1,
                }
            return {
                "available": True,
                "pressure_level": "nominal",
                "context_budget_factor": 1.0,
                "throttle_background": False,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 4096.0,
                "telemetry_stale": False,
                "sample_age_seconds": 0.1,
            }

    balancer = Balancer()
    scheduler = scheduler_with_balancer(balancer)

    result = scheduler._admission(background=False, model="target-model")

    assert result["state"] == "accepted"
    assert result["vram_admission"] == "admitted"
    assert balancer.calls == [(False, None), (True, 1.5)]


def test_pending_gpu_sample_uses_remaining_caller_budget():
    class Balancer:
        def __init__(self):
            self.calls = []

        def status(self, force=False, *, max_wait_seconds=None):
            self.calls.append((force, max_wait_seconds))
            return {
                "available": True,
                "telemetry_stale": False,
                "sample_age_seconds": 0.1,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 4096.0,
            }

    balancer = Balancer()
    scheduler = scheduler_with_balancer(balancer)
    pending = {"telemetry_error": "sample_pending"}

    result = scheduler._wait_for_pending_gpu_sample(pending, 4.0)

    assert result["telemetry_stale"] is False
    assert balancer.calls == [(True, 4.0)]


def test_foreground_join_accepts_nvidia_probe_that_finishes_after_old_wait_slice(monkeypatch):
    import threading

    from local_ai_hub import vram_balancer as vram_module

    probe_started = threading.Event()

    def delayed_gpu_probe():
        probe_started.set()
        time.sleep(1.7)
        return {
            "available": True,
            "vendor": "nvidia",
            "backend": "cuda",
            "gpu_name": "synthetic-nvidia",
            "vram_total_mb": 8192.0,
            "vram_used_mb": 1024.0,
            "vram_available_mb": 7168.0,
            "timestamp": time.time(),
        }

    monkeypatch.setattr(vram_module, "get_gpu_telemetry", delayed_gpu_probe)
    monkeypatch.setattr(vram_module, "get_host_resource_telemetry", lambda: {})
    balancer = VRAMBalancer()
    balancer._sample_wait_timeout_seconds = 3.0
    pending = balancer.status()
    assert pending["telemetry_error"] == "sample_pending"
    assert probe_started.wait(timeout=1.0)

    joined = scheduler_with_balancer(balancer)._wait_for_pending_gpu_sample(pending, 4.0)

    assert joined["available"] is True
    assert joined["telemetry_stale"] is False
    assert joined["vram_available_mb"] == 7168.0


def test_post_unload_sample_wait_uses_remaining_caller_deadline():
    class Balancer:
        def __init__(self):
            self.calls = []

        def status(self, force=False, *, max_wait_seconds=None):
            self.calls.append((force, max_wait_seconds))
            return {
                "available": True,
                "telemetry_stale": False,
                "sample_age_seconds": 0.1,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 7168.0,
            }

    balancer = Balancer()
    scheduler = scheduler_with_balancer(balancer)
    deadline = time.monotonic() + 4.0

    result = scheduler._post_unload_vram_admission("target-model", deadline=deadline)

    assert result["state"] == "admitted"
    assert balancer.calls[0][0] is True
    assert 3.9 <= balancer.calls[0][1] <= 4.0


@pytest.mark.parametrize(
    ("telemetry", "expected_reason"),
    [
        ({"telemetry_stale": True, "sample_age_seconds": 0.2}, "vram_telemetry_stale"),
        ({"telemetry_stale": False, "sample_age_seconds": 5.1}, "vram_telemetry_stale"),
        ({"telemetry_stale": False}, "vram_telemetry_unavailable"),
        ({"telemetry_stale": None, "sample_age_seconds": 0.2}, "vram_telemetry_unavailable"),
        ({"telemetry_stale": False, "sample_age_seconds": float("nan")}, "vram_telemetry_unavailable"),
        ({"telemetry_stale": False, "sample_age_seconds": "0.2"}, "vram_telemetry_unavailable"),
    ],
)
def test_normal_admission_rejects_stale_or_unknown_sample_age(telemetry, expected_reason):
    class Balancer:
        def status(self, force=False):
            return {
                "available": True,
                "pressure_level": "nominal",
                "context_budget_factor": 1.0,
                "throttle_background": False,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 7168.0,
                **telemetry,
            }

    result = scheduler_with_balancer(Balancer())._admission(
        background=False,
        model="target-model",
    )

    assert result["state"] == "rejected"
    assert result["reason"] == expected_reason
    assert result["vram_admission"] == "unknown"
    assert "vram_available_bytes" not in result


@pytest.mark.parametrize("pressure", ["high", "critical"])
@pytest.mark.parametrize("throttle_background", ["false", "", 0, None, []])
def test_normal_admission_rejects_malformed_throttle_telemetry(pressure, throttle_background):
    class Balancer:
        def status(self, force=False):
            return {
                "available": True,
                "pressure_level": pressure,
                "context_budget_factor": 0.5,
                "throttle_background": throttle_background,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 7168.0,
                "telemetry_stale": False,
                "sample_age_seconds": 0.2,
            }

    result = scheduler_with_balancer(Balancer())._admission(
        background=True,
        model="target-model",
    )

    assert result["state"] == "rejected"
    assert result["reason"] == "resource_telemetry_invalid"
    assert result["retryable"] is True


def test_admission_rejection_message_matches_reason_and_request_class():
    assert admission_rejection_message("vram_telemetry_unavailable", background=False) == (
        "VRAM telemetry unavailable; refusing model admission"
    )
    assert admission_rejection_message("resource_pressure", background=False) == (
        "resource pressure blocks foreground admission"
    )
    assert admission_rejection_message("resource_pressure", background=True) == (
        "resource pressure blocks background admission"
    )
    assert admission_rejection_message("vram_budget", background=False) == (
        "insufficient VRAM for model admission"
    )


def test_post_unload_requests_refresh_without_changing_normal_status():
    calls = []

    class Balancer:
        def status(self, force=False):
            calls.append(force)
            return {"available": False}

    scheduler = scheduler_with_balancer(Balancer())
    scheduler._resource_status()
    scheduler._post_unload_vram_admission("target-model")

    assert calls == [False, True]


def test_concurrent_cpu_counter_snapshots_are_serialized(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    import local_ai_hub.scheduler as module

    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler.runtime = object()
    scheduler._cpu_sample_lock = threading.Lock()
    scheduler._cpu_sample_previous = None
    scheduler._cpu_sample_usage = None
    first_entered = threading.Event()
    second_attempted = threading.Event()
    second_sampled = threading.Event()
    order = []

    def counters():
        if not first_entered.is_set():
            order.append("first_start")
            first_entered.set()
            assert second_attempted.wait(2)
            second_sampled.wait(0.1)
            order.append("first_end")
            return (100, 50)
        order.append("second_sample")
        second_sampled.set()
        return (200, 100)

    def second():
        second_attempted.set()
        return scheduler._cpu_resource_status()

    monkeypatch.setattr(module, "_cpu_time_counters", counters)
    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", lambda: (1024, 512))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(scheduler._cpu_resource_status)
        assert first_entered.wait(2)
        other = pool.submit(second)
        first.result(timeout=3)
        other.result(timeout=3)
    assert order == ["first_start", "first_end", "second_sample"]


@pytest.mark.parametrize(("total", "available"), [
    (None, 4096), (8192, None), (True, 4096), (8192, False),
    (float("nan"), 4096), (8192, float("inf")), (8192, -1), (0, 0),
])
def test_gpu_admission_requires_numeric_capacity_even_with_fresh_sample(total, available):
    class Balancer:
        def status(self, **kwargs):
            return {"available": True, "vram_total_mb": total, "vram_available_mb": available,
                    "telemetry_stale": False, "sample_age_seconds": 0.1}

    scheduler = scheduler_with_balancer(Balancer())
    result = scheduler._admission(background=False, model="target-model")
    assert result["state"] == "rejected"
    assert result["reason"] == "vram_telemetry_unavailable"
    assert result["vram_admission"] == "unknown"
    assert result["retryable"] is True

    post = scheduler._post_unload_vram_admission("target-model")
    assert post["state"] == "rejected"
    assert post["reason"] == "post_unload_vram_unavailable"
    scheduler._external_gpu_store = object()
    lease = scheduler.acquire_gpu_capacity_lease("test-owner", 1024)
    assert lease == {"state": "rejected", "reason": "vram_telemetry_unavailable"}


def test_post_unload_sample_respects_request_deadline_and_cancellation():
    import time
    from local_ai_hub.ollama_models import ModelPreparationCancelled

    calls = []
    cancelled = False

    class Balancer:
        def status(self, **kwargs):
            nonlocal cancelled
            calls.append(kwargs)
            cancelled = True
            return {"available": True, "vram_total_mb": 8192, "vram_available_mb": 4096,
                    "telemetry_stale": False, "sample_age_seconds": 0.1}

    scheduler = scheduler_with_balancer(Balancer())
    with pytest.raises(ModelPreparationCancelled):
        scheduler._post_unload_vram_admission(
            "target-model", should_stop=lambda: cancelled, deadline=time.monotonic() + 0.1,
        )
    assert len(calls) == 1
    assert calls[0]["force"] is True
    assert 0 <= calls[0]["max_wait_seconds"] <= 0.1
    with pytest.raises(ModelPreparationCancelled):
        scheduler._post_unload_vram_admission("target-model", should_stop=lambda: True)
    assert len(calls) == 1

def test_partial_or_unobserved_placement_invalidates_previous_measurement():
    scheduler = scheduler_with_balancer(None)
    scheduler.model_policy = SimpleNamespace(profile=lambda _: SimpleNamespace(num_ctx=8192))
    measured = {"name": "target-model", "vram_bytes": 1000, "context_length": 8192,
                "placement_observed": True}
    assert scheduler._record_profile_vram([measured]) == {"target-model": 1000}
    assert scheduler._record_profile_vram([measured, {**measured, "placement_observed": False}]) == {}
    assert scheduler._admission_estimates("target-model")[0] is None
    assert "target-model" not in scheduler._model_vram_bytes
    assert scheduler._record_profile_vram([measured, {**measured, "vram_bytes": 0}]) == {"target-model": 1000}
    assert scheduler._record_profile_vram([{**measured, "vram_bytes": 0}]) == {}
    assert scheduler._vram_context_gaps["target-model"] == "cpu_only"


@pytest.mark.parametrize("state", [
    "exact", "wrong_grant", "missing_proof", "generation_changed",
    "grant_expired", "other_owner", "dispatched", "unrelated_unknown", "release_failed",
])
def test_basalt_cleanup_releases_only_exact_current_undispatched_lease(state):
    import threading
    from collections import Counter
    from local_ai_hub.basalt_capacity import NativeCapacityGrant, current_native_capacity_grant
    from local_ai_hub.scheduler import Job

    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._stats = Counter()
    scheduler._pending = []
    scheduler._active_model = None
    scheduler._active_since = 1.0
    scheduler._active_dispatched = 0
    scheduler._last_switch = 0.0
    scheduler._switch_sequence = 0
    scheduler._internal_gpu_uncertain = state == "unrelated_unknown"
    scheduler._internal_gpu_uncertain_since = None
    scheduler._model_blocked_until = {}
    scheduler._model_last_error = {}
    scheduler._switch_not_started = False
    scheduler.switch_failure_cooldown = 1.0
    scheduler.unload_others = True
    scheduler._cpu_execution_key = lambda _: None
    scheduler._same_strategy_route = lambda *a, **k: True
    scheduler._observe_model_vram_bytes = lambda *a, **k: None
    scheduler._capacity_sharing_active = lambda: False
    scheduler._supports_post_unload_admission = lambda *a, **k: False
    scheduler.config = {}
    scheduler._external_gpu_store = None
    job = Job(id=1, model="fixture", source="fixture", priority=3, execute=lambda: pytest.fail("no generation"))
    job.gpu_capacity_lease = {"lease_id": "lease", "owner": "scheduler-job:1", "generation": "one"}
    other = {"lease_id": "other", "owner": "scheduler-job:2", "generation": "two"}
    if state == "other_owner":
        job.gpu_capacity_lease = other
    scheduler._pending.append(job)
    scheduler._preparing_gpu_job = job
    grant_current = [True]
    grant = NativeCapacityGrant("fixture", 32768, "int8", 4096, 1024, "lease",
                                lambda *a, **k: True, lambda: grant_current[0])
    wrong = NativeCapacityGrant("fixture", 32768, "int8", 4096, 1024, "lease", lambda *a, **k: True)
    scheduler._native_capacity_grant = lambda _: grant
    def prepare(model, **kwargs):
        assert current_native_capacity_grant(model) is grant
        exc = RuntimeError("fixture")
        exc.preparation_stage = "native_readiness"
        exc.preparation_reason = "owned_server_exited"
        if state != "missing_proof":
            exc.native_cleanup_grant = wrong if state == "wrong_grant" else grant
        raise exc
    scheduler.runtime = SimpleNamespace(prepare_model=prepare)
    recorded = []
    released = []
    scheduler._record_preparation_terminal_locked = lambda j, **kw: recorded.append((j, kw))
    scheduler.release_gpu_capacity_lease = lambda *identity: released.append(identity) or state != "release_failed"
    scheduler._unbound_magnitude_lease = lambda _: False
    assert scheduler._perform_switch(job.model) is False
    assert job.done.is_set() and not scheduler._pending and not scheduler._switch_not_started
    if state == "generation_changed":
        job.gpu_capacity_lease = {**job.gpu_capacity_lease, "generation": "changed"}
    if state == "grant_expired":
        grant_current[0] = False
    if state == "dispatched":
        job.dispatched_at = 1.0
    scheduler._preparing_gpu_job = None
    with scheduler._cond:
        scheduler._finish_removed_gpu_preparation_locked(job, switch_outcome_known=not scheduler._internal_gpu_uncertain)
    assert released == ([("lease", "scheduler-job:1", "one")] if state in {"exact", "release_failed"} else [])
    assert (job.gpu_capacity_lease is None) is (state == "exact")
    assert scheduler._internal_gpu_uncertain is (state != "exact")
    assert recorded[0][0] is job
    assert job.preparation_failure["generation_dispatched"] is False
