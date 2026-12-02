from __future__ import annotations

import contextvars
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from local_ai_hub.scheduler import AffinityScheduler, current_execution_timing
from tests.scheduler_fixture_support import fresh_gpu_resource


def _scheduler(tmp_path, *, loaded=False, prepare=None, parallel=1):
    prepared = []

    def prepare_model(model, **_kwargs):
        prepared.append(model)
        if prepare is not None:
            prepare()
        else:
            time.sleep(0.01)
        return []

    runtime = SimpleNamespace(
        loaded_models=lambda: ["model"] if loaded else [],
        loaded_model_details=lambda: [{"name": "model", "context_length": 1_000_000}] if loaded else [],
        prepare_model=prepare_model, resource_status=fresh_gpu_resource,
    )
    scheduler = AffinityScheduler(runtime, {"server": {"state_dir": str(tmp_path)},
                                            "scheduler": {"max_parallel": parallel}})
    scheduler.model_policy.parallel_limit = lambda _model: parallel
    return scheduler, prepared


def _record_timing():
    return {"success": True, "timing": current_execution_timing()}


def test_scheduler_charges_preparation_once_then_records_verified_warm_residency(tmp_path):
    scheduler, prepared = _scheduler(tmp_path)
    caller_marker = contextvars.ContextVar("caller_marker", default="empty")
    caller_marker.set("retained caller context")

    def first_callback():
        assert caller_marker.get() == "retained caller context"
        snapshot = current_execution_timing()
        snapshot["queue_ms"] = -100
        return _record_timing()

    try:
        first = scheduler.submit("model", source="test", execute=first_callback, wait_timeout=3)["timing"]
        second = scheduler.submit("model", source="test", execute=_record_timing, wait_timeout=3)["timing"]
        assert first["load_state"] == "cold" and first["preparation_ms"] > 0
        assert second["load_state"] == "warm" and second["preparation_ms"] == 0
        assert first["queue_ms"] >= 0 and second["queue_ms"] >= 0
        assert first["concurrency"] == second["concurrency"] == 1
        assert first["job_id"] != second["job_id"] and prepared == ["model"]
        assert current_execution_timing() is None
    finally:
        scheduler.close()


def test_verified_external_resident_and_completed_prewarm_are_warm(tmp_path):
    scheduler, prepared = _scheduler(tmp_path / "resident", loaded=True)
    try:
        resident = scheduler.submit("model", source="test", execute=_record_timing, wait_timeout=3)["timing"]
        assert resident["load_state"] == "warm" and resident["preparation_ms"] == 0 and prepared == []
    finally:
        scheduler.close()
    scheduler, prepared = _scheduler(tmp_path / "prewarm")
    try:
        assert scheduler.prewarm("model")
        warmed = scheduler.submit("model", source="test", execute=_record_timing, wait_timeout=3)["timing"]
        assert warmed["load_state"] == "warm" and warmed["preparation_ms"] == 0 and prepared == ["model"]
    finally:
        scheduler.close()


def test_queued_cohort_shares_preparation_cost_but_has_separate_physical_callbacks(tmp_path):
    preparing, release = threading.Event(), threading.Event()

    def prepare():
        preparing.set()
        assert release.wait(3)

    scheduler, prepared = _scheduler(tmp_path, prepare=prepare)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(scheduler.submit, "model", source="test", execute=_record_timing, wait_timeout=3)
            try:
                assert preparing.wait(2)
                second = scheduler.enqueue("model", source="test", execute=_record_timing, background=False)
            finally:
                release.set()
            first_result = first.result(timeout=3)
        assert second.done.wait(3)
        values = [first_result["timing"], second.result["timing"]]
        assert [value["load_state"] for value in values] == ["cold", "warm"]
        assert values[0]["preparation_ms"] > 0 and values[1]["preparation_ms"] == 0
        assert prepared == ["model"]
    finally:
        release.set()
        scheduler.close()


def test_overlapping_physical_callbacks_report_peak_concurrency_in_owned_context(tmp_path):
    scheduler, _ = _scheduler(tmp_path, loaded=True, parallel=2)
    overlap = threading.Barrier(2)

    def execute():
        overlap.wait(timeout=3)
        return _record_timing()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(scheduler.submit, "model", source="test", execute=execute, wait_timeout=3)
                       for _ in range(2)]
            results = [future.result(timeout=4)["timing"] for future in futures]
        assert all(row["load_state"] == "warm" and row["concurrency"] == 2 for row in results)
        assert current_execution_timing() is None
    finally:
        scheduler.close()


def test_live_dispatch_uses_existing_priority_selector_instead_of_queue_insertion_order(tmp_path):
    scheduler, _ = _scheduler(tmp_path, loaded=True)
    entered, release = threading.Event(), threading.Event()
    order = []

    def occupied():
        entered.set()
        assert release.wait(3)
        return {"success": True}

    def execute(name):
        order.append(name)
        return {"success": True}

    try:
        first = scheduler.enqueue("model", source="test", execute=occupied, background=False)
        assert entered.wait(2)
        low = scheduler.enqueue("model", source="test", execute=lambda: execute("low"), priority=1, background=False)
        high = scheduler.enqueue("model", source="test", execute=lambda: execute("high"), priority=8, background=False)
        release.set()
        assert first.done.wait(3) and low.done.wait(3) and high.done.wait(3)
        assert order == ["high", "low"]
    finally:
        release.set()
        scheduler.close()
