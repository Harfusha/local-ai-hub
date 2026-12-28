from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.scheduler import (
    AffinityScheduler,
    QueueFullError,
    SchedulerCancelledError,
    SchedulerTimeoutError,
)


def _scheduler(*, max_queue: int = 1) -> AffinityScheduler:
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace()
    scheduler.config = {}
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._job_id = 0
    scheduler._model_blocked_until = {}
    scheduler._model_last_error = {}
    scheduler._stats = {
        "submitted": 0,
        "background_submitted": 0,
        "queue_rejections": 0,
        "caller_timeouts": 0,
        "cancelled_pending": 0,
    }
    scheduler.max_queue = max_queue
    scheduler.default_caller_wait_timeout = 0.05
    scheduler.max_caller_wait_timeout = 0.05
    scheduler._foreground_preempt_hook = None
    scheduler._foreground_preempting = False
    scheduler._background_gpu_lease = False
    scheduler._foreground_generation = 0
    scheduler._last_foreground_activity = time.monotonic()
    scheduler._external_gpu_reserved = lambda: None
    scheduler._internal_gpu_uncertain = False
    scheduler._cpu_model_leases = {}
    scheduler._admission = lambda **_kwargs: {"state": "accepted"}
    scheduler._validated_execution_resource = lambda _model, resource: resource
    return scheduler


def _queue(scheduler: AffinityScheduler, *, source: str, background: bool, cancel_event=None):
    with scheduler._cond:
        return scheduler._queue_job_locked(
            "model",
            source=source,
            execute=lambda: {"success": True},
            priority=1 if background else 5,
            background=background,
            cancel_event=cancel_event,
        )


def test_foreground_displaces_pending_background_and_signals_cancellation() -> None:
    scheduler = _scheduler()
    cancellation = threading.Event()
    draft = _queue(scheduler, source="preprocess:draft-card", background=True, cancel_event=cancellation)

    interactive = _queue(scheduler, source="interactive", background=False)

    assert scheduler._pending == [interactive]
    assert scheduler.pending_count() == 1
    assert cancellation.is_set()
    assert draft.done.is_set()
    assert draft.error == "cancelled before dispatch to admit foreground work"
    assert scheduler._stats["cancelled_pending"] == 1


def test_full_foreground_queue_still_rejects_without_displacing_foreground() -> None:
    scheduler = _scheduler()
    existing = _queue(scheduler, source="interactive-old", background=False)

    with pytest.raises(QueueFullError) as error:
        _queue(scheduler, source="interactive-new", background=False)

    assert error.value.reason == "queue_limit"
    assert scheduler._pending == [existing]
    assert not existing.done.is_set()


def test_displaced_background_releases_gpu_capacity_lease() -> None:
    class CapacityStore:
        released = []

        def release_capacity_lease(self, lease_id: str, owner: str, generation: str) -> bool:
            self.released.append((lease_id, owner, generation))
            return True

    scheduler = _scheduler()
    store = CapacityStore()
    scheduler._external_gpu_store = store
    draft = _queue(scheduler, source="preprocess:draft-card", background=True)
    draft.gpu_capacity_lease = {"lease_id": "lease-1", "owner": "job-1", "generation": "generation-1"}

    interactive = _queue(scheduler, source="interactive", background=False)

    assert store.released == [("lease-1", "job-1", "generation-1")]
    assert draft.gpu_capacity_lease is None
    assert draft.done.is_set()
    assert scheduler._pending == [interactive]


def test_foreground_preserves_background_job_with_cpu_execution_lease() -> None:
    scheduler = _scheduler()
    draft = _queue(scheduler, source="preprocess:draft-card", background=True)
    draft.execution_resource = {"model": "cpu-model"}

    with pytest.raises(QueueFullError):
        _queue(scheduler, source="interactive", background=False)

    assert scheduler._pending == [draft]
    assert not draft.done.is_set()


def test_cancelled_interactive_wait_releases_bounded_queue_capacity() -> None:
    scheduler = _scheduler()
    cancellation = threading.Event()
    cancellation.set()
    started = time.monotonic()

    with pytest.raises(SchedulerCancelledError):
        scheduler.submit(
            "model",
            source="interactive",
            execute=lambda: {"success": True},
            wait_timeout=0.01,
            cancel_event=cancellation,
        )

    assert time.monotonic() - started < 0.25
    assert scheduler.pending_count() == 0
    # A caller cancelled before admission never enters the pending queue.
    assert scheduler._stats["cancelled_pending"] == 0
    background = _queue(scheduler, source="preprocess:draft-card", background=True)
    assert scheduler._pending == [background]


def test_interactive_wait_timeout_releases_queue_capacity() -> None:
    scheduler = _scheduler()
    started = time.monotonic()

    with pytest.raises(SchedulerTimeoutError) as timeout:
        scheduler.submit(
            "model",
            source="interactive",
            execute=lambda: {"success": True},
            wait_timeout=0.01,
        )

    assert timeout.value.state == "pending"
    assert timeout.value.wait_timeout == 0.01
    assert time.monotonic() - started < 0.25
    assert scheduler.pending_count() == 0
    assert scheduler._stats["caller_timeouts"] == 1
    background = _queue(scheduler, source="preprocess:draft-card", background=True)
    assert scheduler._pending == [background]


@pytest.mark.parametrize("state", ["pending", "dispatching", "running"])
def test_timeout_retry_metadata_reflects_dispatch_state(state: str) -> None:
    error = SchedulerTimeoutError(SimpleNamespace(id=12), state, 0.1)
    assert error.retryable is (state == "pending")
    assert error.terminal is (state == "pending")
    assert error.outcome_unknown is (state != "pending")


def test_dispatcher_displaces_queued_maintenance_for_interactive_work(tmp_path) -> None:
    scheduler = AffinityScheduler(
        SimpleNamespace(
            loaded_models=lambda: ["model"],
            loaded_model_details=lambda **_kwargs: [{"name": "model", "context_length": 131072}],
        ),
        {
            "server": {"state_dir": str(tmp_path)},
            "scheduler": {"max_parallel": 1, "max_queue": 1},
            "resilience": {"scheduler_wait_timeout_seconds": 2},
        },
    )
    scheduler._admission = lambda **_kwargs: {"state": "accepted"}
    scheduler._claim_job_capacity = lambda _job: True
    scheduler._claim_internal_gpu = lambda: True
    scheduler._external_gpu_blocks_scheduler = lambda: False
    first_started = threading.Event()
    release_first = threading.Event()
    maintenance_started = threading.Event()
    maintenance_cancel = threading.Event()
    maintenance_finished = threading.Event()
    interactive_started = threading.Event()
    first_errors: list[Exception] = []
    first_result: list[dict[str, object]] = []
    maintenance_result: list[dict[str, object]] = []
    interactive_result: list[dict[str, object]] = []

    def first_execute() -> dict[str, object]:
        first_started.set()
        assert release_first.wait(2)
        return {"success": True}

    def submit_first() -> None:
        try:
            first_result.append(scheduler.submit(
                "model", source="interactive-first", execute=first_execute, wait_timeout=2,
            ))
        except Exception as exc:
            first_errors.append(exc)

    def submit_maintenance() -> None:
        try:
            maintenance_result.append(scheduler.submit(
                "model", source="preprocess:draft-card",
                execute=lambda: maintenance_started.set() or {"success": True},
                priority=0, background=True, wait_timeout=2,
                cancel_event=maintenance_cancel,
            ))
        finally:
            maintenance_finished.set()

    def submit_interactive() -> None:
        interactive_result.append(scheduler.submit(
            "model", source="interactive", execute=lambda: interactive_started.set() or {"success": True},
            wait_timeout=2,
        ))

    first_caller = threading.Thread(target=submit_first)
    maintenance_caller = threading.Thread(target=submit_maintenance)
    interactive_caller = threading.Thread(target=submit_interactive)
    try:
        first_caller.start()
        assert first_started.wait(1), (first_errors, scheduler.status())

        maintenance_caller.start()
        pending_deadline = time.monotonic() + 1
        while scheduler.pending_count() != 1 and time.monotonic() < pending_deadline:
            time.sleep(0.005)
        assert scheduler.pending_count() == 1
        assert not maintenance_started.is_set()
        with scheduler._cond:
            maintenance_job = scheduler._pending[0]
            assert maintenance_job.cancel_event is not maintenance_cancel
            assert not maintenance_job.cancel_event.is_set()

        interactive_caller.start()
        assert maintenance_finished.wait(1)
        assert maintenance_result[0]["success"] is False
        assert maintenance_result[0]["error"] == "cancelled before dispatch to admit foreground work"
        assert maintenance_job.cancel_event.is_set()
        # Internal job cancellation must not mutate the caller-owned signal.
        assert not maintenance_cancel.is_set()
        assert not maintenance_started.is_set()
        assert not interactive_started.is_set(), "foreground waits for active work to leave the worker"

        release_first.set()
        assert interactive_started.wait(1)
        first_caller.join(1)
        interactive_caller.join(1)
        assert not first_caller.is_alive()
        assert not interactive_caller.is_alive()
        assert first_result[0]["success"] is True
        assert interactive_result[0]["success"] is True
        assert scheduler.pending_count() == 0
    finally:
        release_first.set()
        scheduler.close()
        for caller in (first_caller, maintenance_caller, interactive_caller):
            if caller.ident is not None:
                caller.join(1)


def test_displaced_job_keeps_gpu_lease_until_preparation_finishes() -> None:
    scheduler = _scheduler()
    releases = []
    scheduler.release_gpu_capacity_lease = lambda *args: releases.append(args) or True
    draft = _queue(scheduler, source="preprocess:draft-card", background=True)
    draft.gpu_capacity_lease = {"lease_id": "lease", "owner": "job", "generation": "generation"}
    scheduler._preparing_gpu_job = draft
    interactive = _queue(scheduler, source="interactive", background=False)
    assert scheduler._pending == [interactive] and draft.done.is_set()
    assert releases == [] and draft.gpu_capacity_lease is not None
    scheduler._preparing_gpu_job = None
    scheduler._release_unstarted_gpu_capacity_locked(draft)
    assert releases == [("lease", "job", "generation")]
    assert draft.gpu_capacity_lease is None
