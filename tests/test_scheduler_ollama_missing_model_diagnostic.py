"""Only the provider's exact missing-model exception gets a fixed safe reason."""
from collections import Counter
import json
import threading
from types import SimpleNamespace
import unittest

from local_ai_hub.ollama_models import (
    ManagedNativeModelNotSelected, ModelPreparationNotStarted, OllamaModelNotFoundError,
)
from local_ai_hub.scheduler import AffinityScheduler, Job


def _forbidden(*args, **kwargs):
    raise AssertionError("inference or unexpected external operation")


def _run_switch(exc):
    target = "fixture"
    calls = []

    def prepare(model, **kwargs):
        calls.append(model)
        raise exc

    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(prepare_model=prepare, cpu_route_device_for_model=lambda _: "none")
    scheduler.config = {}
    scheduler._cond = threading.Condition()
    scheduler._pending = []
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
    scheduler._switch_not_started = False
    scheduler.switch_failure_cooldown = 1.0
    scheduler.unload_others = True
    scheduler.default_caller_wait_timeout = 1.0
    scheduler.max_caller_wait_timeout = 1.0
    scheduler._cpu_execution_key = lambda _: None
    scheduler._same_strategy_route = lambda *a, **k: True
    scheduler._observe_model_vram_bytes = lambda *a, **k: None
    scheduler._capacity_sharing_active = lambda: False
    scheduler._supports_post_unload_admission = lambda *a, **k: False
    scheduler._native_capacity_grant = lambda _: None
    scheduler._validated_execution_resource = lambda _, resource: resource
    scheduler._cpu_route_memory_estimate = lambda *a, **k: None
    scheduler._mark_internal_gpu_uncertain_locked = lambda: setattr(scheduler, "_internal_gpu_uncertain", True)
    scheduler._resource_status = _forbidden

    def queue(model, *, source, execute, priority, background, cancel_event, deadline, **kwargs):
        job = Job(id=1, model=model, source=source, execute=execute, priority=priority,
                  background=background, cancel_event=cancel_event, deadline=deadline,
                  admission={"state": "accepted"})
        scheduler._pending.append(job)
        assert not scheduler._perform_switch(model, background=background)
        assert job.done.is_set() and not scheduler._pending and not job.started_at
        return job

    scheduler._queue_job_locked = queue
    result = scheduler.submit(target, source="fixture", execute=_forbidden, background=True)
    assert calls == [target]
    assert result["success"] is False
    assert result["terminal"] is True and result["retryable"] is False
    assert result["error_code"] == "model_preparation_failed"
    assert result["preparation_failure"] == scheduler._last_model_preparation_failure
    assert "private-fixture-detail" not in json.dumps(result)
    return scheduler, result


class KnownMissingModelDiagnosticTests(unittest.TestCase):
    def test_exact_provider_missing_model_has_safe_reason(self):
        exc = OllamaModelNotFoundError("HTTP 404: private-fixture-detail")
        scheduler, result = _run_switch(exc)
        self.assertEqual(result["preparation_failure"], {
            "model": "fixture", "stage": "model_preparation", "reason": "ollama_model_not_found",
            "generation_dispatched": False, "operation_not_started": True,
        })
        self.assertEqual(result["error"], "model preparation failed: model_preparation: ollama_model_not_found")
        self.assertTrue(result["operation_not_started"] and result["request_not_sent"])
        self.assertTrue(scheduler._switch_not_started)
        self.assertFalse(scheduler._internal_gpu_uncertain)
        self.assertNotIn("outcome_unknown", result)

    def test_ordinary_failure_text_does_not_claim_missing_model(self):
        exc = RuntimeError("HTTP 404: model not found private-fixture-detail")
        scheduler, result = _run_switch(exc)
        self.assertEqual(result["preparation_failure"]["reason"], "unclassified_failure")
        self.assertEqual(result["preparation_failure"]["exception_type"], "RuntimeError")
        self.assertFalse(scheduler._switch_not_started)
        self.assertTrue(scheduler._internal_gpu_uncertain)
        self.assertTrue(result["outcome_unknown"])
        self.assertNotIn("request_not_sent", result)

    def test_subclass_does_not_gain_exact_diagnostic_authority(self):
        class OtherMissing(OllamaModelNotFoundError):
            pass
        scheduler, result = _run_switch(OtherMissing("private-fixture-detail"))
        self.assertEqual(result["preparation_failure"]["reason"], "unclassified_failure")
        self.assertEqual(result["preparation_failure"]["exception_type"], "other")
        self.assertTrue(scheduler._switch_not_started)
        self.assertFalse(scheduler._internal_gpu_uncertain)

    def test_native_and_other_prestart_reasons_are_unchanged(self):
        native = RuntimeError("private-fixture-detail")
        native.preparation_stage = "native_plan"
        native.preparation_reason = "native_plan_failed"
        native.operation_not_started = True
        for exc, stage, reason in [
            (native, "native_plan", "native_plan_failed"),
            (ModelPreparationNotStarted("private-fixture-detail"), "model_preparation", "preparation_not_started"),
            (ManagedNativeModelNotSelected("private-fixture-detail"), "model_preparation", "managed_native_model_not_selected"),
        ]:
            with self.subTest(reason=reason):
                scheduler, result = _run_switch(exc)
                self.assertEqual((result["preparation_failure"]["stage"], result["preparation_failure"]["reason"]),
                                 (stage, reason))
                self.assertTrue(result["operation_not_started"] and result["request_not_sent"])
                self.assertTrue(scheduler._switch_not_started)
                self.assertFalse(scheduler._internal_gpu_uncertain)
