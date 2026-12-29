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

    def model_digest(self, _model, **_kwargs):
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


def _service(tmp_path, *, scheduler=None, persistent=False):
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
    if not persistent:
        service.generation_cache = SingleFlightCache(MemoryLRUCache())
        service.stale_generation_cache = MemoryLRUCache()
    service.semantic_cache = SimpleNamespace(get=MagicMock(return_value=(None, 0)), set=MagicMock())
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


def test_observed_generation_supports_nonstreaming_runtime(tmp_path):
    from local_ai_hub.trace_context import scoped_observer

    service, runtime, _ = _service(tmp_path)
    interruptible = runtime.request_interruptible
    runtime.request_interruptible = None
    runtime.request = lambda endpoint, payload, **kw: interruptible(
        endpoint, payload, should_stop=kw["should_stop"], timeout=kw["timeout"], deadline=kw["deadline"],
    )
    observer = MagicMock()
    with scoped_observer(observer):
        result = _generate(service)
    assert result["success"] and result["text"] == "ERROR"
    assert len(runtime.calls) == 1
    adjustment = result["execution_profile"]["context_adjustment"]
    assert adjustment["effective_num_ctx"] == result["execution_profile"]["num_ctx"]
    assert adjustment["changed"] is (adjustment["pre_resource_num_ctx"] != adjustment["effective_num_ctx"])
    observer.output_delta.assert_called_once_with("ERROR")


def test_review_keeps_invalid_citation_without_extra_inference(tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from local_ai_hub.ollama import OllamaRuntime

    calls = []
    code = "--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-return 1\n+return 1 / 0\n"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            self.reply({"models": [{"name": MODEL, "model": MODEL, "digest": "a" * 64}], "version": "test"})

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/api/generate":
                self.reply({"capabilities": ["completion"], "details": {"family": "test"}})
                return
            calls.append(data)
            quote = "invented" if len(calls) == 1 else "return 1 / 0"
            review = {"verdict": "fail", "findings": [{"title": "Zero divisor",
                "body": "This raises a division error.",
                "citation": {"path": "example.py", "line": 1, "quote": quote}}]}
            self.reply({"model": MODEL, "response": json.dumps(review), "done": True,
                        "done_reason": "stop", "prompt_eval_count": 40, "eval_count": 20})

        def reply(self, body):
            encoded = (json.dumps(body) + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        service, metadata, _scheduler = _service(tmp_path)
        service.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}
        service.config["server"]["ollama_url"] = f"http://127.0.0.1:{server.server_port}"
        service.config["ollama"] = {"enabled": True}
        runtime = OllamaRuntime(service.config)
        runtime.model_digest = metadata.model_digest
        runtime.execution_identity = metadata.execution_identity
        service.runtime = runtime
        service._request_laya_model_route = lambda *_args, **_kwargs: None
        service.router.model_for_role = lambda _role: MODEL
        budget = ExecutionBudget.from_request({}, {"execution_budget": {
            "max_model_calls": 2, "max_retries": 1, "max_model_switches": 0}})
        with execution_budget_scope(budget):
            result = service.review({"code": code, "changed_paths": ["example.py"], "max_tokens": 256})
        assert result["success"] is True, json.dumps({"error": result.get("error"),
            "fallback": result.get("review_fallback"), "calls": len(calls), "budget": budget.snapshot()})
        assert result["review_status"] == "requires_verification", result
        assert result["review_consistency"]["reason"] == "invalid_citation"
        assert len(calls) == 1
        assert budget.snapshot()["usage"]["retries"] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_shared_generation_respects_shorter_request_timeout(tmp_path, monkeypatch):
    from local_ai_hub import cache as cache_module

    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    expire_subscription = threading.Event()
    initial_time = time.monotonic()
    scheduler_cancel = []

    class SubscriptionClock:
        def monotonic(self):
            return initial_time + (1.0 if expire_subscription.is_set() else 0.0)

        def __getattr__(self, name):
            return getattr(time, name)

    # Advance only the cache clock after dispatch, so a busy host cannot
    # consume the subscriber's short deadline before the scheduler starts.
    monkeypatch.setattr(cache_module, "time", SubscriptionClock())

    class HeldScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            scheduler_cancel.append(kwargs["cancel_event"])
            entered.set()
            try:
                assert release.wait(10)
                return super().submit(model, **kwargs)
            finally:
                finished.set()

    service, runtime, _ = _service(tmp_path, scheduler=HeldScheduler())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            service._generate, MODEL, PROMPT, SYSTEM, 64, 0.0,
            source="delegate:worker", priority=5, route=ROUTE,
            request_timeout_seconds=0.1,
        )
        try:
            assert entered.wait(5)
            expire_subscription.set()
            result = future.result(timeout=5)
            assert result["success"] is False
            assert result["timed_out"] is True
            assert scheduler_cancel[0].is_set()
        finally:
            expire_subscription.set()
            release.set()
            if entered.is_set():
                assert finished.wait(5)
    assert not runtime.calls


def test_deadline_before_backend_handoff_does_not_count_as_inference(tmp_path):
    class DelayedScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            time.sleep(0.08)
            return super().submit(model, **kwargs)

    service, runtime, _ = _service(tmp_path, scheduler=DelayedScheduler())
    result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker",
                               priority=5, route=ROUTE, request_timeout_seconds=0.05, use_cache=False)
    assert result["success"] is False, (result, len(runtime.calls))
    assert result["timed_out"] is True
    assert result["operation_not_started"] is True
    assert not runtime.calls


def test_managed_cpu_generation_schedules_exact_payload_and_ram(tmp_path, monkeypatch):
    service, runtime, scheduler = _service(tmp_path)
    service.config["model_execution"]["fast"] = {
        "context_tokens": 32768, "large_context_tokens": 32768, "max_context_tokens": 32768,
    }
    service.model_policy = ModelExecutionPolicy(service.config)
    runtime.cpu_route_device_for_model = lambda model: "none" if model == MODEL else None
    runtime.cpu_memory_estimate_for_model = lambda model, context, **kwargs: {"required_memory_bytes": 700_000_000}
    plan = {"model": MODEL, "model_digest": "a" * 64, "provider": "llama.cpp-cpu",
            "device_kind": "cpu", "device": "cpu:x86_64", "runtime_version": "build:sha256:" + "b" * 64,
            "provider_settings_hash": "c" * 64, "cpu_threads": 4, "max_context_tokens": 32768}
    monkeypatch.setattr("local_ai_hub.backend_execution_identity.verify_llama_cpp_cpu_load_plan",
                        lambda *args, **kwargs: plan)
    samples = []
    scheduler.prime_cpu_resource_status = lambda **kwargs: samples.append(len(scheduler.calls))
    result = _generate(service)
    assert result["success"] is True, result
    assert samples == [0]
    resource = scheduler.calls[0]["execution_resource"]
    assert resource["route_kind"] == "managed_native_cpu"
    assert resource["required_memory_bytes"] == 700_000_000
    assert runtime.calls[0]["payload"] == resource["payload"]
    assert resource["payload"]["options"]["num_gpu"] == 0
    assert resource["payload"]["options"]["num_thread"] == 4
    assert resource["payload"]["options"]["num_ctx"] == 32768


def test_managed_cpu_generation_does_not_dispatch_without_ram_evidence(tmp_path, monkeypatch):
    service, runtime, scheduler = _service(tmp_path)
    runtime.cpu_route_device_for_model = lambda model: "none"
    runtime.cpu_memory_estimate_for_model = lambda *args, **kwargs: None
    monkeypatch.setattr("local_ai_hub.backend_execution_identity.verify_llama_cpp_cpu_load_plan",
                        lambda *args, **kwargs: {})
    for _ in range(8):
        result = _generate(service)
        assert result["success"] is False
        assert result["error_code"] == "cpu_resource_metadata_unavailable"
        assert result["terminal"] is False and result["retryable"] is True
    assert not scheduler.calls
    assert not runtime.calls

    plan = {"model": MODEL, "model_digest": "a" * 64, "provider": "llama.cpp-cpu",
            "device_kind": "cpu", "device": "cpu:x86_64", "runtime_version": "build:sha256:" + "b" * 64,
            "provider_settings_hash": "c" * 64, "cpu_threads": 4, "max_context_tokens": 8192}
    monkeypatch.setattr("local_ai_hub.backend_execution_identity.verify_llama_cpp_cpu_load_plan",
                        lambda *args, **kwargs: plan)
    runtime.cpu_memory_estimate_for_model = lambda *args, **kwargs: {"required_memory_bytes": 700_000_000}
    result = _generate(service)
    assert result["success"] is True, result
    assert len(runtime.calls) == 1


def test_configured_generation_does_not_require_a_task_qualification_route(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}

    result = _generate(service)

    assert result["success"] is True, result
    assert result["model"] == MODEL
    assert len(runtime.calls) == 1


def test_installed_semantic_cache_uses_exact_context_fingerprint_without_separate_revision(tmp_path):
    service, _runtime, _scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}

    result = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
        route=ROUTE, semantic_query=PROMPT,
        semantic_context_fingerprint="repo-snapshot-verified-context",
    )

    assert result["success"] is True
    assert service.semantic_cache.get.called


def test_installed_semantic_cache_accepts_standalone_query(tmp_path):
    service, _runtime, _scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}
    question = "What is the difference between a queue and a stack?"

    result = service._generate(
        MODEL, question, SYSTEM, 64, 0.0, source="reason", priority=5,
        semantic_query=question,
    )

    assert result["success"] is True
    assert service.semantic_cache.get.called
    assert service.semantic_cache.set.called


def test_busy_shared_cache_keeps_real_generation_and_reuses_committed_answer(tmp_path):
    import sqlite3
    from contextlib import closing

    service, runtime, _ = _service(tmp_path, persistent=True)
    with closing(sqlite3.connect(tmp_path / "cache.sqlite")) as writer:
        writer.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        fresh = _generate(service)
        assert time.monotonic() - started < 2
        assert fresh["success"] and fresh["cache_layer"] == "ollama"
        assert service.stale_generation_cache.busy_fallbacks == 1
        writer.rollback()
    assert len(runtime.calls) == 1

    service, runtime, _ = _service(tmp_path, persistent=True)
    assert _generate(service)["cache_layer"] == "ollama"
    reader, second_runtime, _ = _service(tmp_path, persistent=True)
    with closing(sqlite3.connect(tmp_path / "cache.sqlite")) as writer:
        writer.execute("BEGIN IMMEDIATE")
        reused = _generate(reader)
        assert reused["cache_layer"] == "exact" and reused["text"] == fresh["text"]
        assert not second_runtime.calls


def test_disabled_cache_does_not_expose_internal_write_flag(tmp_path):
    service, runtime, _ = _service(tmp_path)
    result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="reason",
                               priority=5, use_cache=False)
    assert result["success"] and result["cache_layer"] == "disabled"
    assert "_cacheable" not in result
    assert len(runtime.calls) == 1


def test_cached_generation_does_not_report_a_new_backend_load(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime.behavior = lambda **_kwargs: {**runtime.completed(), "load_duration": 123,
                                         "eval_duration": 456, "total_duration": 789}
    fresh = _generate(service)
    reused = _generate(service)
    assert fresh["load_duration_ns"] == 123
    assert reused["cache_hit"] and reused["load_duration_ns"] is None
    assert reused["eval_duration_ns"] is None and len(runtime.calls) == 1


def test_stale_cache_read_failure_preserves_provider_error(tmp_path):
    service, runtime, _ = _service(tmp_path)
    runtime.behavior = lambda **_kwargs: {"error": "connection refused"}
    service.stale_generation_cache = SimpleNamespace(get=MagicMock(side_effect=OSError("private cache path")))
    result = _generate(service, route={"model_override": True})
    service.stale_generation_cache.get.assert_called_once()
    assert result["success"] is False
    assert "connection refused" in result["error"]
    assert "private cache path" not in repr(result)
    assert len(runtime.calls) == 1


def test_optional_cache_serialization_errors_do_not_repeat_generation(tmp_path):
    service, runtime, _ = _service(tmp_path)
    service.semantic_cache.set.side_effect = TypeError("private cache payload")
    service.stale_generation_cache = SimpleNamespace(set=MagicMock(side_effect=OverflowError("private cache payload")))
    for layer in ("ollama", "exact"):
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="reason",
                                   priority=5, semantic_query=PROMPT)
        assert result["success"] and result["cache_layer"] == layer
        assert "private cache payload" not in repr(result)
    service.semantic_cache.set.assert_called_once()
    service.stale_generation_cache.set.assert_called_once()
    assert len(runtime.calls) == 1


def test_semantic_miss_performs_one_lookup_and_exact_hit_does_not_refresh_stale_age(tmp_path):
    service, runtime, _ = _service(tmp_path)
    service.stale_generation_cache = SimpleNamespace(set=MagicMock())
    service.semantic_cache.get_with_reason = MagicMock(return_value=(None, 0.1, "below_threshold"))
    for layer in ("ollama", "exact"):
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="reason",
                                   priority=5, semantic_query=PROMPT)
        assert result["cache_layer"] == layer
    assert len(runtime.calls) == 1
    service.semantic_cache.get_with_reason.assert_called_once()
    service.semantic_cache.get.assert_not_called()
    service.stale_generation_cache.set.assert_called_once()


@pytest.mark.parametrize("origin", ["semantic", "stale"])
def test_reused_answer_is_not_published_as_a_fresh_generation(tmp_path, origin):
    service, runtime, _ = _service(tmp_path)
    old = {"success": True, "text": "old result", "model": MODEL}
    service.stale_generation_cache = SimpleNamespace(get=MagicMock(return_value=old), set=MagicMock())
    if origin == "semantic":
        service.semantic_cache.get.return_value = (old, 0.97)
    else:
        runtime.behavior = lambda **_kwargs: {"error": "connection refused"}

    def generate():
        return service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="reason", priority=5,
                                 semantic_query=PROMPT, route={"model_override": True})

    first = generate()
    assert first["text"] == "old result"
    assert first["cache_layer"] == ("semantic" if origin == "semantic" else "stale-on-error")
    service.semantic_cache.set.assert_not_called()
    service.stale_generation_cache.set.assert_not_called()
    service.semantic_cache.get.return_value = (None, 0)
    runtime.behavior = lambda **_kwargs: runtime.completed()
    second = generate()
    assert second["cache_layer"] == "ollama" and second["text"] == "ERROR"
    assert len(runtime.calls) == (1 if origin == "semantic" else 2)
    service.semantic_cache.set.assert_called_once()
    service.stale_generation_cache.set.assert_called_once()


def test_semantic_cache_is_scoped_to_the_requested_output_format(tmp_path):
    service, _runtime, _scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}
    question = "What is the difference between a queue and a stack?"
    for output_format in (None, "json", {"type": "object", "required": ["answer"]}):
        result = service._generate(MODEL, question, SYSTEM, 64, 0.0, source="reason", priority=5,
                                   semantic_query=question, format=output_format)
        assert result["success"] is True
    scopes = [call.args[0] for call in service.semantic_cache.get.call_args_list]
    assert len(set(scopes)) == 3


def test_installed_semantic_cache_skips_unscoped_requests(tmp_path):
    service, _runtime, _scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {"schema_version": 1, "tasks": {}}

    result = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
        route=ROUTE, semantic_query="classify this bounded log",
    )

    assert result["success"] is True
    service.semantic_cache.get.assert_not_called()
    service.semantic_cache.set.assert_not_called()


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


def test_scheduler_timeout_does_not_retry_when_worker_drained_before_handler(tmp_path):
    class JustDrainedScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            self.calls.append({"model": model, **kwargs})
            job = Job(id=72, model=model, source=kwargs["source"],
                      priority=kwargs["priority"], execute=kwargs["execute"])
            job.result = {"success": True}
            job.done.set()
            raise SchedulerTimeoutError(job, "running", 0.01)

    service, runtime, scheduler = _service(tmp_path, scheduler=JustDrainedScheduler())
    result = _generate(service)
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["scheduler_job_id"] == 72
    assert len(scheduler.calls) == 1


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

def test_backend_transport_timeout_does_not_fall_back_or_cache(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)

    def timeout(**_kwargs):
        raise TimeoutError("connection lost after handoff")

    runtime.behavior = timeout
    result = _generate(service, cancel_event=threading.Event())
    assert result["outcome_unknown"] is True
    assert result["cleanup_unconfirmed"] is True
    assert result["retryable"] is False
    assert len(runtime.calls) == 1

def test_connection_refused_is_retryable_before_handoff(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)

    def refused(**_kwargs):
        raise ConnectionRefusedError("connection refused")

    runtime.behavior = refused
    result = _generate(service, cancel_event=threading.Event())
    assert result.get("retryable") is True, result
    assert not result.get("outcome_unknown")


def test_capacity_rejection_preserves_pre_dispatch_state_without_tripping_breaker(tmp_path):
    class RejectedScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            self.calls.append(model)
            return {"success": False, "error": "capacity admission rejected",
                    "error_code": "cpu_memory_estimate_unavailable", "operation_not_started": True,
                    "terminal": True, "retryable": False,
                    "admission": {"state": "rejected", "reason": "cpu_memory_estimate_unavailable"}}

    service, runtime, scheduler = _service(tmp_path, scheduler=RejectedScheduler())
    result = _generate(service, cancel_event=threading.Event())
    assert result["success"] is False and result["operation_not_started"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert result["error_code"] == "cpu_memory_estimate_unavailable"
    assert result["last_admission_reason"] == "cpu_memory_estimate_unavailable"
    assert not runtime.calls and scheduler.calls
    assert not service.breakers.status().get("open", {})


def test_queue_rejection_retains_reason_without_attempting_inference(tmp_path):
    from local_ai_hub.scheduler import QueueFullError

    class FullScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            self.calls.append(model)
            raise QueueFullError("queue full", reason="queue_limit", retryable=True)

    service, runtime, scheduler = _service(tmp_path, scheduler=FullScheduler())
    result = _generate(service, cancel_event=threading.Event())
    assert result["success"] is False and result["operation_not_started"] is True
    assert result["error_code"] == "queue_limit" and result["retryable"] is True
    assert not runtime.calls and scheduler.calls


def test_backend_cancellation_does_not_switch_models_or_penalize_breaker(tmp_path, monkeypatch):
    service, runtime, scheduler = _service(tmp_path)
    runtime.behavior = lambda **kwargs: {"success": False, "cancelled": True, "error": "cancelled"}
    service._fallback_models = lambda _model: ["other-configured-model"]
    monkeypatch.setattr(service.breakers, "failure", lambda *a, **k: pytest.fail("cancelled model penalized"))
    result = _generate(service)
    assert result["cancelled"] is True and result["terminal"] is True and result["retryable"] is False
    assert len(runtime.calls) == len(scheduler.calls) == 1


@pytest.mark.parametrize("reason", ["queue_limit", "gpu_outcome_unknown", "cpu_outcome_unknown"])
def test_shared_scheduler_rejection_does_not_try_another_model(tmp_path, reason, monkeypatch):
    from local_ai_hub.scheduler import QueueFullError

    class FullScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            self.calls.append(model)
            raise QueueFullError("shared scheduler unavailable", reason=reason, retryable=reason == "queue_limit")

    service, runtime, scheduler = _service(tmp_path, scheduler=FullScheduler())
    service._fallback_models = lambda _model: ["other-configured-model"]
    monkeypatch.setattr(service.stale_generation_cache, "get", lambda *_: pytest.fail("unexpected stale fallback"))
    result = _generate(service)
    assert result["success"] is False
    assert result["error_code"] == reason
    assert result["operation_not_started"] is True
    assert scheduler.calls == [MODEL]
    assert not runtime.calls

@pytest.mark.parametrize("requested", [1, 16, 63])
def test_generation_respects_small_output_limit(tmp_path, requested):
    service, runtime, _ = _service(tmp_path)
    runtime.behavior = lambda **_kwargs: {**runtime.completed(), "eval_count": requested}
    result = service._generate(
        MODEL, PROMPT, SYSTEM, requested, 0.0, source="delegate:worker",
        priority=5, route=ROUTE,
    )
    assert result["success"] is True, result
    assert runtime.calls[0]["payload"]["options"]["num_predict"] == requested


def test_generation_rejects_empty_output_budget_before_dispatch(tmp_path):
    service, runtime, _ = _service(tmp_path)
    result = service._generate(MODEL, PROMPT, SYSTEM, 0, 0.0, source="delegate:worker", priority=5, route=ROUTE)
    assert result["error_code"] == "invalid_output_budget"
    assert result["operation_not_started"] is True
    assert not runtime.calls


def test_generation_rejects_full_input_that_exceeds_context_without_sending_prefix(tmp_path):
    service, runtime, _ = _service(tmp_path)
    prompt = "evidence " * 8000

    result = service._generate(
        MODEL, prompt, SYSTEM, 64, 0.0, source="delegate:worker", priority=5, route=ROUTE,
    )

    assert result["success"] is False
    assert result["error_code"] == "context_budget_exceeded"
    assert result["operation_not_started"] is True
    assert not runtime.calls


def test_fallback_skips_insufficient_context_without_dispatching_or_opening_breaker(tmp_path):
    from dataclasses import replace

    service, runtime, _ = _service(tmp_path)
    original_profile = service.model_policy.profile

    def profile(model, **kwargs):
        value = original_profile(model, **kwargs)
        return replace(value, prompt_budget_tokens=64) if model == "too-small" else value

    service.model_policy.profile = profile
    service._fallback_models = lambda _model: ["too-small", "fits"]
    runtime.behavior = lambda **_kwargs: ({"error": "connection refused"}
                                           if len(runtime.calls) == 1 else runtime.completed())
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {
        "max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}})
    with execution_budget_scope(budget, independent=True):
        result = service._generate(MODEL, "evidence " * 100, SYSTEM, 64, 0.0,
                                   source="delegate:worker", priority=5, route=ROUTE, use_cache=False)
    assert result["success"] is True, result
    assert [call["payload"]["model"] for call in runtime.calls] == [MODEL, "fits"]

def test_attempt_telemetry_failure_does_not_discard_successful_inference(tmp_path):
    service, runtime, _ = _service(tmp_path)
    service.telemetry.record_stage = MagicMock(side_effect=RuntimeError("telemetry unavailable"))
    result = _generate(service)
    assert result["success"] is True
    assert len(runtime.calls) == 1
    attempts = [call for call in service.telemetry.record_stage.call_args_list
                if call.kwargs.get("stage") == "inference_attempt"]
    assert len(attempts) == 1


@pytest.mark.parametrize("explicit", [False, True])
def test_configured_fallback_does_not_depend_on_model_name_qualification(tmp_path, explicit):
    service, runtime, _scheduler = _service(tmp_path)
    fallback = "custom-local:latest"
    service.config["models"]["general"] = fallback
    service.config["resilience"]["model_fallbacks"] = {MODEL: [fallback]}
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
    service.config["resilience"]["model_fallbacks"] = {MODEL: [fallback]}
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
    service.config["resilience"]["model_fallbacks"] = {MODEL: ["custom-local:latest"]}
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

def test_terminal_model_failure_does_not_dispatch_configured_fallback(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)
    service.config["models"]["general"] = "custom-local:latest"
    service.model_policy = ModelExecutionPolicy(service.config)
    runtime.behavior = lambda **_kwargs: {
        "error": "invalid request contract", "error_code": "invalid_request",
        "retryable": False, "terminal": True,
    }
    result = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
        route={**ROUTE, "model": MODEL}, use_cache=False,
    )
    assert result["success"] is False
    assert [call["payload"]["model"] for call in runtime.calls] == [MODEL]

def test_terminal_model_failure_does_not_return_stale_success(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)
    service.stale_generation_cache = SimpleNamespace(get=MagicMock(return_value={"success": True, "text": "old"}))
    runtime.behavior = lambda **_kwargs: {
        "error": "invalid request contract", "error_code": "invalid_request",
        "retryable": False, "terminal": True,
    }
    result = _generate(service, route={"model_override": True})
    assert result["success"] is False
    service.stale_generation_cache.get.assert_not_called()

def test_terminal_fallback_does_not_inherit_primary_retryability(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)
    service.config["models"]["general"] = "custom-local:latest"
    service.config["resilience"]["model_fallbacks"] = {MODEL: ["custom-local:latest"]}
    service.model_policy = ModelExecutionPolicy(service.config)

    def behavior(**_kwargs):
        if len(runtime.calls) == 1:
            return {"error": "connection refused"}
        return {"error": "invalid request contract", "error_code": "invalid_request",
                "retryable": False, "terminal": True}

    runtime.behavior = behavior
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {"max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}})
    with execution_budget_scope(budget):
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
                                   route={**ROUTE, "model": MODEL}, use_cache=False)
    assert [call["payload"]["model"] for call in runtime.calls] == [MODEL, "custom-local:latest"]
    assert result["success"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False

def test_retryable_transport_failure_can_use_exact_stale_result(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)
    service.stale_generation_cache = SimpleNamespace(
        get=MagicMock(return_value={"success": True, "text": "previous exact result", "model": MODEL})
    )
    runtime.behavior = lambda **_kwargs: {"error": "connection refused"}
    result = _generate(service, route={"model_override": True})
    assert result["success"] is True
    assert result["stale_fallback"] is True
    assert result["text"] == "previous exact result"
    assert len(runtime.calls) == 1


def test_managed_cold_backend_reaches_scheduler(tmp_path):
    class StartingScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            assert self.runtime.ensure_running()
            return super().submit(model, **kwargs)

    scheduler = StartingScheduler()
    service, runtime, _ = _service(tmp_path, scheduler=scheduler)
    runtime.is_online = lambda: False
    runtime.ensure_running = MagicMock(return_value=True)
    scheduler.runtime = runtime
    result = _generate(service)
    assert result["success"] is True
    runtime.ensure_running.assert_called_once()
    assert len(scheduler.calls) == len(runtime.calls) == 1


def test_unmanaged_offline_backend_remains_unavailable(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    runtime.is_online = lambda: False
    result = _generate(service)
    assert result["error_code"] == "local_backend_unavailable"
    assert not scheduler.calls and not runtime.calls


@pytest.mark.parametrize("requested", [None, 256])
def test_review_default_fits_small_context_without_changing_explicit_budget(tmp_path, requested):
    service, runtime, _ = _service(tmp_path)
    args = {"code": "def add(a, b): return a + b"}
    if requested is not None:
        args["max_tokens"] = requested
    result = service.review(args)
    assert len(runtime.calls) == 1, result
    options = runtime.calls[0]["payload"]["options"]
    assert 0 < options["num_predict"] < options["num_ctx"]
    if requested is not None:
        assert options["num_predict"] == requested
    else:
        assert options["num_predict"] < 4096


def test_review_schema_keeps_citations_only_in_the_nonempty_verdict(tmp_path):
    service, _, _ = _service(tmp_path)
    captured = []
    service.delegate = lambda payload: captured.append(payload) or {"success": False}
    service.review({"code": "--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-old()\n+new()\n",
                    "changed_paths": ["example.py"]})
    schema = captured[0]["format"]
    passed, failed = schema["anyOf"]
    assert passed["properties"]["findings"] == {"type": "array", "maxItems": 0}
    finding = failed["properties"]["findings"]["items"]
    citation = finding["properties"]["citation"]
    assert citation["required"] == ["path", "line", "quote"]
    assert citation["additionalProperties"] is False
    assert citation["anyOf"]
    assert all(set(item["properties"]) == {"path", "line", "quote"} for item in citation["anyOf"])
    assert failed["properties"]["findings"]["minItems"] == 1


@pytest.mark.parametrize("requested", [0, 256])
def test_mcp_review_reaches_small_context_backend(tmp_path, monkeypatch, requested):
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.mcp_tools_task import local_ai_task

    service, runtime, _ = _service(tmp_path)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"models": {"general": MODEL}, "ollama": {"enabled": True}}))

    def post(path, payload, **kwargs):
        assert path == "/api/review"
        return service.review(payload)

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=post))
    local_ai_task(action="review", code="def add(a, b): return a + b", max_tokens=requested)
    assert len(runtime.calls) == 1
    options = runtime.calls[0]["payload"]["options"]
    assert options["num_predict"] < options["num_ctx"]
    if requested:
        assert options["num_predict"] == requested


@pytest.mark.parametrize("installed", [False, True])
def test_speculative_draft_uses_same_runtime_policy_for_installed_and_source(tmp_path, installed):
    service, _, _ = _service(tmp_path)
    if installed:
        service.config["_execution_manifest"] = {}
    calls = []
    advice = []

    def generate(model, prompt, system, max_tokens, temperature, **kwargs):
        calls.append((model, kwargs))
        if kwargs["source"] == "second-opinion":
            return {"success": True, "text": '{"approved":true,"confidence":0.8,"summary":"ok"}', "model": model}
        return {"success": True, "text": "return 42", "model": model}

    service._generate = generate
    service._request_laya_model_route = lambda *a, **k: advice.append(True)
    result = service.speculative_draft({"task": "Return 42", "root": str(tmp_path), "smart_review": True})
    assert result["success"] is True
    assert advice == [True]
    assert len(calls) == 2
    assert calls[0][1]["route"]["local_only"] is True
    assert calls[1][1]["route"]["local_only"] is True
    assert calls[0][1].get("allow_model_fallback", True) is True
    assert calls[1][1].get("use_cache", True) is True


@pytest.mark.parametrize("installed", [False, True])
def test_speculative_cascade_keeps_named_models_in_both_environments(tmp_path, installed):
    service, _, _ = _service(tmp_path)
    if installed:
        service.config["_execution_manifest"] = {}
    calls = []

    def generate(model, prompt, system, max_tokens, temperature, **kwargs):
        calls.append((model, kwargs))
        return {"success": True, "text": "return 42", "model": model}

    service._generate = generate
    result = service.speculative_draft({
        "task": "Return 42", "root": str(tmp_path),
        "use_cascade": True, "draft_model": "draft:fixture",
    })
    assert result["success"] is True
    assert result["cascade"] == ["draft:fixture", MODEL]
    assert [model for model, _ in calls] == ["draft:fixture", MODEL]
    assert all(kw["allow_model_fallback"] is False for _, kw in calls)
    assert all(kw["route"]["local_only"] is True for _, kw in calls)


def test_cancel_during_cpu_sampling_never_submits_generation(tmp_path, monkeypatch):
    service, runtime, scheduler = _service(tmp_path)
    runtime.cpu_route_device_for_model = lambda model: "none"
    runtime.cpu_memory_estimate_for_model = lambda *a, **kw: {"required_memory_bytes": 700_000_000}
    monkeypatch.setattr("local_ai_hub.backend_execution_identity.managed_cpu_execution_resource",
                        lambda *a, **kw: {"fixture": True})
    stop = threading.Event()
    scheduler.prime_cpu_resource_status = lambda **kwargs: stop.set()
    result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker", priority=5,
                               route=ROUTE, cancel_event=stop, use_cache=False)
    assert result["cancelled"] is True
    assert result.get("operation_not_started") is True, result
    assert not scheduler.calls
    assert not runtime.calls


def test_bounded_assist_uses_current_generation_resource_budget(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    service.config["models"]["heavy_code"] = "heavy:9b"
    service.config["model_execution"]["fast"] = {
        "context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768, "context_reserve_tokens": 8192,
    }
    service.config["model_execution"]["smart"] = {
        "context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768, "context_reserve_tokens": 8192,
    }
    service.model_policy = ModelExecutionPolicy(service.config)
    service.vram_balancer = SimpleNamespace(
        status=lambda **_kwargs: {"available": True, "vram_available_mb": 12000}
    )
    runtime.behavior = lambda **_kwargs: {
        **runtime.completed(), "response": '{"label":"ERROR","spans":["ERROR"]}'
    }
    request = {
        "task_kind": "classify", "purpose": "log_level", "language": "en",
        "text": "ERROR " + chr(0x1F600) * 7800,
        "labels": ["ERROR", "INFO"], "max_tokens": 128, "model": "heavy:9b",
    }
    result = service.assist(request)
    assert result["success"] is True, result
    assert len(runtime.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == "heavy:9b"
    assert runtime.calls[0]["payload"]["options"]["num_ctx"] > 16384


def test_fallback_keeps_task_context_strategy_and_applies_candidate_limit(tmp_path):
    service, runtime, scheduler = _service(tmp_path)
    service.config["models"]["reasoning"] = "heavy:9b"
    service.config["model_execution"]["smart"] = {
        "context_tokens": 16384, "large_context_tokens": 16384, "max_context_tokens": 16384,
    }
    service.model_policy = ModelExecutionPolicy(service.config)
    service._fallback_models = lambda _requested: [MODEL]
    runtime.behavior = lambda **_kwargs: (
        {"error": "connection refused"} if len(runtime.calls) == 1 else runtime.completed()
    )
    budget = ExecutionBudget.from_request(
        service.config, {"execution_budget": {"max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}}
    )
    with execution_budget_scope(budget):
        result = service._generate("heavy:9b", PROMPT, SYSTEM, 64, 0.0, source="reasoning", priority=5,
                                   route={"model": "heavy:9b"}, use_cache=False)
    assert result["success"] is True, result
    assert [call["payload"]["model"] for call in runtime.calls] == ["heavy:9b", MODEL]
    assert runtime.calls[0]["payload"]["options"]["num_ctx"] == 16384
    assert runtime.calls[1]["payload"]["options"]["num_ctx"] == 16384
    assert [call["request_context_tokens"] for call in scheduler.calls] == [
        call["payload"]["options"]["num_ctx"] for call in runtime.calls
    ]


def test_explicit_fast_model_keeps_reasoning_task_strategy(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)
    service.config["models"]["reasoning"] = "heavy:9b"
    service.config["model_execution"]["smart"] = {
        "context_tokens": 16384, "large_context_tokens": 16384, "max_context_tokens": 16384,
    }
    service.model_policy = ModelExecutionPolicy(service.config)
    result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="reasoning", priority=5,
                               route={"model": MODEL, "model_override": True}, use_cache=False)
    assert result["success"] is True, result
    assert runtime.calls[0]["payload"]["options"]["num_ctx"] == 16384


@pytest.mark.parametrize("flags", [
    {"success": False}, {"complete": False}, {"done": False}, {"incomplete": True}, {"partial": True},
    {"operation_not_started": True}, {"output_truncated": True},
    {"final_response_produced": False}, {"final_response_status": "truncated"},
])
def test_backend_explicitly_incomplete_output_is_not_success_or_cached(tmp_path, flags):
    service, runtime, _scheduler = _service(tmp_path)
    runtime.behavior = lambda **_kwargs: {"response": "unfinished", **flags}
    for _ in range(2):
        result = _generate(service)
        assert result["success"] is False
        assert result["error_code"] == "model_response_incomplete"
        assert result["incomplete"] is True
        assert result["text"] == "unfinished"
    assert len(runtime.calls) == 2


@pytest.mark.parametrize("text", [None, 42, ["text"], {"text": "value"}])
def test_nontext_provider_response_is_rejected_without_caching(tmp_path, text):
    service, runtime, _scheduler = _service(tmp_path)
    runtime.behavior = lambda **_kwargs: {"response": text, "done": True}
    for _ in range(2):
        result = _generate(service)
        assert result["success"] is False
        assert result["error_code"] == "invalid_provider_response"
    assert len(runtime.calls) == 2


@pytest.mark.parametrize("response", [None, [], "invalid"])
def test_nonobject_provider_result_does_not_retry(tmp_path, response):
    service, runtime, _scheduler = _service(tmp_path)
    runtime.behavior = lambda **_kwargs: response
    result = _generate(service)
    assert result["success"] is False
    assert result["error_code"] == "invalid_provider_response"
    assert result["outcome_unknown"] and result["cleanup_unconfirmed"]
    assert not result["retryable"]
    assert len(runtime.calls) == 1


@pytest.mark.parametrize("flag", [
    {"output_truncated": True}, {"stop_reason": "length"}, {"partial": True},
    {"complete": False}, {"incomplete": True}, {"operation_not_started": True},
    {"final_response_status": "truncated"},
])
def test_incomplete_cached_generation_is_not_reused(tmp_path, flag):
    service, runtime, _scheduler = _service(tmp_path)
    poisoned = {"success": True, "text": "incomplete cached answer", **flag}
    service.semantic_cache.get.return_value = (poisoned, 0.99)
    result = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="reason", priority=5,
        semantic_query=PROMPT,
    )
    assert result["success"] is True
    assert result["text"] != poisoned["text"]
    assert len(runtime.calls) == 1


@pytest.mark.parametrize("flag", [
    {"output_truncated": True}, {"stop_reason": "length"}, {"partial": True},
    {"complete": False}, {"incomplete": True}, {"operation_not_started": True},
    {"final_response_status": "truncated"},
])
def test_incomplete_stale_generation_cannot_replace_failure(tmp_path, flag):
    service, runtime, _scheduler = _service(tmp_path)
    service.stale_generation_cache = SimpleNamespace(
        get=MagicMock(return_value={"success": True, "text": "partial", **flag}),
    )
    runtime.behavior = lambda **_kwargs: {"error": "connection refused"}
    result = _generate(service, route={"model_override": True})
    assert result["success"] is False
    assert not result.get("stale_fallback")


def test_pending_semantic_cache_does_not_start_another_request(tmp_path):
    service, runtime, _scheduler = _service(tmp_path)
    service.semantic_cache.get.return_value = (
        {"success": True, "text": "partial", "in_progress": True}, 0.99,
    )
    result = service._generate(
        MODEL, PROMPT, SYSTEM, 64, 0.0, source="reason", priority=5, semantic_query=PROMPT,
    )
    assert result["success"] is False
    assert result["in_progress"] is True
    assert not runtime.calls


def test_generation_queue_limit_does_not_cancel_running_inference(tmp_path):
    from local_ai_hub.scheduler import AffinityScheduler
    from tests.scheduler_fixture_support import fresh_gpu_resource

    scheduling_runtime = SimpleNamespace(
        loaded_models=lambda: [MODEL],
        loaded_model_details=lambda **_kwargs: [{"name": MODEL, "context_length": 1_000_000}],
        prepare_model=lambda *_args, **_kwargs: [],
        resource_status=fresh_gpu_resource,
    )
    scheduler = AffinityScheduler(scheduling_runtime, {"server": {"state_dir": str(tmp_path)}})
    service, runtime, _ = _service(tmp_path, scheduler=scheduler)
    service.config["resilience"]["scheduler_wait_timeout_seconds"] = 0.15

    def slow_inference(**_kwargs):
        time.sleep(0.25)
        return runtime.completed()

    runtime.behavior = slow_inference
    try:
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker",
                                   priority=5, route=ROUTE, use_cache=False)
        assert result["success"] is True, result
        assert len(runtime.calls) == 1
    finally:
        scheduler.close()


@pytest.mark.parametrize("source,purpose", [
    ("preprocess:module", "module_card"),
    ("preprocess:project", "project_card"),
    ("preprocess:project_business_page", "project_business_logic"),
])
def test_preprocess_stage_reaches_physical_generation_boundary(tmp_path, source, purpose):
    from local_ai_hub.execution_admission import _TRANSPORT_POLICY
    from local_ai_hub.preprocess import ProjectPreprocessor

    service, runtime, _scheduler = _service(tmp_path)
    observed = []

    def respond(**_kwargs):
        _config, actual_source, route = _TRANSPORT_POLICY.get()
        observed.append((actual_source, route))
        return {"response": json.dumps({"summary": "source draft"}), "done": True,
                "done_reason": "stop", "prompt_eval_count": 40, "eval_count": 8,
                "_lah_provider": "ollama"}

    runtime.behavior = respond
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.config = service.config
    prep.cfg = {"background_request_timeout_seconds": 5}
    prep.services = service
    prep.background_gpu = None
    prep._gpu_yield = lambda: False
    prep._record_model_failure_trace = lambda *_args: None
    result = prep._run_background_generate(MODEL, PROMPT, SYSTEM, {}, 64, source)
    assert result["success"] is True
    assert len(runtime.calls) == len(observed) == 1
    assert observed[0][0] == source
    assert observed[0][1]["task_kind"] == "preprocess"
    assert observed[0][1]["purpose"] == purpose


def test_scheduler_admission_expiry_does_not_dispatch_or_retry(tmp_path):
    from local_ai_hub.scheduler import SchedulerAdmissionTimeoutError

    class ExpiredScheduler(InlineScheduler):
        def submit(self, *_args, **_kwargs):
            raise SchedulerAdmissionTimeoutError("expired before enqueue")

    service, runtime, _scheduler = _service(tmp_path, scheduler=ExpiredScheduler())
    result = _generate(service)
    assert result["operation_not_started"] is True
    assert result["error_code"] == "scheduler_admission_timeout"
    assert result["terminal"] is True and result["retryable"] is False
    assert runtime.calls == []


def test_caveman_fallback_uses_its_own_policy_and_original_prompt(tmp_path):
    service, runtime, _ = _service(tmp_path)
    fallback = "qwen3.8:27b"
    service.config["models"]["general"] = fallback
    service.config["resilience"]["model_fallbacks"] = {MODEL: [fallback]}
    service.config["token_saving"] = {"concise_local_output": True, "compress_local_input": True, "caveman_by_model": {"qwen*": False}}
    service.model_policy = ModelExecutionPolicy(service.config)
    runtime.behavior = lambda **_: {"error": "connection refused"} if len(runtime.calls) == 1 else runtime.completed()
    budget = ExecutionBudget.from_request(service.config, {"execution_budget": {"max_model_calls": 2, "max_model_switches": 1, "max_retries": 1}})
    prompt = "Classify this bounded  log: ERROR disk full."
    with execution_budget_scope(budget):
        result = service._generate(MODEL, prompt, SYSTEM, 64, 0.0, source="delegate:worker", priority=5, route={**ROUTE, "model": MODEL}, use_cache=False)
    assert result["success"] is True, result
    first, second = [call["payload"] for call in runtime.calls]
    assert "Caveman style" in first["system"]
    assert second["model"] == fallback and "Caveman style" not in second["system"]
    assert second["prompt"] == prompt


@pytest.mark.parametrize("source,route,expected", [
    ("pipeline:worker", {}, "fast"), ("pipeline:explorer-fallback", {}, "fast"),
    ("pipeline:worker-refine", {"task_strategy": "smart"}, "smart"),
    ("pipeline:worker", {"complexity": "heavy"}, "smart"),
    ("pipeline:worker", {"complexity": "heavy", "task_strategy": "fast"}, "fast"),
])
def test_shared_model_generation_uses_intent_without_switching(tmp_path, source, route, expected):
    service, runtime, scheduler = _service(tmp_path)
    service.config["models"].update({"general": MODEL, "reasoning": MODEL, "heavy_code": MODEL, "opencode": MODEL})
    service.config["model_execution"].update({"smart": {"context_tokens": 8192}, "opencode": {"context_tokens": 16384}})
    service.model_policy = ModelExecutionPolicy(service.config)
    runtime.supports_task_strategy_requests = True
    original_request = runtime.request_interruptible
    dispatched = []
    def request(endpoint, payload, *, task_strategy, **kwargs):
        dispatched.append(task_strategy)
        return original_request(endpoint, payload, **kwargs)
    runtime.request_interruptible = request
    result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source=source, priority=5,
                               route={**ROUTE, **route}, use_cache=False)
    assert result["success"] is True, result
    assert len(runtime.calls) == 1 and runtime.calls[0]["payload"]["model"] == MODEL
    assert runtime.calls[0]["payload"]["options"]["num_ctx"] == (4096 if expected == "fast" else 8192)
    assert scheduler.calls[0]["task_strategy"] == expected
    assert dispatched == [expected]


def test_preprocessing_direct_generation_never_uses_background_thinking(tmp_path, monkeypatch):
    service, runtime, _ = _service(tmp_path)
    monkeypatch.setattr(ModelExecutionPolicy, "_supports_thinking", staticmethod(lambda _model: True))
    service.config["model_execution"]["background"] = {"context_tokens": 4096, "max_context_tokens": 4096,
                                                           "thinking": True}
    route = {"task_kind": "preprocess", "purpose": "file_card", "domain": "code", "model_override": True}
    result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.2, source="preprocess:file-card",
                               priority=0, internal=True, use_cache=False, route=route)
    assert result["success"], result
    assert runtime.calls[-1]["payload"]["think"] is False

@pytest.mark.parametrize("race", [False, True])
def test_resident_preprocessing_uses_only_warm_scheduler_and_preserves_unstarted(tmp_path, race):
    from local_ai_hub.scheduler import AffinityScheduler
    service, runtime, scheduler = _service(tmp_path)
    model = "basalt:fixture"
    scheduler.resident_basalt_context_hint = lambda selected: 32768 if selected == model else None
    scheduler._resident_basalt_unstarted = AffinityScheduler._resident_basalt_unstarted
    warm_calls = []
    def submit_warm(selected, **kwargs):
        warm_calls.append((selected, kwargs))
        return scheduler._resident_basalt_unstarted() if race else kwargs["execute"]()
    scheduler.submit_resident_basalt = submit_warm
    result = service._generate(model, PROMPT, SYSTEM, 64, 0.2,
        source="preprocess:file-card", priority=0, internal=True, use_cache=False,
        format={"type": "object"}, allow_model_fallback=False, resident_basalt_only=True)
    assert len(warm_calls) == 1 and warm_calls[0][0] == model
    assert not scheduler.calls
    if race:
        assert result["error_code"] == "resident_basalt_unavailable"
        assert result["operation_not_started"] and result["request_not_sent"]
        assert not runtime.calls
    else:
        assert result["success"] is True
        assert runtime.calls[0]["payload"]["prompt"] == PROMPT
        assert runtime.calls[0]["payload"]["system"] == SYSTEM
        assert runtime.calls[0]["payload"]["think"] is False


@pytest.mark.parametrize("oversize", [False, True])
def test_resident_preprocessing_uses_available_role_context_or_proves_no_send(tmp_path, oversize):
    from local_ai_hub.scheduler import AffinityScheduler
    service, runtime, scheduler = _service(tmp_path)
    model = "basalt:fixture"
    service.config["basalt"] = {"enabled": True, "models": {model: {
        "pack": "fixture.basalt", "alias": "fixture", "executable": "fixture.exe",
        "python": "fixture.py", "context_tokens": 32768}}}
    service.config["model_execution"]["background"] = {"context_tokens": 8192, "background_context_tokens": 8192,
        "large_context_tokens": 16384, "max_context_tokens": 16384, "max_prompt_tokens": 12000,
        "context_reserve_tokens": 2048}
    scheduler.resident_basalt_context_hint = lambda selected: 32768 if selected == model else None
    scheduler._resident_basalt_unstarted = AffinityScheduler._resident_basalt_unstarted
    calls = []
    def submit_warm(selected, **kwargs):
        calls.append((selected, kwargs["context_tokens"]))
        return kwargs["execute"]()
    scheduler.submit_resident_basalt = submit_warm
    prompt = "source line with data\n" * (2600 if oversize else 1100)
    result = service._generate(model, prompt, SYSTEM, 64, 0.2, source="preprocess:file-card",
        priority=0, internal=True, use_cache=False, format={"type": "object"},
        allow_model_fallback=False, resident_basalt_only=True)
    if oversize:
        assert result["error_code"] == "context_budget_exceeded"
        assert result["operation_not_started"] and result["request_not_sent"]
        assert not calls and not runtime.calls
    else:
        assert result["success"] is True, result
        assert calls == [(model, 16384)]
        assert runtime.calls[0]["payload"]["prompt"] == prompt
        assert runtime.calls[0]["payload"]["options"]["num_ctx"] == 16384


@pytest.mark.parametrize("mode", ["warm", "cold", "race", "no_scope", "cache", "fallback", "late", "wrong", "generic_schema", "altered_schema"])
def test_opt_in_relevance_uses_only_exact_bounded_resident_lane(tmp_path, mode):
    from local_ai_hub.scheduler import AffinityScheduler
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    from contextlib import nullcontext
    from local_ai_hub.service_context import warm_relevance_response_schema
    service, runtime, scheduler = _service(tmp_path)
    model = "basalt:fixture"
    service.config["models"]["context_relevance_model"] = model
    service.config["basalt"] = {"enabled": True, "models": {model: {
        "pack": "fixture", "alias": "fixture", "executable": "fixture",
        "python": "fixture", "context_tokens": 32768}}}
    scheduler.resident_basalt_context_hint = lambda selected: None if mode == "cold" else 32768
    scheduler._resident_basalt_unstarted = AffinityScheduler._resident_basalt_unstarted
    deadline = MonotonicDeadline(3)
    calls = []
    def submit(selected, **kwargs):
        calls.append(selected)
        if mode == "race":
            return scheduler._resident_basalt_unstarted()
        if mode == "late":
            deadline.shorten_to(MonotonicDeadline(0))
        return kwargs["execute"]()
    scheduler.submit_resident_basalt = submit
    with (nullcontext() if mode == "no_scope" else resident_relevance_deadline_scope(deadline)):
        schema = warm_relevance_response_schema()
        if mode == "generic_schema": schema = {"type": "object"}
        if mode == "altered_schema": schema["properties"]["claims"]["maxItems"] = 17
        params = dict(source="context-relevance", priority=4, internal=True, use_cache=mode == "cache",
                      format=schema, allow_model_fallback=mode == "fallback", resident_basalt_only=True,
                      request_timeout_seconds=3.0, cancel_event=threading.Event())
        if mode in {"no_scope", "cache", "fallback", "generic_schema", "altered_schema"}:
            with pytest.raises(ValueError, match="bounded resident-only"):
                service._generate(model, PROMPT, SYSTEM, 64, 0.0, **params)
            result = {"success": False}
        else:
            result = service._generate("wrong" if mode == "wrong" else model, PROMPT, SYSTEM, 64, 0.0, **params)
    assert not scheduler.calls
    if mode == "warm":
        assert result["success"] is True, result
        assert calls == [model] and len(runtime.calls) == 1
        assert runtime.calls[0]["payload"]["think"] is False
        assert runtime.calls[0]["payload"]["format"] == warm_relevance_response_schema()
    else:
        assert result["success"] is False and not runtime.calls
        if mode == "late":
            assert result["error_code"] != "request_deadline_exceeded"
            assert result["request_not_sent"] is True and result["operation_not_started"] is True


@pytest.mark.parametrize("model", ["basalt:fixture", "basalt:unknown", "legacy-alias"])
def test_implicit_basalt_relevance_direct_generation_never_admits(tmp_path, model):
    from local_ai_hub.scheduler import AffinityScheduler
    service, runtime, scheduler = _service(tmp_path)
    service.config["models"] = {"fast_code": model}
    service.config["basalt"] = {"enabled": True, "models": {
        "basalt:fixture": {"pack": "fixture", "alias": "fixture", "executable": "fixture", "python": "fixture"},
        "legacy-alias": {"pack": "fixture", "alias": "fixture", "executable": "fixture", "python": "fixture"}}}
    scheduler._resident_basalt_unstarted = AffinityScheduler._resident_basalt_unstarted
    result = service._generate(model, PROMPT, SYSTEM, 64, 0.0, source="context-relevance", priority=4)
    assert result["request_not_sent"] and result["operation_not_started"]
    assert not runtime.calls and not scheduler.calls
