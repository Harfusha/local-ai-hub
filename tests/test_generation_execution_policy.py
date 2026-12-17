"""Generation/cache policy with a controlled local backend and no eval receipts."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from capability_evidence_support import config
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.autotune import RuntimeTuner
from local_ai_hub.budget import estimate_tokens
from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.monotonic_deadline import current_deadline
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.request_budget import ExecutionBudget, current_execution_budget, execution_budget_scope
from local_ai_hub.scheduler import Job, SchedulerTimeoutError
from local_ai_hub.services import LocalAIServices
from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.trace_context import scoped_context


MODEL = "small:1.5b"
PROMPT = "Classify this bounded log: ERROR disk full."
SYSTEM = "Return the severity of this log using the provided evidence."
ROUTE = {"task_kind": "classify", "purpose": "log_level", "domain": "general", "label_count": 2}


class ControlledRuntime:
    base_url = "http://127.0.0.1:11434"
    # This fixture makes exactly one direct backend handoff per call.
    _single_direct_inference_handoff = True

    def __init__(self):
        self.calls = []
        self.started = threading.Event()
        self._lock = threading.Lock()
        self.behavior = lambda **_kwargs: self.completed()
        self.identity = {}

    @staticmethod
    def completed():
        return {"response": "ERROR", "done": True, "done_reason": "stop",
                "prompt_eval_count": 40, "eval_count": 8, "_lah_provider": "ollama"}

    def is_online(self):
        return True

    def model_digest(self, _model):
        return "a" * 64

    def execution_identity(self, _model, **_kwargs):
        return {**self.identity, "device_kind": "cpu"}

    def request_interruptible(self, _endpoint, payload, *, should_stop, timeout, deadline):
        budget = current_execution_budget()
        with self._lock:
            self.calls.append({"payload": copy.deepcopy(payload), "budget": budget,
                               "deadline": deadline, "context_deadline": current_deadline().deadline,
                               "should_stop": should_stop})
        self.started.set()
        return self.behavior(should_stop=should_stop, deadline=deadline, timeout=timeout)


class InlineScheduler:
    def __init__(self):
        self.calls = []

    def status(self):
        return {"active_model": MODEL}

    def submit(self, model, **kwargs):
        self.calls.append({"model": model, **kwargs})
        return kwargs["execute"]()


def _service(tmp_path, *, scheduler=None):
    cfg = {**config(), "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 5},
           "models": {"fast_code": MODEL}, "autotune": {"persist": False},
           "model_execution": {tier: {"context_tokens": 4096, "max_context_tokens": 4096}
                               for tier in ("fast", "generic")},
           "token_saving": {"compact_responses": False},
           "resilience": {"model_fallback_enabled": True, "serve_stale_on_error": True}}
    payload, _ = ModelExecutionPolicy(cfg).apply_payload(
        MODEL, {"model": MODEL, "prompt": PROMPT, "system": SYSTEM, "stream": False,
                "keep_alive": "-1", "options": {"num_predict": 64, "temperature": 0.0, "num_gpu": 0, "num_thread": 1}},
        role="worker", input_tokens=estimate_tokens(PROMPT) + estimate_tokens(SYSTEM),
        output_tokens=64, background=False, preserve_explicit_think=False,
    )
    set_operational_mode(tmp_path, "active")
    runtime = ControlledRuntime()
    scheduler = scheduler or InlineScheduler()
    service = LocalAIServices(
        cfg, runtime, scheduler, MagicMock(), ArtifactStore(tmp_path), MagicMock(),
        RepositoryTools(cfg), tuner=RuntimeTuner(cfg),
    )
    service.generation_cache = SingleFlightCache(MemoryLRUCache())
    service.semantic_cache = SimpleNamespace(get=MagicMock(return_value=(None, 0)), set=MagicMock())
    service.stale_generation_cache = MemoryLRUCache()
    return service, runtime, scheduler


def _generate(service, *, source="delegate:worker", cancel_event=None, model=MODEL, route=None):
    return service._generate(model, PROMPT, SYSTEM, 64, 0.0, source=source, priority=5,
                             route={**ROUTE, **(route or {})}, cancel_event=cancel_event)


def _wait_for(predicate, seconds=3):
    deadline = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("generation did not reach the expected concurrent state")
        time.sleep(0.002)


def test_configured_generation_does_not_require_a_task_qualification_route(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}

    result = _generate(service)

    assert result["success"] is True, result
    assert result["model"] == MODEL
    assert len(runtime.calls) == 1


@pytest.mark.parametrize("first_stop", ["cancelled", "expired"])
def test_ten_qualified_subscribers_keep_one_physical_owner_after_first_caller_leaves(tmp_path, first_stop):
    service, runtime, scheduler = _service(tmp_path)
    release, cancel = threading.Event(), threading.Event()

    def backend(**_kwargs):
        assert release.wait(4)
        return runtime.completed()

    runtime.behavior = backend
    budgets = [ExecutionBudget.from_request(service.config, {"execution_budget": {
        "timeout_seconds": 0.4 if index == 0 and first_stop == "expired" else 3.0,
    }}) for index in range(10)]

    def subscriber(index):
        with execution_budget_scope(budgets[index], independent=True):
            return _generate(service, cancel_event=cancel if index == 0 else None)

    with ThreadPoolExecutor(max_workers=10) as pool:
        first = pool.submit(subscriber, 0)
        try:
            assert runtime.started.wait(2)
            others = [pool.submit(subscriber, index) for index in range(1, 10)]
            _wait_for(lambda: service.generation_cache.coalesced_waiters == 9)
            if first_stop == "cancelled":
                cancel.set()
            stopped = first.result(timeout=1.5)
            assert not stopped["success"]
            assert stopped["cancelled" if first_stop == "cancelled" else "timed_out"]
            assert len(runtime.calls) == len(scheduler.calls) == 1
            owned = runtime.calls[0]
            assert not owned["should_stop"](), "the first subscriber does not own shared cancellation"
            assert owned["budget"].budget_id not in {budget.budget_id for budget in budgets}
            assert owned["deadline"] == owned["context_deadline"]
            assert owned["deadline"] > budgets[0].deadline.deadline
        finally:
            release.set()
        results = [future.result(timeout=3) for future in others]
    assert all(result["success"] and result["coalesced"] and not result["cache_hit"] for result in results)
    assert len({result["shared_work"]["work_id"] for result in [stopped, *results]}) == 1
    assert all(not result["shared_work"]["physical_execution"] for result in results)
    assert all(budget.snapshot()["usage"]["model_calls"] == 1 for budget in budgets)
    assert all(budget.snapshot()["usage"]["physical_calls"] == 0 for budget in budgets)
    assert owned["budget"].snapshot()["usage"]["physical_calls"] == 1
    assert owned["budget"].snapshot()["usage"]["output_tokens"] == 8
    profiles = list(service.tuner._executions.values())
    assert profiles == [], "runtime learning must not invent a qualified measurement from an unqualified route"


@pytest.mark.parametrize("source", ["second_opinion", "second-opinion", "pipeline:critic"])
def test_independent_assessment_bypasses_exact_semantic_and_stale_products(tmp_path, source):
    service, runtime, scheduler = _service(tmp_path)
    poisoned = {"success": True, "text": "prior assessment", "model": MODEL}
    service.generation_cache.cache = SimpleNamespace(get=MagicMock(return_value=poisoned), set=MagicMock())
    service.semantic_cache.get.return_value = (poisoned, 1.0)
    service.stale_generation_cache = SimpleNamespace(get=MagicMock(return_value=poisoned), set=MagicMock())
    first, second = _generate(service, source=source), _generate(service, source=source)
    assert first["success"] and second["success"] and first["text"] == second["text"] == "ERROR"
    assert not first["cache_hit"] and not second["cache_hit"]
    assert len(runtime.calls) == len(scheduler.calls) == 2
    runtime.behavior = lambda **_kwargs: {"success": False, "error": "synthetic completed app error", "done": True}
    failed = _generate(service, source=source)
    assert not failed["success"] and not failed.get("stale_fallback")
    assert len(runtime.calls) == 3
    service.generation_cache.cache.get.assert_not_called()
    service.generation_cache.cache.set.assert_not_called()
    service.semantic_cache.get.assert_not_called()
    service.semantic_cache.set.assert_not_called()
    service.stale_generation_cache.get.assert_not_called()
    service.stale_generation_cache.set.assert_not_called()


def test_exact_reuse_does_not_consume_request_allowance_or_add_physical_observations(tmp_path):
    service, runtime, _ = _service(tmp_path)
    caller_budget = ExecutionBudget.from_request(service.config)
    with execution_budget_scope(caller_budget, independent=True):
        first = _generate(service)
        assert first["success"], first
        spent = caller_budget.snapshot()["usage"]
        assert spent["model_calls"] == 1 and spent["physical_calls"] == 0
        second = _generate(service)
        assert second["success"] and second["cache_hit"] and second["cache_layer"] == "exact"
        assert caller_budget.snapshot()["usage"] == spent
    fresh_request = _generate(service)
    assert fresh_request["success"] and fresh_request["cache_hit"]
    assert "execution_budget" not in fresh_request
    assert fresh_request["shared_work"]["role"] == "cache" and not fresh_request["shared_work"]["physical_execution"]
    assert len(runtime.calls) == 1
    attempt_events = [
        call for call in service.telemetry.record_stage.call_args_list
        if call.kwargs.get("stage") == "inference_attempt"
    ]
    assert len(attempt_events) == 1
    assert attempt_events[0].kwargs["model"] == MODEL
    assert attempt_events[0].kwargs["success"] is True
    assert service.tuner._executions == {}


def test_http_attempt_telemetry_uses_runtime_callback_without_outer_duplicate(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime._single_direct_inference_handoff = False
    runtime._supports_http_attempt_telemetry = True

    def request_stream(_endpoint, _payload, _on_chunk, *, on_request_attempt, **_kwargs):
        on_request_attempt(time.time(), True, "")
        return runtime.completed()

    runtime.request_stream = request_stream

    result = _generate(service)

    assert result["success"] is True
    attempt_events = [
        call for call in service.telemetry.record_stage.call_args_list
        if call.kwargs.get("stage") == "inference_attempt"
    ]
    assert len(attempt_events) == 1
    assert attempt_events[0].kwargs["model"] == MODEL
    assert attempt_events[0].kwargs["success"] is True


def test_http_attempt_telemetry_uses_interruptible_runtime_callback_without_duplicate(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime._single_direct_inference_handoff = True
    runtime._supports_http_attempt_telemetry = True

    def request_interruptible(_endpoint, _payload, *, should_stop, timeout, deadline, on_request_attempt):
        on_request_attempt(time.time(), True, "")
        return runtime.completed()

    runtime.request_interruptible = request_interruptible
    result = _generate(service, cancel_event=threading.Event())

    assert result["success"] is True
    attempt_events = [
        call for call in service.telemetry.record_stage.call_args_list
        if call.kwargs.get("stage") == "inference_attempt"
    ]
    assert len(attempt_events) == 1
    assert attempt_events[0].kwargs["model"] == MODEL
    assert attempt_events[0].kwargs["success"] is True


def test_logical_model_failure_preserves_safe_http_attempt_reason(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime._supports_http_attempt_telemetry = True
    telemetry = TelemetryStore(tmp_path / "telemetry", enabled=True)
    service.telemetry = telemetry

    def request_interruptible(
        _endpoint, _payload, *, should_stop, timeout, deadline, on_request_attempt,
    ):
        on_request_attempt(time.time(), False, "http_503")
        return {
            "success": False,
            "error": "synthetic backend failure",
            "error_type": "HTTPError",
            "error_code": "local_backend_transport",
            "retryable": False,
            "terminal": True,
            "model": MODEL,
        }

    runtime.request_interruptible = request_interruptible
    try:
        result = _generate(service, source="reason", cancel_event=threading.Event())
        assert result["success"] is False

        row = next(item for item in telemetry.report(scope="process")["by_model"] if item["model"] == MODEL)
        assert row["calls"] == 1
        assert row["failures"] == 1
        assert row["inference_attempts"] == 1
        assert row["last_attempt_status"] == "failure"
        assert row["last_attempt_error_type"] == "http_503"
        assert row["last_attempt_success"] is False

        logical = telemetry.get_timeline_page(limit=20, event_type="inference")["timeline"]
        logical_event = next(event for event in logical if event["model"] == MODEL)
        assert logical_event["success"] is False
        assert logical_event["error_type"] == "model_request_failed"

        attempts = [
            event for event in telemetry.get_timeline_page(limit=20, event_type="stage")["timeline"]
            if event["stage"] == "inference_attempt"
        ]
        assert len(attempts) == 1
        assert attempts[0]["attempt_error_type"] == "http_503"
        assert "synthetic backend failure" not in json.dumps(attempts)
    finally:
        telemetry.close()


def test_http_attempt_telemetry_inherits_exact_request_and_trace_identity(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime._single_direct_inference_handoff = False
    runtime._supports_http_attempt_telemetry = True
    runtime.request_stream = lambda _endpoint, _payload, _on_chunk, *, on_request_attempt, **_kwargs: (
        on_request_attempt(time.time(), True, "") or runtime.completed()
    )
    telemetry = TelemetryStore(tmp_path, enabled=True)
    service.telemetry = telemetry

    try:
        with scoped_context(request_id="req-reason-exact-01", trace_id="trace-reason-exact-01", agent="test-agent"):
            result = _generate(service, source="reason")
        assert result["success"] is True
    finally:
        telemetry.close()

    page = telemetry.get_timeline_page(limit=20, event_type="stage")
    attempts = [row for row in page["timeline"] if row["stage"] == "inference_attempt"]
    assert len(attempts) == 1
    attempt = attempts[0]
    assert attempt["request_id"] == "req-reason-exact-01"
    assert attempt["trace_id"] == "trace-reason-exact-01"
    assert attempt["action"] == "reason"
    assert attempt["model"] == MODEL
    assert attempt["success"] is True
    assert attempt["attempt_status"] == "success"


def test_scheduler_timeout_keeps_unknown_backend_key_until_the_actual_worker_drains(tmp_path):
    class DrainingScheduler(InlineScheduler):
        job = None

        def submit(self, model, **kwargs):
            self.calls.append({"model": model, **kwargs})
            if len(self.calls) != 1:
                return kwargs["execute"]()
            job = self.job = Job(id=71, model=model, source=kwargs["source"],
                                 priority=kwargs["priority"], execute=kwargs["execute"])

            def run():
                try:
                    job.result = job.context.run(job.execute)
                finally:
                    job.done.set()

            threading.Thread(target=run, daemon=True).start()
            assert runtime.started.wait(2)
            raise SchedulerTimeoutError(job, "running", 0.01)

    service, runtime, scheduler = _service(tmp_path, scheduler=DrainingScheduler())
    release = threading.Event()

    def backend(**_kwargs):
        assert release.wait(4)
        return runtime.completed()

    runtime.behavior = backend
    try:
        first = _generate(service)
        assert first["outcome_unknown"] and first["cleanup_unconfirmed"] and not first["retryable"]
        assert first["shared_work"]["state"] == "draining"
        assert first["scheduler_job_id"] == 71
        second = _generate(service)
        assert second["outcome_unknown"] and second["shared_work"]["work_id"] == first["shared_work"]["work_id"]
        assert len(runtime.calls) == len(scheduler.calls) == 1
        assert not scheduler.job.done.is_set()
    finally:
        release.set()
        if scheduler.job is not None:
            assert scheduler.job.done.wait(3)
    runtime.behavior = lambda **_kwargs: runtime.completed()
    recovered = _generate(service)
    assert recovered["success"] and not recovered["cache_hit"]
    assert len(runtime.calls) == len(scheduler.calls) == 2
    assert recovered["shared_work"]["work_id"] != first["shared_work"]["work_id"]


@pytest.mark.parametrize("explicit_override", [False, True])
def test_configured_model_runs_without_evaluation_receipt(tmp_path, explicit_override):
    service, runtime, scheduler = _service(tmp_path)
    preferred = "unqualified-default:1.5b"
    service.config["models"]["fast_code"] = preferred
    service.model_policy = ModelExecutionPolicy(service.config)
    result = _generate(service, model=preferred, route={"model_override": explicit_override})
    assert result["success"], result
    assert result["model"] == preferred
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == preferred


def test_automatic_and_explicit_configured_routes_run_without_evaluation_receipt(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    automatic = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5, route={},
    )

    assert automatic["success"], automatic

    explicit = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
        route={"model": MODEL, "model_override": True},
    )

    assert explicit["success"], explicit
    assert len(runtime.calls) == len(scheduler.calls) == 1


@pytest.mark.parametrize("explicit", [False, True])
def test_configured_fallback_does_not_depend_on_model_name_qualification(tmp_path, explicit):
    service, runtime, _scheduler = _service(tmp_path)
    fallback = "custom-local:latest"
    service.config["models"]["general"] = fallback
    service.model_policy = ModelExecutionPolicy(service.config)

    def behavior(**_kwargs):
        if len(runtime.calls) == 1:
            return {"error": "connection refused"}
        return runtime.completed()

    runtime.behavior = behavior
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {"max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}})
    with execution_budget_scope(budget):
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
                                   route={**ROUTE, "model_override": explicit, "model": MODEL}, use_cache=False)
    models = [call["payload"]["model"] for call in runtime.calls]
    if explicit:
        assert result["success"] is False
        assert models == [MODEL]
    else:
        assert result["success"] is True, result
        assert result["model"] == fallback
        assert result["fallback_used"] is True
        assert models == [MODEL, fallback]


@pytest.mark.parametrize("explicit", [False, True])
def test_shared_configured_fallback_respects_explicit_model(tmp_path, explicit):
    service, runtime, _scheduler = _service(tmp_path)
    fallback = "custom-local:latest"
    service.config["models"]["general"] = fallback
    service.model_policy = ModelExecutionPolicy(service.config)

    def behavior(**_kwargs):
        if len(runtime.calls) == 1:
            return {"error": "connection refused"}
        return runtime.completed()

    runtime.behavior = behavior
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {"max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}})
    with execution_budget_scope(budget):
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
                                   route={**ROUTE, "model_override": explicit, "model": MODEL}, use_cache=True)
    models = [call["payload"]["model"] for call in runtime.calls]
    if explicit:
        assert result["success"] is False
        assert models == [MODEL]
    else:
        assert result["success"] is True, result
        assert result["model"] == fallback
        assert result["fallback_used"] is True
        assert models == [MODEL, fallback]

@pytest.mark.parametrize("uncertain", [False, True])
def test_shared_fallback_respects_budget_and_unknown_outcomes(tmp_path, uncertain):
    service, runtime, _scheduler = _service(tmp_path)
    service.config["models"]["general"] = "custom-local:latest"
    service.model_policy = ModelExecutionPolicy(service.config)

    def behavior(**_kwargs):
        if uncertain:
            return {"error": "response lost", "outcome_unknown": True}
        return {"error": "connection refused"}

    runtime.behavior = behavior
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {
        "max_model_calls": 1 if not uncertain else 2, "max_model_switches": 1, "max_retries": 1,
    }})
    with execution_budget_scope(budget, independent=True):
        result = _generate(service)
    assert result["success"] is False
    assert [call["payload"]["model"] for call in runtime.calls] == [MODEL]
    if uncertain:
        assert result["outcome_unknown"] is True
    else:
        assert result["error_code"] == "execution_budget_exceeded"


@pytest.mark.parametrize("limit", [1, 16, 63])
def test_generation_respects_short_output_ceiling(tmp_path, limit):
    service, runtime, _scheduler = _service(tmp_path)
    runtime.behavior = lambda **_kwargs: {**runtime.completed(), "eval_count": 1}
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {"max_output_tokens": 256}})
    with execution_budget_scope(budget, independent=True):
        result = service._generate(
            MODEL, PROMPT, SYSTEM, limit, 0.0, source="delegate:worker", priority=5, route=ROUTE,
        )
    assert result["success"] is True, result
    assert runtime.calls[0]["payload"]["options"]["num_predict"] == limit


@pytest.mark.parametrize("reason", ["queue_limit", "gpu_outcome_unknown", "cpu_outcome_unknown"])
def test_shared_scheduler_rejection_does_not_switch_models(tmp_path, reason):
    from local_ai_hub.scheduler import QueueFullError

    service, runtime, scheduler = _service(tmp_path)
    service.config["models"]["general"] = "custom-local:latest"
    service.model_policy = ModelExecutionPolicy(service.config)

    def rejected(model, **kwargs):
        scheduler.calls.append({"model": model})
        raise QueueFullError("shared capacity unavailable", reason=reason,
                             retryable=reason == "queue_limit")

    scheduler.submit = rejected
    result = _generate(service)
    assert result["success"] is False
    assert result["error_code"] == reason
    assert result["operation_not_started"] is True
    assert result["retryable"] is (reason == "queue_limit")
    assert len(scheduler.calls) == 1
    assert runtime.calls == []
