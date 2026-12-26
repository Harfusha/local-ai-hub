import threading
from collections import Counter

from local_ai_hub.scheduler import AffinityScheduler


def test_required_admission_is_forwarded_with_shared_capacity():
    calls = []

    class Runtime:
        def supports_post_unload_admission(self, _model):
            return True

        def requires_post_unload_admission(self, _model):
            return True

        def resource_status(self):
            return {"available": True, "vram_total_mb": 8192, "vram_available_mb": 6144,
                    "telemetry_stale": False, "sample_age_seconds": 0.1}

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
    scheduler._capacity_sharing_active = lambda: True
    assert scheduler._perform_switch("target-model") is True
    assert calls == ["admitted"]
