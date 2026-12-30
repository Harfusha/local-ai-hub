import threading
import time

import pytest

from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
from local_ai_hub.monotonic_deadline import current_deadline
from local_ai_hub.scheduler import Job, SchedulerTimeoutError
from tests.test_scheduler_execution_timing import _scheduler


@pytest.mark.parametrize("explicit_event", [False, True])
def test_timeout_signals_worker_without_mutating_caller_event(tmp_path, monkeypatch, explicit_event):
    from local_ai_hub import scheduler as scheduler_module

    scheduler, _ = _scheduler(tmp_path, loaded=True)
    caller_event = threading.Event() if explicit_event else None
    started, stopped = threading.Event(), threading.Event()
    observed = {}
    origin = time.monotonic()

    class SchedulerClock:
        def __getattr__(self, name):
            return getattr(time, name)

        def monotonic(self):
            # Expire only after dispatch. The real-time watchdog bounds failures
            # where the worker never starts.
            expired = started.is_set() or time.monotonic() - origin > 20
            return origin + (1.0 if expired else 0.0)

    monkeypatch.setattr(scheduler_module, "time", SchedulerClock())

    def execute():
        event = CURRENT_REQUEST_CANCEL_EVENT.get()
        observed["deadline"] = current_deadline()
        observed["event"] = event
        started.set()
        if event is not None and event.wait(30):
            stopped.set()
        return {"success": False, "cancelled": True}

    try:
        with pytest.raises(SchedulerTimeoutError):
            scheduler.submit("model", source="benchmark", execute=execute,
                             wait_timeout=0.5, cancel_event=caller_event)
        assert started.is_set()
        assert stopped.wait(15)
        assert observed["deadline"] is not None
        assert observed["event"].is_set()
        assert caller_event is None or not caller_event.is_set()
    finally:
        scheduler.close()


def test_cancelled_switch_finishes_abandoned_waiter_and_releases_unstarted_lease(tmp_path, monkeypatch):
    scheduler, _ = _scheduler(tmp_path, loaded=True)
    cancelled = threading.Event()
    cancelled.set()
    lease = {"lease_id": "lease", "owner": "scheduler-job:1", "generation": "generation"}
    job = Job(id=1, model="other", source="test", priority=0, execute=lambda: {},
              cancel_event=cancelled, gpu_capacity_lease=lease)
    releases = []
    monkeypatch.setattr(scheduler, "release_gpu_capacity_lease", lambda *identity: releases.append(identity) or True)
    try:
        with scheduler._cond:
            scheduler._pending.append(job)
            assert not scheduler._perform_switch("other", should_stop=lambda: True)
            assert job.done.is_set() and job not in scheduler._pending
            assert job.preparation_cancelled_before_dispatch
            assert not job.gpu_outcome_unknown
            assert job.gpu_capacity_lease is None
            assert releases == [("lease", "scheduler-job:1", "generation")]
    finally:
        scheduler.close()


@pytest.mark.parametrize("uncertain", [False, True])
def test_expired_preparation_reports_no_inference_dispatch(tmp_path, uncertain):
    from local_ai_hub.ollama_models import ModelPreparationCancelled

    def prepare():
        with scheduler._cond:
            for job in scheduler._pending:
                job.deadline = time.monotonic() - 1
                job.cpu_outcome_unknown = uncertain
        raise ModelPreparationCancelled("preparation cancelled", operation_not_started=True)

    scheduler, _ = _scheduler(tmp_path, loaded=True, prepare=prepare)
    try:
        result = scheduler.submit("other", source="test", execute=lambda: pytest.fail("inference dispatched"),
                                  wait_timeout=5)
        if uncertain:
            assert result["outcome_unknown"]
            assert not result.get("operation_not_started")
        else:
            assert result["operation_not_started"] and result["request_not_sent"]
            assert result["cancelled"] and result["terminal"] and not result["retryable"]
            assert not result.get("outcome_unknown")
    finally:
        scheduler.close()


def test_shutdown_signals_detached_enqueued_worker(tmp_path):
    scheduler, _ = _scheduler(tmp_path, loaded=True)
    started, stopped = threading.Event(), threading.Event()

    def execute():
        event = CURRENT_REQUEST_CANCEL_EVENT.get()
        started.set()
        if event is not None and event.wait(30):
            stopped.set()
        return {"success": False, "cancelled": True}

    try:
        job = scheduler.enqueue("model", source="detached", execute=execute, background=False)
        assert started.wait(15)
        scheduler.close()
        assert stopped.wait(15)
        assert job.done.wait(15)
    finally:
        scheduler.close()
