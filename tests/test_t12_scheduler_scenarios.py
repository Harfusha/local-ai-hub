from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from local_ai_hub.scheduler import AffinityScheduler
from tests.scheduler_fixture_support import fresh_gpu_resource


def test_auxiliary_foreground_preempts_and_releases_priority() -> None:
    import time
    scheduler = _scheduler(object())
    scheduler._foreground_generation = 0
    scheduler._foreground_preempting = False
    scheduler._background_gpu_lease = False
    observed = []
    scheduler._foreground_preempt_hook = lambda: observed.append(
        scheduler._auxiliary_foreground_count) or True
    with scheduler.auxiliary_foreground(time.perf_counter() + 2) as ready:
        assert ready
        assert scheduler._auxiliary_foreground_count == 1
        with scheduler.auxiliary_foreground(time.perf_counter() + 2) as nested_ready:
            assert nested_ready
            assert scheduler._auxiliary_foreground_count == 2
    assert scheduler._auxiliary_foreground_count == 0
    assert observed == [1, 2]


def test_auxiliary_foreground_waits_for_shared_preprocessing_to_drain() -> None:
    import threading
    import time
    scheduler = _scheduler(object())
    scheduler._foreground_generation = 0
    scheduler._foreground_preempting = False
    scheduler._background_gpu_lease = False
    scheduler._shared_preprocessing_gpu_lease = {"lease_id": "test"}
    draining = threading.Event()

    def preempt() -> bool:
        assert scheduler.foreground_shared_capacity_needs_drain()
        draining.set()
        return True

    def finish_step() -> None:
        assert draining.wait(2)
        with scheduler._cond:
            scheduler._shared_preprocessing_gpu_lease = None
            scheduler._cond.notify_all()

    scheduler._foreground_preempt_hook = preempt
    worker = threading.Thread(target=finish_step)
    worker.start()
    try:
        with scheduler.auxiliary_foreground(time.perf_counter() + 2) as ready:
            assert ready
            assert scheduler._shared_preprocessing_gpu_lease is None
    finally:
        worker.join(2)


def test_managed_load_releases_only_owned_idle_model(monkeypatch) -> None:
    import time
    from types import SimpleNamespace
    from unittest.mock import Mock
    import local_ai_hub.scheduler as scheduler_module
    from local_ai_hub.vram_balancer import VRAMBalancer

    balancer = Mock(spec=VRAMBalancer)
    balancer.status.return_value = {"free": 800}
    monkeypatch.setattr(scheduler_module, "_gpu_telemetry_freshness_reason", lambda _r: None)
    monkeypatch.setattr(scheduler_module, "_gpu_capacity_bytes", lambda r: (1000, r["free"]))
    scheduler = _scheduler(SimpleNamespace(vram_balancer=balancer))
    scheduler.config = {"llama_cpp": {"managed_with_ollama": True, "managed_model_logical": "new"}}
    scheduler._active_model = "old"
    scheduler._idle_owned_model = "old"
    scheduler._configured_model_vram_estimate = lambda _m: 500
    scheduler.expire_idle_reranker = lambda: False
    scheduler.unload_idle_model = Mock(return_value={"success": True})
    scheduler._make_room_for_managed_load("new", {"free": 200}, time.monotonic() + 5)
    scheduler.unload_idle_model.assert_called_once()
    assert scheduler.unload_idle_model.call_args.args == ("old",)
    scheduler.unload_idle_model.reset_mock()
    scheduler._idle_owned_model = None
    scheduler._make_room_for_managed_load("new", {"free": 200}, time.monotonic() + 5)
    scheduler.unload_idle_model.assert_not_called()


def test_auxiliary_foreground_rejects_unconfirmed_preemption() -> None:
    import time
    scheduler = _scheduler(object())
    scheduler._foreground_generation = 0
    scheduler._foreground_preempting = False
    scheduler._background_gpu_lease = False
    scheduler._foreground_preempt_hook = lambda: False
    with scheduler.auxiliary_foreground(time.perf_counter() + 2) as ready:
        assert not ready
    assert scheduler._auxiliary_foreground_count == 0


SCENARIOS = ("scheduler", "batch", "deadline", "overload", "cancel", "fallback")
_FRESH_GPU_TELEMETRY = {"available": True, "telemetry_stale": False, "sample_age_seconds": 0.0}


def _scheduler(runtime: Any) -> AffinityScheduler:
    scheduler = object.__new__(AffinityScheduler)
    import threading
    scheduler._cond = threading.Condition()
    scheduler._model_vram_bytes = {}
    scheduler._vram_context_gaps = {}
    scheduler.runtime = runtime
    scheduler._internal_gpu_uncertain = False
    return scheduler


def test_default_scheduler_preserves_base_estimates_without_retired_preprocessing_finetunes() -> None:
    defaults_path = Path(__file__).parents[1] / "src" / "local_ai_hub" / "defaults.toml"
    config = tomllib.loads(defaults_path.read_text(encoding="utf-8"))
    scheduler = _scheduler(object())
    scheduler.config = config

    # The old specialized identities must not retain an active reservation.
    retired = {"qwen2.5-coder-prep-v3:0.5b", "qwen2.5-coder-prep-v3:1.5b", "qwen2.5-coder-prep-v4:3b"}
    assert retired.isdisjoint(config["scheduler"]["model_vram_estimates_bytes"])
    expected_base = {
        "qwen2.5-coder:0.5b": 1266606406,
        "qwen2.5-coder:1.5b": 1266606406,
        "qwen2.5-coder:3b": 3075452435,
        "qwen3.5:4b-q4_K_M": 12 * 1024**3,
    }
    assert {model: scheduler._configured_model_vram_estimate(model) for model in expected_base} == expected_base


def test_t12_cross_model_admission_defers_to_post_unload_check() -> None:
    class Runtime:
        def supports_post_unload_admission(self, model: str) -> bool:
            return model == "target-model"

        def resource_status(self) -> dict[str, Any]:
            return {
                "available": True,
                **_FRESH_GPU_TELEMETRY,
                "pressure_level": "nominal",
                "vram_total_mb": 8192.0,
                "vram_available_mb": 1024.0,
            }

    scheduler = _scheduler(Runtime())
    scheduler.config = {
        "scheduler": {"model_vram_estimates_bytes": {"target-model": 7 * 1024**3}},
    }
    scheduler._model_vram_bytes = {"resident-model": 5 * 1024**3}
    scheduler._active_model = "resident-model"
    scheduler.unload_others = True

    admission = scheduler._admission(background=False, model="target-model")

    assert admission["state"] == "degraded"
    assert admission["reason"] == "vram_admission_deferred_until_unload"
    assert admission["vram_admission"] == "deferred"
    assert admission["vram_incremental_required_bytes"] == 7 * 1024**3


def test_t12_model_switch_uses_fresh_post_unload_vram_and_records_admission() -> None:
    import threading
    from collections import Counter
    from types import SimpleNamespace

    class Runtime:
        available_mb = 1024.0

        def supports_post_unload_admission(self, model: str) -> bool:
            return model == "target-model"

        def resource_status(self) -> dict[str, Any]:
            return {
                **_FRESH_GPU_TELEMETRY,
                "pressure_level": "nominal",
                "vram_total_mb": 8192.0,
                "vram_available_mb": self.available_mb,
            }

        def loaded_model_details(self) -> list[dict[str, Any]]:
            return []

        def prepare_model(self, model: str, *, post_unload_admission: Any, **_kwargs: Any) -> list[str]:
            del model
            events.append("unload")
            self.available_mb = 7168.0
            observed = post_unload_admission()
            events.append(f"admitted:{observed['vram_available_bytes']}")
            return ["resident-model"]

    events: list[str] = []
    runtime = Runtime()
    scheduler = _scheduler(runtime)
    scheduler._cond = threading.Condition()
    scheduler._pending = [SimpleNamespace(
        model="target-model", done=threading.Event(), cancel_event=None, deadline=None, task_strategy=None,
        background=False, execution_resource=None,
        model_switch_receipt=None, admission={}, error=None,
    )]
    scheduler._model_vram_bytes = {"resident-model": 5 * 1024**3, "target-model": 7 * 1024**3}
    scheduler._active_model = "resident-model"
    scheduler._active_since = 1.0
    scheduler._active_dispatched = 0
    scheduler._last_switch = 0.0
    scheduler._switch_sequence = 0
    scheduler._stats = Counter()
    scheduler._model_blocked_until = {}
    scheduler._model_last_error = {}
    scheduler.switch_failure_cooldown = 1.0
    scheduler.unload_others = True
    scheduler.config = {}

    assert scheduler._perform_switch("target-model") is True

    assert events == ["unload", f"admitted:{7168 * 1024**2}"]
    receipt = scheduler._pending[0].model_switch_receipt
    assert receipt["post_unload_admission"]["state"] == "admitted"
    assert receipt["post_unload_admission"]["vram_incremental_required_bytes"] == 7 * 1024**3


def test_t12_post_unload_rejection_is_reported_without_model_cooldown() -> None:
    import threading
    from collections import Counter
    from types import SimpleNamespace

    class Runtime:
        available_mb = 1024.0

        def supports_post_unload_admission(self, model: str) -> bool:
            return model == "target-model"

        def resource_status(self) -> dict[str, Any]:
            return {
                **_FRESH_GPU_TELEMETRY,
                "pressure_level": "nominal",
                "vram_total_mb": 8192.0,
                "vram_available_mb": self.available_mb,
            }

        def loaded_model_details(self) -> list[dict[str, Any]]:
            return []

        def prepare_model(self, model: str, *, post_unload_admission: Any, **_kwargs: Any) -> list[str]:
            del model
            admission = post_unload_admission()
            error = RuntimeError("post-unload admission rejected")
            error.admission = admission
            error.evicted_models = ["resident-model"]
            raise error

    runtime = Runtime()
    scheduler = _scheduler(runtime)
    scheduler._cond = threading.Condition()
    pending = SimpleNamespace(
        model="target-model", done=threading.Event(), cancel_event=None, deadline=None, task_strategy=None,
        background=False, execution_resource=None,
        model_switch_receipt=None, admission={"state": "degraded"}, error=None,
    )
    scheduler._pending = [pending]
    scheduler._model_vram_bytes = {"resident-model": 5 * 1024**3, "target-model": 7 * 1024**3}
    scheduler._active_model = "resident-model"
    scheduler._active_since = 1.0
    scheduler._active_dispatched = 0
    scheduler._last_switch = 0.0
    scheduler._switch_sequence = 0
    scheduler._stats = Counter()
    scheduler._model_blocked_until = {}
    scheduler._model_last_error = {}
    scheduler.switch_failure_cooldown = 30.0
    scheduler.unload_others = True
    scheduler.config = {"scheduler": {"model_vram_estimates_bytes": {"target-model": 7 * 1024**3}}}
    runtime.available_mb = 6 * 1024.0

    assert scheduler._perform_switch("target-model") is False

    assert pending.done.is_set()
    assert pending.admission["state"] == "rejected"
    assert pending.admission["reason"] == "vram_budget_after_unload"
    assert pending.model_switch_receipt["admission_rejected"] is True
    assert "failure" not in pending.model_switch_receipt
    assert scheduler._model_blocked_until == {}
    assert scheduler._active_model is None


def test_app_connects_vram_balancer_to_scheduler(tmp_path: Path, monkeypatch: Any) -> None:
    from local_ai_hub import app as app_module

    expected = {
        "available": True,
        "pressure_level": "nominal",
        "context_budget_factor": 1.0,
        "throttle_background": False,
        "vram_total_mb": 8192.0,
        "vram_available_mb": 6144.0,
    }

    class StubVRAMBalancer:
        def __init__(self, config: dict[str, Any]):
            del config

        def status(self) -> dict[str, Any]:
            return dict(expected)

    monkeypatch.setattr(app_module, "VRAMBalancer", StubVRAMBalancer)
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "[local_ai_hub]\n"
        "config_schema_version = 1\n\n"
        "[server]\n"
        'bind = "127.0.0.1"\n'
        "port = 11497\n"
        f"state_dir = {json.dumps(str(tmp_path / 'state'))}\n\n"
        "[prewarm]\n"
        "enabled = false\n\n"
        "[observability]\n"
        "enabled = false\n\n"
        "[resilience]\n"
        "watchdog_enabled = false\n",
        encoding="utf-8",
    )

    app = app_module.LocalAIApp(str(config_path))
    try:
        assert app.scheduler._resource_status() == expected
    finally:
        app.close()


def test_t12_scheduler_seeds_startup_vram_for_loaded_models() -> None:
    class Runtime:
        def loaded_model_details(self, *, deadline: float | None = None) -> list[dict[str, Any]]:
            return [
                {"name": "resident-model", "context_length": 8192, "vram_bytes": 1_234_567, "placement_observed": True},
                {"name": "second-resident", "context_length": 8192, "vram_bytes": 2_345_678, "placement_observed": True},
            ]

        def loaded_models(self) -> list[str]:
            return ["resident-model", "second-resident"]

    scheduler = AffinityScheduler(Runtime(), {"scheduler": {"max_loaded_models": 2}, "models": {}})
    try:
        assert scheduler._model_vram_bytes == {
            "resident-model": 1_234_567,
            "second-resident": 2_345_678,
        }
    finally:
        scheduler.close()


def test_t12_scheduler_adapter_preserves_safe_missing_measurement_names() -> None:
    class Runtime:
        def run_benchmark_scenario(self, **kwargs: Any) -> dict[str, Any]:
            del kwargs
            return {
                "success": False,
                "scenario": "scheduler",
                "status": "unmeasured",
                "metrics": {},
                "missing_fields": ["vram_admission", "batch_bucket"],
            }

    scheduler = _scheduler(Runtime())
    result = scheduler.run_benchmark_scenario(
        name="scheduler",
        contract={"scenario": "scheduler", "required_fields": ["vram_admission"]},
    )

    assert result["success"] is False
    assert result["error_type"] == "scenario_measurement_missing"
    assert result["missing_fields"] == ["batch_bucket", "vram_admission"]


def test_t12_scheduler_admission_reports_observed_vram_budget() -> None:
    class Runtime:
        def __init__(self, *, pressure: str, available_mb: float, throttle: bool) -> None:
            self.pressure = pressure
            self.available_mb = available_mb
            self.throttle = throttle

        def resource_status(self) -> dict[str, Any]:
            return {
                "available": True,
                **_FRESH_GPU_TELEMETRY,
                "pressure_level": self.pressure,
                "context_budget_factor": 1.0,
                "throttle_background": self.throttle,
                "vram_total_mb": 8192.0,
                "vram_available_mb": self.available_mb,
            }

    accepted_scheduler = _scheduler(Runtime(pressure="nominal", available_mb=4096.0, throttle=False))
    accepted_scheduler.config = {"scheduler": {}}
    accepted_scheduler._model_vram_bytes = {"target-model": 3 * 1024 * 1024 * 1024}
    accepted_scheduler._active_model = None
    accepted_scheduler.unload_others = False
    accepted = accepted_scheduler._admission(background=False, model="target-model")

    assert accepted["vram_admission"] == "admitted"
    assert accepted["vram_budget_bytes"] == 8192 * 1024 * 1024
    assert accepted["vram_available_bytes"] == 4096 * 1024 * 1024
    assert accepted["vram_admission_budget_bytes"] == 4096 * 1024 * 1024
    assert accepted["vram_incremental_required_bytes"] == 3 * 1024 * 1024 * 1024
    assert accepted["vram_estimate_source"] == "measured"

    rejected_scheduler = _scheduler(Runtime(pressure="nominal", available_mb=512.0, throttle=False))
    rejected_scheduler.config = {"scheduler": {}}
    rejected_scheduler._model_vram_bytes = {"target-model": 3 * 1024 * 1024 * 1024}
    rejected_scheduler._active_model = None
    rejected_scheduler.unload_others = False
    rejected = rejected_scheduler._admission(background=False, model="target-model")

    assert rejected["state"] == "rejected"
    assert rejected["reason"] == "vram_budget"
    assert rejected["vram_admission"] == "rejected"


def test_t12_model_switch_admission_does_not_overstate_measured_reclaimable_vram() -> None:
    class Runtime:
        def resource_status(self) -> dict[str, Any]:
            return {
                "available": True,
                **_FRESH_GPU_TELEMETRY,
                "pressure_level": "critical",
                "context_budget_factor": 0.25,
                "throttle_background": False,
                "vram_total_mb": 8188.0,
                "vram_available_mb": 1020.0,
            }

    scheduler = _scheduler(Runtime())
    scheduler.config = {
        "scheduler": {
            "model_vram_estimates_bytes": {
                "qwen3.5:9b": 6_096_900_060,
                "qwen2.5-coder:7b": 6_853_448_695,
            },
        },
    }
    scheduler._active_model = "qwen3.5:9b"
    scheduler._model_vram_bytes = {"qwen3.5:9b": 5_542_636_418}
    scheduler.unload_others = True

    admission = scheduler._admission(background=False, model="qwen2.5-coder:7b")

    assert admission["state"] in {"rejected", "degraded"}
    assert admission["vram_admission"] == "rejected"
    assert admission["vram_admission_budget_bytes"] == 1020 * 1024 * 1024
    assert admission["vram_admission_budget_bytes"] < admission["vram_incremental_required_bytes"]


def test_t12_scheduler_uses_explicit_cold_model_vram_estimate() -> None:
    class Runtime:
        def __init__(self, available_mb: float) -> None:
            self.available_mb = available_mb

        def resource_status(self) -> dict[str, Any]:
            return {
                "available": True,
                **_FRESH_GPU_TELEMETRY,
                "pressure_level": "nominal",
                "context_budget_factor": 1.0,
                "throttle_background": False,
                "vram_total_mb": 8192.0,
                "vram_available_mb": self.available_mb,
            }

    estimate = 3 * 1024 * 1024 * 1024
    accepted_scheduler = _scheduler(Runtime(available_mb=4096.0))
    accepted_scheduler.config = {
        "scheduler": {"model_vram_estimates_bytes": {"target-model": estimate}},
    }
    accepted_scheduler._model_vram_bytes = {}
    accepted_scheduler._active_model = None
    accepted_scheduler.unload_others = False
    accepted = accepted_scheduler._admission(background=False, model="target-model")

    assert accepted["vram_admission"] == "admitted"
    assert accepted["vram_estimate_source"] == "configured"
    assert accepted["vram_incremental_required_bytes"] == estimate

    rejected_scheduler = _scheduler(Runtime(available_mb=2048.0))
    rejected_scheduler.config = accepted_scheduler.config
    rejected_scheduler._model_vram_bytes = {}
    rejected_scheduler._active_model = None
    rejected_scheduler.unload_others = False
    rejected = rejected_scheduler._admission(background=False, model="target-model")

    assert rejected["state"] == "rejected"
    assert rejected["reason"] == "vram_budget"
    assert rejected["vram_estimate_source"] == "configured"


def test_t12_scheduler_does_not_count_unobserved_configured_resident_vram_as_reclaimable() -> None:
    class Runtime:
        def resource_status(self) -> dict[str, Any]:
            return {
                "available": True,
                **_FRESH_GPU_TELEMETRY,
                "pressure_level": "nominal",
                "context_budget_factor": 1.0,
                "throttle_background": False,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 1024.0,
            }

    resident_estimate = 4 * 1024 * 1024 * 1024
    target_estimate = 5 * 1024 * 1024 * 1024
    scheduler = _scheduler(Runtime())
    scheduler.config = {
        "scheduler": {
            "model_vram_estimates_bytes": {
                "resident-model": resident_estimate,
                "target-model": target_estimate,
            },
        },
    }
    scheduler._model_vram_bytes = {}
    scheduler._active_model = "resident-model"
    scheduler.unload_others = True

    admission = scheduler._admission(background=False, model="target-model")

    assert admission["vram_admission_budget_bytes"] == 1024 * 1024 * 1024
    assert admission["vram_incremental_required_bytes"] == target_estimate
    assert admission["vram_admission"] == "rejected"
    assert admission["vram_estimate_source"] == "configured"


def test_t12_scheduler_labels_unestimated_cold_model_without_fabricated_size() -> None:
    class Runtime:
        def resource_status(self) -> dict[str, Any]:
            return {
                "available": True,
                **_FRESH_GPU_TELEMETRY,
                "pressure_level": "nominal",
                "context_budget_factor": 1.0,
                "throttle_background": False,
                "vram_total_mb": 8192.0,
                "vram_available_mb": 4096.0,
            }

    scheduler = _scheduler(Runtime())
    scheduler.config = {"scheduler": {}}
    scheduler._model_vram_bytes = {}
    scheduler._active_model = None
    scheduler.unload_others = False

    admission = scheduler._admission(background=False, model="unknown-model")

    assert admission["vram_admission"] == "unknown"
    assert admission["vram_estimate_source"] == "unknown"
    assert admission["vram_admission_budget_bytes"] == 4096 * 1024 * 1024
    assert "vram_incremental_required_bytes" not in admission


def test_t12_scheduler_observes_loaded_model_vram_bytes() -> None:
    class Runtime:
        def loaded_model_details(self, *, should_stop=None, deadline=None) -> list[dict[str, Any]]:
            return [
                {"name": "other-model", "vram_bytes": 512, "placement_observed": True},
                {"name": "target-model", "vram_bytes": 1024, "placement_observed": True},
                {"name": "TARGET-MODEL", "vram_bytes": 2048, "placement_observed": True},
            ]

    scheduler = _scheduler(Runtime())

    measured = scheduler._observe_model_vram_bytes("target-model", should_stop=None, deadline=None)

    assert measured == 1024
    assert scheduler._observe_model_vram_bytes("TARGET-MODEL") == 2048


def test_t12_scheduler_observes_vram_from_facade_without_optional_keywords() -> None:
    class Runtime:
        def loaded_model_details(self, *, deadline: float | None = None) -> list[dict[str, Any]]:
            return [{"name": "target-model", "vram_bytes": 2048, "placement_observed": True}]

    scheduler = _scheduler(Runtime())

    measured = scheduler._observe_model_vram_bytes("target-model", should_stop=None, deadline=None)

    assert measured == 2048


def test_t12_scheduler_treats_zero_vram_report_as_unmeasured() -> None:
    class Runtime:
        def loaded_model_details(self, *, should_stop=None, deadline=None) -> list[dict[str, Any]]:
            return [{"name": "target-model", "vram_bytes": 0, "placement_observed": True}]

    scheduler = _scheduler(Runtime())

    measured = scheduler._observe_model_vram_bytes("target-model", should_stop=None, deadline=None)

    assert measured is None


def test_t12_scheduler_scenario_hook_forwards_measured_metrics_for_all_cases() -> None:
    class Runtime:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any], Any]] = []

        def run_benchmark_scenario(self, *, name: str, contract: dict[str, Any], scheduler: Any) -> dict[str, Any]:
            self.calls.append((name, contract, scheduler))
            return {
                "scenario": name,
                "status": "measured",
                "metrics": {
                    "observed_value": {"scenario": name, "count": 2},
                    "unrequested_payload": "must not escape",
                },
                "receipt_id": f"fixture-receipt-{name}",
            }

    runtime = Runtime()
    scheduler = _scheduler(runtime)

    for name in SCENARIOS:
        contract = {
            "scenario": name,
            "required_fields": ["observed_value"],
            "concurrency_limit": 2,
            "quality_floor_pct": 80.0,
        }
        result = scheduler.run_benchmark_scenario(name=name, contract=contract)

        assert result == {
            "success": True,
            "observed_value": {"scenario": name, "count": 2},
            "receipt_id": f"fixture-receipt-{name}",
        }

    assert [name for name, _, _ in runtime.calls] == list(SCENARIOS)
    assert all(owner is scheduler for _, _, owner in runtime.calls)


def test_t12_scheduler_scenario_hook_fails_closed_without_runtime_executor() -> None:
    scheduler = _scheduler(object())

    result = scheduler.run_benchmark_scenario(
        name="scheduler",
        contract={"scenario": "scheduler", "required_fields": ["queue_age_ms"]},
    )

    assert result.get("success") is False
    assert "queue_age_ms" not in result
    assert "receipt_id" not in result


def test_t12_scheduler_scenario_hook_rejects_unmeasured_or_incomplete_receipts() -> None:
    invalid_results = (
        {
            "scenario": "scheduler",
            "status": "planned",
            "metrics": {"queue_age_ms": 12.0},
            "receipt_id": "fixture-not-measured",
        },
        {
            "scenario": "scheduler",
            "status": "measured",
            "metrics": {"other": 12.0},
            "receipt_id": "fixture-missing-metric",
        },
        {
            "scenario": "scheduler",
            "status": "measured",
            "metrics": {"queue_age_ms": 12.0},
            "receipt_id": "  ",
        },
    )

    class Runtime:
        def __init__(self) -> None:
            self.result: dict[str, Any] = {}

        def run_benchmark_scenario(self, *, name: str, contract: dict[str, Any], scheduler: Any) -> dict[str, Any]:
            return self.result

    runtime = Runtime()
    scheduler = _scheduler(runtime)
    contract = {"scenario": "scheduler", "required_fields": ["queue_age_ms"]}

    for runtime.result in invalid_results:
        result = scheduler.run_benchmark_scenario(name="scheduler", contract=contract)
        assert result.get("success") is False
        assert "queue_age_ms" not in result
        assert "receipt_id" not in result


def test_t12_scheduler_scenario_hook_rejects_unknown_scenario_before_runtime_call() -> None:
    class Runtime:
        called = False

        def run_benchmark_scenario(self, *, name: str, contract: dict[str, Any], scheduler: Any) -> dict[str, Any]:
            self.called = True
            return {}

    runtime = Runtime()
    result = _scheduler(runtime).run_benchmark_scenario(
        name="not-a-t12-scenario",
        contract={"scenario": "not-a-t12-scenario", "required_fields": ["value"]},
    )

    assert result.get("success") is False
    assert runtime.called is False


def test_t12_scheduler_scenario_hook_keeps_requested_fields_when_runtime_mutates_contract() -> None:
    class Runtime:
        def run_benchmark_scenario(self, *, name: str, contract: dict[str, Any], scheduler: Any) -> dict[str, Any]:
            contract["required_fields"][:] = ["unrequested_payload"]
            return {
                "scenario": name,
                "status": "measured",
                "metrics": {
                    "queue_age_ms": 12.0,
                    "unrequested_payload": "must not escape",
                },
                "receipt_id": "fixture-mutation-receipt",
            }

    result = _scheduler(Runtime()).run_benchmark_scenario(
        name="scheduler",
        contract={"scenario": "scheduler", "required_fields": ["queue_age_ms"]},
    )

    assert result == {
        "success": True,
        "queue_age_ms": 12.0,
        "receipt_id": "fixture-mutation-receipt",
    }


def test_t12_scheduler_close_signals_running_job_cancellation() -> None:
    import threading
    from local_ai_hub.scheduler import SchedulerCancelledError

    class Runtime:
        def resource_status(self) -> dict[str, Any]:
            return fresh_gpu_resource()

        def loaded_model_details(self, *, deadline: float | None = None) -> list[dict[str, Any]]:
            return [{"name": "fast", "context_length": 131072}]

        def loaded_models(self) -> list[str]:
            return ["fast"]

        def cache_stats(self) -> dict[str, int]:
            return {}

    started = threading.Event()
    cancel_event = threading.Event()
    worker_cancelled = threading.Event()
    release_worker = threading.Event()
    scheduler = AffinityScheduler(
        Runtime(),
        {
            "models": {"fast_code": "fast"},
            "scheduler": {"max_parallel": 1},
            "resilience": {"scheduler_wait_timeout_seconds": 5},
        },
    )
    outcome: list[dict[str, Any]] = []

    def execute() -> dict[str, Any]:
        started.set()
        if cancel_event.wait(2):
            worker_cancelled.set()
        release_worker.wait(2)
        return {"success": False}

    def submit() -> None:
        try:
            outcome.append(scheduler.submit(
                "fast", source="test", execute=execute, cancel_event=cancel_event
            ))
        except SchedulerCancelledError as exc:
            outcome.append({"cancelled": True, "state": exc.state})

    caller = threading.Thread(target=submit)
    closed = False
    try:
        caller.start()
        assert started.wait(1)
        scheduler.close()
        closed = True
        assert cancel_event.is_set()
        assert worker_cancelled.wait(1)
        caller.join(1)
        assert not caller.is_alive()
        assert outcome == [{"cancelled": True, "state": "running"}]
    finally:
        cancel_event.set()
        release_worker.set()
        if not closed:
            scheduler.close()
        caller.join(1)


def test_t12_preempt_hook_obeys_caller_deadline_before_dispatch() -> None:
    import threading

    from local_ai_hub.scheduler import SchedulerTimeoutError

    class Runtime:
        def resource_status(self) -> dict[str, Any]:
            return fresh_gpu_resource()

        def loaded_model_details(self, *, deadline: float | None = None) -> list[dict[str, Any]]:
            return [{"name": "fast", "context_length": 131072}]

        def loaded_models(self) -> list[str]:
            return ["fast"]

        def cache_stats(self) -> dict[str, int]:
            return {}

    hook_started = threading.Event()
    release_hook = threading.Event()
    execution_started = threading.Event()
    outcome: list[dict[str, Any]] = []
    scheduler = AffinityScheduler(
        Runtime(),
        {"models": {"fast_code": "fast"}, "scheduler": {"max_parallel": 1}},
    )

    def preempt() -> None:
        hook_started.set()
        release_hook.wait(2)

    scheduler.set_foreground_preempt_hook(preempt)

    def submit() -> None:
        try:
            result = scheduler.submit(
                "fast", source="deadline-preempt", execute=lambda: execution_started.set() or {"success": True},
                wait_timeout=0.05,
            )
            outcome.append({"result": result})
        except SchedulerTimeoutError as exc:
            outcome.append({"timed_out": True, "state": exc.state})

    caller = threading.Thread(target=submit)
    caller.start()
    try:
        assert hook_started.wait(1)
        caller.join(0.5)
        assert not caller.is_alive(), "caller deadline must bound the preempt hook wait"
        assert outcome == [{"timed_out": True, "state": "pending"}]
        assert not execution_started.is_set(), "foreground execution must wait for preemption"
    finally:
        release_hook.set()
        caller.join(1)
        scheduler.close()


def test_t12_active_cancel_keeps_worker_admission_until_child_exits() -> None:
    import threading

    from local_ai_hub.scheduler import SchedulerCancelledError

    class Runtime:
        def __init__(self) -> None:
            self.prepared: list[str] = []

        def resource_status(self) -> dict[str, Any]:
            return fresh_gpu_resource()

        def loaded_model_details(self, *, deadline: float | None = None) -> list[dict[str, Any]]:
            assert deadline is not None
            return [{"name": "fast", "context_length": 131072}]

        def loaded_models(self) -> list[str]:
            return ["fast"]

        def cache_stats(self) -> dict[str, int]:
            return {}

        def prepare_model(self, model: str, **_kwargs: Any) -> list[str]:
            self.prepared.append(model)
            return []

    runtime = Runtime()
    scheduler = AffinityScheduler(
        runtime,
        {
            "models": {"fast_code": "fast"},
            "scheduler": {"max_parallel": 1},
            "resilience": {"scheduler_wait_timeout_seconds": 5},
        },
    )
    with scheduler._cond:
        scheduler._active_model = "fast"

    first_started = threading.Event()
    release_first = threading.Event()
    cancel_first = threading.Event()
    second_started = threading.Event()
    first_outcome: list[dict[str, Any]] = []
    second_outcome: list[dict[str, Any]] = []

    def first_execute() -> dict[str, Any]:
        first_started.set()
        release_first.wait(2)
        return {"success": True}

    def first_submit() -> None:
        try:
            first_outcome.append(
                scheduler.submit(
                    "fast", source="child-inference", execute=first_execute,
                    wait_timeout=5, cancel_event=cancel_first,
                )
            )
        except SchedulerCancelledError as exc:
            first_outcome.append({"cancelled": True, "state": exc.state})

    def second_execute() -> dict[str, Any]:
        second_started.set()
        return {"success": True}

    def second_submit() -> None:
        second_outcome.append(
            scheduler.submit("fast", source="next-inference", execute=second_execute, wait_timeout=5)
        )

    first_caller = threading.Thread(target=first_submit)
    second_caller = threading.Thread(target=second_submit)
    try:
        first_caller.start()
        assert first_started.wait(1)
        cancel_first.set()
        first_caller.join(1)
        assert not first_caller.is_alive()
        assert first_outcome == [{"cancelled": True, "state": "running"}]

        with scheduler._cond:
            assert scheduler._inflight == 1
            assert scheduler.prewarm("replacement") is False
        assert runtime.prepared == []

        second_caller.start()
        assert second_caller.is_alive()
        assert not second_started.wait(0.1)
        with scheduler._cond:
            assert scheduler._inflight == 1
            assert scheduler.prewarm("replacement") is False
        assert runtime.prepared == []

        release_first.set()
        assert second_started.wait(1)
        second_caller.join(1)
        assert not second_caller.is_alive()
        assert second_outcome[0]["success"] is True
    finally:
        cancel_first.set()
        release_first.set()
        scheduler.close()
        first_caller.join(1)
        second_caller.join(1)


def test_t12_cancelled_dispatched_job_does_not_start_execute() -> None:
    import threading
    from local_ai_hub.scheduler import Job

    started: list[bool] = []
    cancel = threading.Event()
    cancel.set()
    job = Job(
        id=1,
        model="fixture-model",
        source="test",
        priority=5,
        execute=lambda: (started.append(True) or {"success": True}),
        cancel_event=cancel,
    )
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._stats = {"completed": 0, "failed": 0, "background_completed": 0, "background_failed": 0}
    scheduler._inflight = 1
    scheduler._inflight_jobs = {job.id: job}
    scheduler._inflight_background = 0
    scheduler._last_foreground_activity = 0.0
    scheduler._active_model = None

    scheduler._run_job(job)

    assert started == []
    assert job.done.is_set()
