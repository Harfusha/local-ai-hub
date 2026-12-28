"""Deferred service boundary cases; inline fake provider, all state under tmp_path."""
from contextlib import nullcontext
import contextvars
import concurrent.futures
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices
from local_ai_hub import resilience
from local_ai_hub import services as services_module
from local_ai_hub.http_server import _api_result_http_response
from local_ai_hub.work_contracts import (
    WorkModelCallBudget, _WORK_MODEL_ATTEMPT, claim_work_model_first_attempt,
    release_unclaimed_work_model_candidate_attempts, reserve_work_model_attempt,
    reserve_work_model_candidate_attempt,
)


def _service(tmp_path, response):
    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 5},
        "ollama": {"enabled": True},
        "models": {"fast_code": "requested", "general": "alternate", "heavy_code": "heavy", "reasoning": "reason"},
        "hardware": {"profile": "balanced"},
        "_hardware": {"profile": "balanced", "ram": {"total_gb": 32}, "gpus": []},
        "cache": {"generation": False, "embeddings": False},
        "resilience": {"model_fallback_enabled": True, "serve_stale_on_error": True},
        "token_saving": {"compact_responses": False},
    }
    set_operational_mode(tmp_path, "active")

    class Runtime:
        def __init__(self):
            self.calls = []

        def is_online(self):
            return True

        def request(self, endpoint, payload, **kwargs):
            self.calls.append(payload["model"])
            return response

    class Scheduler:
        def status(self):
            return {}

        def submit(self, model, *, source, execute, **kwargs):
            return execute()

    runtime = Runtime()
    service = LocalAIServices(config, runtime, Scheduler(), MagicMock(), MagicMock(), MagicMock(), RepositoryTools(config))
    # These portable fakes exercise legacy recovery, independently of the installed
    # qualification gate covered by the execution-policy integration tests.
    config.pop("_execution_manifest", None)
    config.pop("_capability_evidence_path", None)
    service.stale_generation_cache = MagicMock()
    service.stale_generation_cache.get.return_value = {"success": True, "text": "STALE"}
    return service, runtime


def test_open_model_circuits_return_retryable_failure_without_backend_call(tmp_path):
    service, runtime = _service(tmp_path, {"done": True, "response": "unused"})
    service.stale_generation_cache.get.return_value = None
    service.breakers.allow = lambda _key: False

    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)

    assert result["success"] is False
    assert result["terminal"] is False
    assert result["retryable"] is True
    assert result["error_code"] == "model_circuit_open"
    assert result["retry_after_seconds"] == service.breakers.cooldown_seconds
    assert runtime.calls == []


@pytest.mark.parametrize("interruption", ["preempted", "admission_paused"])
def test_neutral_interruption_releases_half_open_probe(tmp_path, monkeypatch, interruption):
    service, runtime = _service(tmp_path, {"done": True, "response": "healthy"})
    tick = [10.0]
    monkeypatch.setattr(resilience, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    key = "model:requested"
    for _ in range(service.breakers.failure_threshold):
        service.breakers.failure(key)
    tick[0] += service.breakers.cooldown_seconds + 1.0

    def preempt(*_args, execute, cancel_event, **_kwargs):
        cancel_event.set()
        return execute()

    rejection = {"success": False, "error": "inference admission paused", "error_code": "admission_paused"}
    with monkeypatch.context() as interrupted:
        if interruption == "preempted":
            interrupted.setattr(service.scheduler, "submit", preempt)
        else:
            interrupted.setattr(service, "inference_admission", lambda _action: nullcontext(rejection), raising=False)
        result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)

    assert result["success"] is False
    assert runtime.calls == []
    state = service.breakers.status()[key]
    assert state["failures"] == service.breakers.failure_threshold
    assert not state["half_open_probe"]

    recovered = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)
    assert recovered["success"] is True
    assert runtime.calls == ["requested"]


@pytest.mark.parametrize("state", [{"_lah_partial_response": True}, {"outcome_unknown": True, "cleanup_unconfirmed": True}])
def test_partial_or_unknown_failure_never_replays_another_model_or_stale_cache(tmp_path, state):
    service, runtime = _service(tmp_path, {"error": "provider interrupted", **state})
    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)
    assert not result["success"] and result["terminal"] and not result["retryable"]
    assert all(result[key] for key in state)
    assert runtime.calls == ["requested"]
    service.stale_generation_cache.get.assert_not_called()


def test_nested_model_fallback_consumes_shared_work_call_budget(tmp_path, monkeypatch):
    service, runtime = _service(tmp_path, {"error": "connection refused"})
    requested_model = "qwen2.5-coder:3b"
    service.config["models"].update({"fast_code": requested_model, "general": "mistral-nemo:12b"})
    service.config["resilience"]["model_fallbacks"] = {requested_model: ["mistral-nemo:12b"]}
    # This test targets nested fallback budget accounting. Avoid the separate
    # shared-generation single-flight path, which correctly suppresses retries.
    monkeypatch.setattr(service.generation_cache, "get_or_compute_shared", None)
    shared = WorkModelCallBudget(1)
    assert shared.reserve()  # outer work executor reserves the logical call
    token = _WORK_MODEL_ATTEMPT.set({"budget": shared, "base_pending": True, "lock": threading.Lock()})
    try:
        result = service._generate(requested_model, "prompt", "system", 32, 0.0,
                                   source="delegate:solve", priority=5)
    finally:
        _WORK_MODEL_ATTEMPT.reset(token)

    assert result["success"] is False
    assert result["error_code"] == "work_model_call_budget_exhausted"
    assert result["terminal"] is True and result["retryable"] is False
    assert runtime.calls == [requested_model]
    assert shared.used == 1
    service.stale_generation_cache.get.assert_not_called()


def test_async_request_budget_caps_generation_deadline_and_reserves_provider_call(tmp_path):
    from local_ai_hub.request_budget import RequestBudget, bind_request_budget

    service, _runtime = _service(tmp_path, {"done": True, "response": "bounded"})
    budget = RequestBudget.create(
        "delegate", {"task": "prompt", "max_tokens": 64}, max_attempts=1,
        deadline_seconds=2.0, completion_reserve_seconds=1.5,
    )
    assert budget.reserve_attempt()["accepted"] is True
    reservations = []
    scheduler_timeouts = []

    def reserve(input_tokens, output_tokens):
        result = budget.reserve_provider_call(input_tokens, output_tokens)
        reservations.append((input_tokens, output_tokens, result))
        return {**result, "snapshot": budget.snapshot()}

    def submit(_model, *, execute, wait_timeout, **_kwargs):
        scheduler_timeouts.append(wait_timeout)
        return execute()

    service.scheduler.submit = submit
    with bind_request_budget(budget.snapshot(), reserve):
        result = service._generate(
            "requested", "prompt", "system", 64, 0.0,
            source="delegate:test", priority=5,
        )

    assert result["success"] is True
    assert 0 < scheduler_timeouts[0] <= 0.5
    assert reservations[0][1] == 64
    assert reservations[0][2]["accepted"] is True
    assert budget.provider_calls_reserved == 1
    assert budget.provider_output_reserved == 64


def test_candidate_grant_is_claimed_once_and_uncertain_result_is_not_refunded():
    shared = WorkModelCallBudget(1)
    assert shared.reserve()
    context = {"budget": shared, "base_pending": False, "candidate_first_attempt_pending": 1,
               "lock": threading.Lock()}
    token = _WORK_MODEL_ATTEMPT.set(context)
    try:
        assert release_unclaimed_work_model_candidate_attempts({"in_progress": True}) == 0
        assert context["candidate_first_attempt_pending"] == 1
        assert claim_work_model_first_attempt() is True
        assert claim_work_model_first_attempt() is False
    finally:
        _WORK_MODEL_ATTEMPT.reset(token)
    assert context["candidate_first_attempt_pending"] == 0
    assert shared.used == 1


def test_unclaimed_candidate_is_refunded_only_after_certain_result():
    released = []
    shared = WorkModelCallBudget(1, release_callback=lambda count: released.append(count) or True)
    assert shared.reserve()
    context = {"budget": shared, "base_pending": False, "candidate_first_attempt_pending": 1,
               "lock": threading.Lock()}
    token = _WORK_MODEL_ATTEMPT.set(context)
    try:
        assert release_unclaimed_work_model_candidate_attempts({"outcome_unknown": True}) == 0
        assert context["candidate_first_attempt_pending"] == 1
        assert release_unclaimed_work_model_candidate_attempts({"success": False, "cancelled": True}) == 1
    finally:
        _WORK_MODEL_ATTEMPT.reset(token)
    assert released == [1]
    assert context["candidate_first_attempt_pending"] == 0
    assert shared.used == 0


def test_candidate_reservation_keeps_protected_final_call_available():
    shared = WorkModelCallBudget(2)
    assert shared.reserve()
    context = {"budget": shared, "base_pending": True, "reserve_floor": 1,
               "lock": threading.Lock()}
    token = _WORK_MODEL_ATTEMPT.set(context)
    try:
        assert reserve_work_model_candidate_attempt() is True
        assert claim_work_model_first_attempt() is True
        assert reserve_work_model_candidate_attempt() is False
    finally:
        _WORK_MODEL_ATTEMPT.reset(token)
    assert shared.used == 1
    assert shared.reserve()


@pytest.mark.parametrize("include_lock", [False, True])
def test_shared_base_model_slot_is_claimed_once_across_threads(include_lock):
    shared = WorkModelCallBudget(1)
    assert shared.reserve()
    context = {"budget": shared, "base_pending": True}
    if include_lock:
        context["lock"] = threading.Lock()
    token = _WORK_MODEL_ATTEMPT.set(context)
    gate = threading.Barrier(3)
    try:
        contexts = [contextvars.copy_context() for _ in range(2)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(ctx.run, lambda: (gate.wait(), reserve_work_model_attempt())[1]) for ctx in contexts]
            gate.wait()
            answers = [future.result(timeout=3) for future in futures]
    finally:
        _WORK_MODEL_ATTEMPT.reset(token)

    assert sorted(answers) == [False, True]
    assert shared.used == 1


def test_recovered_context_provenance_survives_service_boundary_without_caching(tmp_path):
    metadata = {"original_num_ctx": 8192, "effective_num_ctx": 4096, "input_truncated": False}
    service, runtime = _service(tmp_path, {"done": True, "response": "ok", "context_recovery": metadata, "_lah_provider": "llama.cpp-sycl", "_lah_retry_count": 1})
    service.semantic_cache = MagicMock()
    service.semantic_cache.get.return_value = (None, 0.0)
    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5,
                               use_cache=True, semantic_query="query")
    assert result["success"] and result["context_recovery"] == metadata
    assert result["_lah_provider"] == "llama.cpp-sycl"
    assert runtime.calls == ["requested"]
    service.stale_generation_cache.set.assert_not_called()
    service.semantic_cache.set.assert_not_called()


def test_length_truncation_fails_without_fallback_when_no_alternate_exists(tmp_path):
    service, runtime = _service(tmp_path, {"done": True, "response": "partial", "done_reason": "length"})
    cache = MagicMock()
    cache.get.return_value = None
    service.generation_cache.enabled = True
    service.generation_cache.cache = cache
    service.semantic_cache = MagicMock()
    service.semantic_cache.get.return_value = (None, 0.0)
    result = service._generate("requested", "prompt", "system", 64, 0.0, source="delegate:test", priority=5,
                               use_cache=True, semantic_query="query")
    assert result["success"] is False and result["output_truncated"] is True
    assert result["status_code"] == 422
    assert _api_result_http_response(result)[0] == 422
    assert runtime.calls == ["requested"]
    cache.set.assert_not_called()
    service.semantic_cache.set.assert_not_called()
    service.stale_generation_cache.get.assert_not_called()
    service.stale_generation_cache.set.assert_not_called()


def test_completed_reasoning_truncation_uses_eligible_fallback(tmp_path, monkeypatch):
    from local_ai_hub import service_generation

    service, runtime = _service(tmp_path, {"done": True, "response": "unused"})
    service.config["resilience"]["model_fallbacks"] = {"requested": ["alternate"]}
    responses = [
        {"done": True, "response": "partial", "done_reason": "length"},
        {"done": True, "response": "complete answer", "done_reason": "stop"},
    ]

    def request(_endpoint, payload, **_kwargs):
        runtime.calls.append(payload["model"])
        return responses.pop(0)

    runtime.request = request
    result = service._generate(
        "requested", "prompt", "system", 4096, 0.0, source="delegate:reasoning", priority=5,
        use_cache=False,
    )

    assert result["success"] is True
    assert result["text"] == "complete answer"
    assert result["model"] == "alternate"
    assert runtime.calls == ["requested", "alternate"]


def test_reasoning_truncation_with_unknown_outcome_does_not_fall_back(tmp_path, monkeypatch):
    from local_ai_hub import service_generation

    service, runtime = _service(
        tmp_path,
        {"done": True, "response": "partial", "done_reason": "length", "outcome_unknown": True},
    )
    result = service._generate(
        "requested", "prompt", "system", 4096, 0.0, source="delegate:reasoning", priority=5,
        use_cache=False,
    )

    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert runtime.calls == ["requested"]


def test_reasoning_truncation_stays_failure_after_fallback_exhaustion(tmp_path, monkeypatch):
    from local_ai_hub import service_generation

    service, runtime = _service(tmp_path, {"done": True, "response": "unused"})
    service.config["resilience"]["model_fallbacks"] = {"requested": ["alternate"]}
    responses = [
        {"done": True, "response": "first partial", "done_reason": "length"},
        {"done": True, "response": "second partial", "done_reason": "length"},
    ]

    def request(_endpoint, payload, **_kwargs):
        runtime.calls.append(payload["model"])
        return responses.pop(0)

    runtime.request = request
    result = service._generate(
        "requested", "prompt", "system", 4096, 0.0, source="delegate:reasoning", priority=5,
        use_cache=False,
    )

    assert result["success"] is False
    assert result["output_truncated"] is True
    assert result["status_code"] == 422
    assert _api_result_http_response(result)[0] == 422
    assert runtime.calls == ["requested", "alternate"]


def test_reasoning_truncation_preserves_explicit_model_override(tmp_path, monkeypatch):
    from local_ai_hub import service_generation

    service, runtime = _service(
        tmp_path, {"done": True, "response": "partial", "done_reason": "length"}
    )
    result = service._generate(
        "requested", "prompt", "system", 4096, 0.0, source="delegate:reasoning", priority=5,
        use_cache=False, route={"model": "requested", "task_type": "reasoning", "model_override": True},
    )

    assert result["success"] is False
    assert result["output_truncated"] is True
    assert result["status_code"] == 422
    assert runtime.calls == ["requested"]


def test_complete_code_rejects_length_truncated_completion(tmp_path):
    service, runtime = _service(
        tmp_path, {"done": True, "response": "partial code", "done_reason": "length"}
    )

    result = service.complete_code({"prefix": "def ready():\n", "suffix": "", "max_tokens": 8})

    assert result["success"] is False
    assert result["error_code"] == "model_output_truncated"
    assert result["output_truncated"] is True
    assert result["stop_reason"] == "length"
    assert result["final_response_status"] == "truncated"
    assert result["terminal"] is True and result["retryable"] is False
    assert "completion" not in result
    assert runtime.calls == ["requested"]


def test_complete_code_preserves_terminal_repetition_loop_failure(tmp_path):
    service, runtime = _service(
        tmp_path,
        {
            "error": "model output repetition loop detected",
            "_lah_repetition_loop_detected": True,
            "_lah_retry_count": 2,
            "model": "requested",
            "outcome_unknown": True,
        },
    )

    result = service.complete_code({"prefix": "def ready():\n", "suffix": ""})

    assert result["success"] is False
    assert result["error_code"] == "model_repetition_loop"
    assert result["repetition_loop_detected"] is True
    assert result["outcome_unknown"] is True
    assert result["terminal"] is False and result["retryable"] is False
    assert result["retry_count"] == 2
    assert "completion" not in result
    assert runtime.calls == ["requested"]


@pytest.mark.parametrize("outcome_unknown", [False, True])
def test_installed_complete_code_rejects_repeated_output_marked_successful(tmp_path, outcome_unknown):
    service, _ = _service(tmp_path, {})
    service.config["_execution_manifest"] = {}
    service._generate = lambda *_args, **_kwargs: {
        "success": True, "text": "repeated completion", "_lah_repetition_loop_detected": True,
        "_lah_retry_count": "untrusted metadata", "outcome_unknown": outcome_unknown, "retryable": True,
    }

    result = service.complete_code({"prefix": "def ready():\n", "suffix": ""})

    assert result["success"] is False
    assert result["error_code"] == "model_repetition_loop"
    assert result["repetition_loop_detected"] is True
    assert result["outcome_unknown"] is outcome_unknown
    assert result["retryable"] is False
    assert result["retry_count"] == 0
    assert "completion" not in result


def test_complete_code_preserves_uncertain_backend_failure(tmp_path):
    service, _ = _service(tmp_path, {
        "error": "backend timed out after partial output",
        "error_code": "backend_timeout",
        "timed_out": True,
        "outcome_unknown": True,
        "cleanup_unconfirmed": True,
        "_lah_partial_response": True,
        "terminal": True,
        "retryable": False,
    })
    result = service.complete_code({"prefix": "def ready():\n", "suffix": ""})
    assert result["success"] is False
    assert result["error_code"] == "backend_timeout"
    assert all(result[key] is True for key in (
        "timed_out", "outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response"
    ))
    assert result["terminal"] is False and result["retryable"] is False
    assert result["retryable"] is False
    assert "completion" not in result


@pytest.mark.parametrize("state", [{"preempted": True}, {"timed_out": True}])
def test_cancel_and_timeout_do_not_substitute_stale_response(tmp_path, state):
    service, runtime = _service(tmp_path, {"error": "provider stopped", **state})
    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5)
    assert not result["success"] and runtime.calls == ["requested"]
    service.stale_generation_cache.get.assert_not_called()


@pytest.mark.parametrize("old_contract", ["completion", "origin"])
def test_completion_contract_separates_legacy_exact_semantic_and_stale_cache_keys(tmp_path, monkeypatch, old_contract):
    service, runtime = _service(tmp_path, {"done": True, "response": "fresh"})
    original_hash = services_module.stable_hash
    legacy = {}
    storage = {}
    scopes = []

    def hash_with_legacy_entry(value):
        if isinstance(value, dict) and isinstance(value.get("execution"), dict) and "stream_completion_contract" in value["execution"]:
            scopes.append(dict(value["execution"]))
            previous = {**value, "execution": dict(value["execution"])}
            if old_contract == "completion":
                previous["execution"]["stream_completion_contract"] = 2
            else:
                previous["execution"].pop("generation_origin_contract")
            old_key = original_hash(previous)
            obsolete = {"success": True, "text": "UNSAFE LEGACY", "model": "requested"}
            legacy[old_key] = obsolete
            storage[old_key] = obsolete
        return original_hash(value)

    monkeypatch.setattr(services_module, "stable_hash", hash_with_legacy_entry)
    cache = MagicMock()
    cache.get.side_effect = storage.get
    cache.set.side_effect = lambda key, value: storage.__setitem__(key, value)
    service.generation_cache.enabled = True
    service.generation_cache.cache = cache
    service.semantic_cache = MagicMock()
    service.semantic_cache.get.side_effect = lambda scope, query: (legacy.get(scope), 1.0)
    service.stale_generation_cache.get.side_effect = legacy.get
    result = service._generate("requested", "prompt", "system", 32, 0.0, source="delegate:test", priority=5,
                               semantic_query="query")
    assert legacy and scopes and all(scope["stream_completion_contract"] == 3 for scope in scopes)
    assert result["text"] == "fresh" and runtime.calls == ["requested"]
    assert all(value["text"] == "UNSAFE LEGACY" for value in legacy.values())


@pytest.mark.parametrize("context", [32768, 131072])
@pytest.mark.parametrize("task_type,strategy", [("reasoning", "smart"), ("general", "fast")])
def test_configured_native_text_route_is_not_qualified_by_task(tmp_path, monkeypatch, context, task_type, strategy):
    from local_ai_hub.basalt_profiles import MINICPM_MODEL
    from local_ai_hub import basalt_routes

    service, _runtime = _service(tmp_path, {"done": True, "response": "unused"})
    monkeypatch.setattr(basalt_routes, "configured_basalt_routes",
                        lambda _config: {MINICPM_MODEL: {"context_tokens": context}})

    class ReachedProfile(Exception):
        pass

    def stop_at_profile(*_args, **_kwargs):
        raise ReachedProfile

    monkeypatch.setattr(service.model_policy, "profile", stop_at_profile)
    route = {"model": MINICPM_MODEL, "advisory_model": MINICPM_MODEL,
             "local_only": True, "task_type": task_type, "task_strategy": strategy, "complexity": "high"}
    with pytest.raises(ReachedProfile):
        service._generate(MINICPM_MODEL, "prompt", "system", 32, 0.0,
                          source=f"delegate:{task_type}", priority=5, route=route)
