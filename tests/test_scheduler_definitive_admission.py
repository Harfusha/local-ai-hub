import threading

import pytest

from local_ai_hub.scheduler import AffinityScheduler, Job


@pytest.mark.parametrize("retryable", [False, True])
def test_gpu_rejection_finishes_only_when_definitive(retryable):
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._external_gpu_store = object()
    scheduler._capacity_sharing_active = lambda: True
    scheduler._admission = lambda **_: {"state": "rejected", "reason": "gpu_unavailable",
                                       "retryable": retryable}
    job = Job(id=1, model="model", source="test", priority=1, execute=lambda: {})
    scheduler._pending = [job]

    with scheduler._cond:
        assert not scheduler._claim_job_capacity(job)
        assert job.done.is_set() is not retryable
        assert (job in scheduler._pending) is retryable
        assert (job.capacity_retry_at > 0) is retryable


def test_cpu_dispatch_without_estimate_finishes_before_execution():
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    job = Job(id=1, model="model", source="test", priority=1, execute=lambda: {},
              required_inference_device="none", cpu_memory_estimate=None)
    scheduler._pending = [job]

    with scheduler._cond:
        assert not scheduler._claim_job_capacity(job)
    assert job.done.is_set()
    assert job.admission["reason"] == "cpu_memory_estimate_unavailable"
