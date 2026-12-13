"""Real generation/cache policy with synthetic schema2 qualification evidence.

No fixture performs model inference or supplies production qualification. The
controlled backend exposes physical starts, ownership and eventual drain so the
service's actual admission, budgets and sharing lifecycle remain under test.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from capability_evidence_support import config, evidence
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.autotune import RuntimeTuner
from local_ai_hub.budget import estimate_tokens
from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache
from local_ai_hub.model_capability_matrix import execution_settings_identity
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.monotonic_deadline import current_deadline
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.request_budget import ExecutionBudget, current_execution_budget, execution_budget_scope
from local_ai_hub.scheduler import Job, SchedulerTimeoutError
from local_ai_hub.services import LocalAIServices


MODEL = "small:1.5b"
PROMPT = "Classify this bounded log: ERROR disk full."
SYSTEM = "Return the severity of this log using the provided evidence."
ROUTE = {"task_kind": "classify", "purpose": "log_level", "domain": "general", "label_count": 2}


class ControlledRuntime:
    base_url = "http://127.0.0.1:11434"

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
    records = evidence()
    for section in ("installed", "qualifications", "host_results"):
        records[section][0].update(
            execution_settings_hash=execution_settings_identity(payload),
            prompt_contract=hashlib.sha256(SYSTEM.encode()).hexdigest(),
        )
    # This is only a synthetic admission fixture, never a real latency claim.
    records["host_results"][0]["p95_total_ms"] = 1
    (tmp_path / "model-capability-evidence.json").write_text(json.dumps(records), encoding="utf-8")
    set_operational_mode(tmp_path, "active")
    runtime = ControlledRuntime()
    runtime.identity = records["installed"][0]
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
    assert len(profiles) == 1 and len(profiles[0]["observations"]) == 1
    assert profiles[0]["observations"][0]["completed"], "a detached original caller cannot lose the physical sample"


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
    assert all(value == 0 for value in fresh_request["execution_budget"]["usage"].values())
    assert fresh_request["shared_work"]["role"] == "cache" and not fresh_request["shared_work"]["physical_execution"]
    assert len(runtime.calls) == 1
    assert sum(len(profile["observations"]) for profile in service.tuner._executions.values()) == 1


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
def test_only_automatic_default_can_select_a_qualified_alternative(tmp_path, explicit_override):
    service, runtime, scheduler = _service(tmp_path)
    preferred = "unqualified-default:1.5b"
    service.config["models"]["fast_code"] = preferred
    service.model_policy = ModelExecutionPolicy(service.config)
    result = _generate(service, model=preferred, route={"model_override": explicit_override})
    if explicit_override:
        assert not result["success"] and result["error_code"] == "model_task_not_qualified"
        assert result["operation_not_started"] and not result["retryable"]
        assert runtime.calls == scheduler.calls == []
    else:
        assert result["success"], result
        assert result["model"] == MODEL and result["preferred_model"] == preferred
        assert result["strategy"]["eligible_candidates"] == [MODEL]
        assert result["strategy"]["selection_reason"] == "qualified_measured_cost"
        assert len(runtime.calls) == len(scheduler.calls) == 1
        assert runtime.calls[0]["payload"]["model"] == MODEL


def test_reason_automatic_route_and_explicit_same_model_override_require_qualification(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    automatic = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5, route={},
    )

    assert not automatic["success"]
    assert automatic["error_code"] == "model_task_not_qualified"
    assert automatic["operation_not_started"] and not automatic["retryable"]
    assert runtime.calls == scheduler.calls == []

    explicit = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
        route={"model": MODEL, "model_override": True},
    )

    assert not explicit["success"]
    assert explicit["error_code"] == "model_task_not_qualified"
    assert explicit["operation_not_started"] and not explicit["retryable"]
    assert runtime.calls == scheduler.calls == []
