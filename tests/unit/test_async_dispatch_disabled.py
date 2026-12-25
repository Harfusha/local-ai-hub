from types import SimpleNamespace

import pytest

from local_ai_hub.async_jobs import AsyncJobManager


class ReachedDispatchResources(Exception):
    """Stop the genuine enabled path before lock/DB/worker/timer work."""


@pytest.mark.parametrize("enabled,shutdown,expected_dispatch", [
    (False, False, False),
    (False, True, False),
    (True, True, False),
    (True, False, True),
])
def test_global_async_opt_out_prevents_durable_queued_job_dispatch(
    enabled, shutdown, expected_dispatch,
):
    observed = []

    class AdmissionLock:
        def __enter__(self):
            observed.append("dispatch_lock")
            raise ReachedDispatchResources

        def __exit__(self, *args):
            pass

    # A recovered/periodically reconsidered job is conceptually still queued.
    # No real DB, worker, scheduler or timer is created for this boundary test.
    fake = SimpleNamespace(
        enabled=enabled,
        _shutdown=SimpleNamespace(is_set=lambda: shutdown),
        _lock=AdmissionLock(),
    )
    if expected_dispatch:
        with pytest.raises(ReachedDispatchResources):
            AsyncJobManager._dispatch(fake, "synthetic-queued-job")
        assert observed == ["dispatch_lock"]
    else:
        assert AsyncJobManager._dispatch(fake, "synthetic-queued-job") is None
        assert observed == []
