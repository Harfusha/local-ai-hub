import threading

import pytest

from local_ai_hub.scheduler import AffinityScheduler, Job


@pytest.mark.parametrize(
    ("result", "fenced"),
    [
        ({"success": True}, False),
        ({"success": False, "operation_not_started": True}, False),
        ({"success": False, "app_error": True}, False),
        ({"success": False, "preempted": True}, False),
        ({"success": False, "preempted": True, "outcome_unknown": True}, True),
        ({"success": False, "error": "backend disconnected"}, True),
        ({"success": False, "timed_out": True}, True),
        ({"success": False, "timed_out": True, "operation_not_started": True}, False),
        ({"success": False, "cancelled": True, "timed_out": True, "operation_not_started": True}, False),
        ({"success": False, "timed_out": True, "operation_not_started": True, "outcome_unknown": True}, True),
        ({"success": False, "operation_not_started": True, "_lah_partial_response": True}, True),
    ],
)
def test_capacity_lease_released_only_for_confirmed_cleanup(result, fenced):
    scheduler = object.__new__(AffinityScheduler)
    scheduler._running = True  # exercise dispatched worker outcome, not pre-execution shutdown
    scheduler._cond = threading.Condition()
    scheduler._stats = {"completed": 0, "failed": 0}
    scheduler._inflight = 1
    scheduler._inflight_jobs = {}
    scheduler._last_foreground_activity = 0
    scheduler._active_model = "fixture"
    scheduler._idle_owned_model = None
    events = []
    scheduler._mark_internal_gpu_uncertain_locked = lambda: events.append("fenced")
    scheduler.release_gpu_capacity_lease = lambda *args: events.append("released") or True
    lease = {"lease_id": "lease", "owner": "job", "generation": "generation"}
    executed = []
    job = Job(id=1, model="fixture", source="test", priority=1,
              execute=lambda: executed.append(True) or dict(result), gpu_capacity_lease=lease)

    scheduler._run_job(job)

    assert executed == [True] and job.error is None
    assert job.done.is_set()
    assert events == (["fenced"] if fenced else ["released"])
    assert job.gpu_capacity_lease is (lease if fenced else None)
    if fenced:
        assert job.result["outcome_unknown"] is True
        assert job.result["retryable"] is False

def test_worker_exception_retains_capacity_lease():
    scheduler = object.__new__(AffinityScheduler)
    scheduler._running = True  # exercise dispatched worker outcome, not pre-execution shutdown
    scheduler._cond = threading.Condition()
    scheduler._stats = {"completed": 0, "failed": 0}
    scheduler._inflight = 1
    scheduler._inflight_jobs = {}
    scheduler._last_foreground_activity = 0
    scheduler._active_model = "fixture"
    scheduler._idle_owned_model = None
    events = []
    scheduler._mark_internal_gpu_uncertain_locked = lambda: events.append("fenced")
    scheduler.release_gpu_capacity_lease = lambda *args: events.append("released") or True

    executed = []

    def execute():
        executed.append(True)
        raise RuntimeError("transport lost")

    lease = {"lease_id": "lease", "owner": "job", "generation": "generation"}
    job = Job(id=1, model="fixture", source="test", priority=1, execute=execute, gpu_capacity_lease=lease)
    scheduler._run_job(job)
    assert executed == [True] and job.error == "transport lost"
    assert job.gpu_outcome_unknown is True
    assert job.gpu_capacity_lease is lease
    assert events == ["fenced"]
