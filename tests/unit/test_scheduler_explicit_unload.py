from threading import Condition
from types import SimpleNamespace

import pytest

from local_ai_hub.scheduler import AffinityScheduler


@pytest.mark.parametrize("complete,loaded,expected", [(True, False, True), (False, False, False), (True, True, False)])
def test_unload_is_fenced_and_requires_observed_release(complete, loaded, expected):
    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = Condition()
    scheduler._running = True
    scheduler._pending = []
    scheduler._inflight = 0
    scheduler._switching = scheduler._gpu_prepare_in_progress = scheduler._background_gpu_lease = False
    scheduler._cpu_model_leases = {}
    scheduler._active_model = scheduler._idle_owned_model = "fixture"
    scheduler._external_gpu_reserved = scheduler._capacity_sharing_active = lambda: False
    scheduler._claim_internal_gpu = lambda: True
    released = []
    scheduler._release_internal_gpu = lambda: released.append("gpu")
    scheduler._mark_internal_gpu_uncertain_locked = lambda: released.append("uncertain")
    scheduler._release_cpu_model_leases_locked = lambda model: released.append(model)

    def unload(model, **kwargs):
        assert scheduler._gpu_prepare_in_progress and scheduler._switching
        return True

    scheduler.runtime = SimpleNamespace(unload_model=unload, loaded_model_inventory=lambda **kwargs: {
        "complete": complete, "backend_available": True, "errors": {},
        "models": [{"name": "fixture"}] if loaded else [],
    })
    result = scheduler.unload_idle_model("fixture")
    assert result["unload_verified"] is expected
    assert released == (["fixture", "gpu"] if expected else ["uncertain", "gpu"])
    assert not scheduler._switching and not scheduler._gpu_prepare_in_progress


def test_busy_unload_never_calls_runtime():
    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = Condition()
    scheduler._running = True
    scheduler._pending = []
    scheduler._inflight = 1
    scheduler._active_model = scheduler._idle_owned_model = "fixture"
    scheduler.runtime = SimpleNamespace(unload_model=lambda *args, **kwargs: pytest.fail("busy unload"))
    assert scheduler.unload_idle_model("fixture")["error_code"] == "resource_release_busy"


def test_unowned_residency_is_never_unloaded():
    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = Condition()
    scheduler._active_model = scheduler._idle_owned_model = "other"
    scheduler.runtime = SimpleNamespace(unload_model=lambda *args, **kwargs: pytest.fail("foreign unload"))
    assert scheduler.unload_idle_model("fixture")["error_code"] == "model_residency_not_owned"


@pytest.mark.parametrize("rows", [[{"name": "fixture:latest"}], [None], [{}]])
def test_unload_does_not_confirm_alias_or_malformed_inventory(rows):
    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = Condition()
    scheduler._running = True
    scheduler._pending = []
    scheduler._inflight = 0
    scheduler._switching = scheduler._gpu_prepare_in_progress = scheduler._background_gpu_lease = False
    scheduler._cpu_model_leases = {}
    scheduler._active_model = scheduler._idle_owned_model = "fixture"
    scheduler._external_gpu_reserved = scheduler._capacity_sharing_active = lambda: False
    scheduler._claim_internal_gpu = lambda: True
    scheduler._release_internal_gpu = scheduler._mark_internal_gpu_uncertain_locked = lambda: None
    scheduler.runtime = SimpleNamespace(unload_model=lambda *args, **kwargs: True,
        loaded_model_inventory=lambda **kwargs: {"complete": True, "backend_available": True,
                                                 "errors": {}, "models": rows})
    assert scheduler.unload_idle_model("fixture")["unload_verified"] is False
