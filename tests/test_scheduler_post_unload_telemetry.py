import time
from types import SimpleNamespace

import pytest

from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub.scheduler import admission_rejection_message
from local_ai_hub.vram_balancer import VRAMBalancer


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
    rows = [{"name": "target-model", "vram_bytes": 1000, "context_length": 8192}]
    scheduler.runtime.loaded_model_details = lambda **_: rows
    assert scheduler._observe_model_vram_bytes("target-model") == 1000
    assert scheduler._admission_estimates("target-model") == (None, None, True)
    rows.append({"name": "target-model", "vram_bytes": 2000, "context_length": 32768})
    assert scheduler._observe_model_vram_bytes("target-model") == 3000
    assert scheduler._admission_estimates("target-model") == (None, None, True)
    rows.pop(0)
    assert scheduler._observe_model_vram_bytes("target-model") == 2000
    assert scheduler._model_vram_bytes == {"target-model": 2000}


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
        {"name": "target-model", "vram_bytes": 1000, "context_length": 8192},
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
        {"name": "target-model", "vram_bytes": 2 * 1024**3, "context_length": 32768},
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


def test_post_unload_waits_for_actual_balancer_sample(monkeypatch):
    import local_ai_hub.vram_balancer as module

    monkeypatch.setattr(module, "get_gpu_telemetry", lambda: {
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
