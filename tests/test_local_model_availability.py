from __future__ import annotations

from contextlib import contextmanager, nullcontext
from io import BytesIO
from types import SimpleNamespace
import threading
import time
from urllib.error import HTTPError

import pytest

import local_ai_hub.ollama as ollama_module
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.resilience import CircuitBreakerAdmission
from local_ai_hub.scheduler import AffinityScheduler, Job, QueueFullError, SchedulerTimeoutError
from local_ai_hub.services import LocalAIServices
from tests.scheduler_fixture_support import fresh_gpu_resource


class _ConfiguredLlamaCpp:
    def __init__(self, online: bool, models: list[str]) -> None:
        self.online = online
        self.models = models

    def is_online(self) -> bool:
        return self.online

    def available_models(self) -> list[str]:
        return list(self.models)


def _runtime_for_availability(llama_cpp: _ConfiguredLlamaCpp) -> OllamaRuntime:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"llama_cpp": {"fallback_to_ollama": False}}
    runtime.llama_cpp = llama_cpp
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    return runtime


def test_disabled_fallback_does_not_advertise_models_from_offline_llama_cpp() -> None:
    runtime = _runtime_for_availability(_ConfiguredLlamaCpp(False, ["configured.gguf"]))

    result = runtime.request("/api/tags")

    assert "error" in result
    assert result.get("models", []) == []


def test_installed_models_ignores_configured_llama_cpp_models_when_backend_offline() -> None:
    runtime = _runtime_for_availability(_ConfiguredLlamaCpp(False, ["configured.gguf"]))
    runtime.request = lambda *_args, **_kwargs: {"error": "backend unavailable"}

    assert runtime.installed_models() == []


def test_installed_models_uses_llama_cpp_models_only_when_backend_online() -> None:
    runtime = _runtime_for_availability(_ConfiguredLlamaCpp(True, ["configured.gguf"]))
    runtime.request = lambda *_args, **_kwargs: {"error": "Ollama unavailable"}

    assert runtime.installed_models() == ["configured.gguf"]


class _OfflineRuntime:
    def is_online(self) -> bool:
        return False


class _NoSubmitScheduler:
    def submit(self, *_args, **_kwargs):
        raise AssertionError("offline runtime must not enqueue model work")


class _TimeoutScheduler:
    def __init__(self):
        self.calls = 0
        self.cancel_events = []

    def submit(self, *_args, **_kwargs):
        self.calls += 1
        cancel_event = _kwargs.get("cancel_event")
        if cancel_event is not None:
            self.cancel_events.append(cancel_event)
        error = TimeoutError("job 17 did not finish before caller timeout (running)")
        error.error_code = "scheduler_caller_timeout"
        error.job_id = 17
        error.state = "running"
        raise error


class _PassthroughCache:
    def get_or_compute(self, _key, compute):
        return compute(), False, False


class _NoSemanticCache:
    def get(self, *_args, **_kwargs):
        return None, 0.0

    def set(self, *_args, **_kwargs):
        return None


class _NoStaleCache:
    def get(self, _key):
        return None

    def set(self, *_args, **_kwargs):
        return None


class _Breakers:
    def allow(self, _key):
        return CircuitBreakerAdmission(True)

    def success(self, _key, *, probe_generation=None, admission_epoch=None):
        return None

    def failure(self, _key, *, probe_generation=None, admission_epoch=None):
        return None


class _Telemetry:
    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: None


def _offline_services() -> LocalAIServices:
    services = object.__new__(LocalAIServices)
    services.config = {
        "models": {"fast_code": "fast", "general": "general"},
        "token_saving": {"max_local_input_tokens": 4096, "max_local_output_tokens": 512},
        "model_execution": {"fast": {"context_tokens": 4096, "max_context_tokens": 4096}},
        "resilience": {"model_fallback_enabled": True, "max_model_fallbacks": 2},
        "ollama": {"keep_alive": "-1"},
    }
    services.runtime = _OfflineRuntime()
    services.scheduler = _NoSubmitScheduler()
    services.model_policy = ModelExecutionPolicy(services.config)
    services.semantic_cache = _NoSemanticCache()
    services.generation_cache = _PassthroughCache()
    services.stale_generation_cache = _NoStaleCache()
    services.breakers = _Breakers()
    services.telemetry = _Telemetry()
    services.artifacts = SimpleNamespace(compact=lambda result, *, kind: result)
    services.tuner = None
    services.vram_balancer = None
    services.fallback_count = 0
    services._semantic_lock_guard = threading.Lock()
    services._semantic_scope_locks = {}
    return services


@pytest.mark.parametrize(("source", "background"), [("preprocess:file-card", True), ("delegate:general", False)])
def test_shared_generation_uses_the_scheduler_lane_for_its_source(source, background) -> None:
    services = _offline_services()
    services.runtime = SimpleNamespace(
        is_online=lambda: True,
        request=lambda *_args: {"response": "Generated response."},
    )
    services.inference_admission = lambda _action: nullcontext(None)
    slots = []

    def submit(_model, *, execute, **kwargs):
        slots.append(kwargs.get("background", False))
        return execute()

    services.scheduler = SimpleNamespace(submit=submit)

    result = services._generate("fast", "Fixture request", "", 32, 0.0,
                                source=source, priority=0, internal=True, use_cache=False)

    assert result["success"] is True, result
    assert slots == [background]


def test_vram_status_accessor_does_not_hide_unexpected_errors() -> None:
    services = _offline_services()

    class BrokenBalancer:
        def status(self):
            raise RuntimeError("unexpected status failure")

    services.vram_balancer = BrokenBalancer()

    with pytest.raises(RuntimeError, match="unexpected status failure"):
        services._available_vram_mb()


def test_tuner_observation_logs_expected_metric_errors_without_payload(caplog) -> None:
    services = object.__new__(LocalAIServices)

    class BrokenTuner:
        @staticmethod
        def observe(*_args, **_kwargs):
            raise ValueError("private model metric payload")

    services.tuner = BrokenTuner()

    with caplog.at_level("DEBUG", logger="local_ai_hub.services"):
        services._observe_tuner_safely("model", {"eval_count": "invalid"}, 12.0)

    messages = [record.getMessage() for record in caplog.records]
    assert any("Model tuning observation skipped (ValueError)" in message for message in messages)
    assert all("private" not in message and "invalid" not in message for message in messages)


def test_tuner_observation_propagates_unexpected_errors() -> None:
    services = object.__new__(LocalAIServices)

    class BrokenTuner:
        @staticmethod
        def observe(*_args, **_kwargs):
            raise RuntimeError("unexpected tuner programming failure")

    services.tuner = BrokenTuner()

    with pytest.raises(RuntimeError, match="unexpected tuner programming failure"):
        services._observe_tuner_safely("model", {}, 12.0)


def test_generate_fails_fast_without_backend_and_skips_scheduler() -> None:
    services = _offline_services()

    result = LocalAIServices._generate(
        services,
        "fast",
        "tiny",
        "",
        64,
        0.0,
        source="delegate:general",
        priority=5,
    )

    assert result["success"] is False
    assert result["retryable"] is True
    assert result["error_code"] == "local_backend_unavailable"


def test_generate_persists_semantic_cache_result_once() -> None:
    services = _offline_services()

    class _OnlineRuntime:
        def is_online(self) -> bool:
            return True

        def request(self, _endpoint, _payload):
            return {"response": "A useful generated response."}

    class _InlineScheduler:
        def submit(self, _model, *, source, execute, **_kwargs):
            return execute()

    class _RecordingSemanticCache(_NoSemanticCache):
        def __init__(self) -> None:
            self.writes = []

        def set(self, scope, query, value):
            self.writes.append((scope, query, value))

    semantic_cache = _RecordingSemanticCache()
    services.runtime = _OnlineRuntime()
    services.scheduler = _InlineScheduler()
    services.semantic_cache = semantic_cache
    services.inference_admission = lambda _action: nullcontext(None)

    result = LocalAIServices._generate(
        services,
        "fast",
        "A bounded test request",
        "",
        64,
        0.0,
        source="delegate:general",
        priority=5,
    )

    assert result["success"] is True
    assert len(semantic_cache.writes) == 1


def test_async_job_cancel_reaches_running_model_transport_across_threads() -> None:
    from local_ai_hub.async_jobs import _JOB_CANCELLED

    services = _offline_services()
    job_cancel = threading.Event()
    started = threading.Event()
    observed_cancel = threading.Event()
    outcomes = []

    class Runtime:
        def is_online(self):
            return True

        def request_interruptible(self, _endpoint, _payload, *, should_stop, **kwargs):
            started.set()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if should_stop():
                    observed_cancel.set()
                    return {"success": False, "preempted": True, "error": "cancelled"}
                threading.Event().wait(0.01)
            return {"error": "test backend timed out"}

    class ThreadScheduler:
        def submit(self, _model, *, source, execute, **kwargs):
            results = []
            worker = threading.Thread(target=lambda: results.append(execute()))
            worker.start()
            worker.join(timeout=3)
            assert not worker.is_alive()
            return results[0]

    services.runtime = Runtime()
    services.scheduler = ThreadScheduler()
    services.inference_admission = lambda _action: nullcontext(None)

    def run_job():
        token = _JOB_CANCELLED.set(job_cancel.is_set)
        try:
            outcomes.append(services._generate("fast", "bounded request", "", 64, 0.0,
                                               source="delegate:general", priority=5))
        finally:
            _JOB_CANCELLED.reset(token)

    job = threading.Thread(target=run_job)
    job.start()
    try:
        assert started.wait(2), "model call did not start"
        job_cancel.set()
        assert observed_cancel.wait(0.8), "job cancellation did not reach transport"
    finally:
        job_cancel.set()
        job.join(timeout=4)
    assert not job.is_alive()
    assert outcomes and outcomes[0]["success"] is False


def test_linked_cancel_preserves_local_event_and_fails_closed():
    from local_ai_hub.services import _LinkedCancelEvent

    local = threading.Event()
    linked = _LinkedCancelEvent(local, lambda: False)
    assert not linked.is_set()
    local.set()
    assert linked.is_set()
    other = threading.Event()
    _LinkedCancelEvent(other, lambda: False).set()
    assert other.is_set()
    broken = _LinkedCancelEvent(threading.Event(), lambda: 1 / 0)
    assert broken.is_set()


def test_cancelled_scheduler_worker_without_cleanup_is_outcome_unknown():
    from local_ai_hub.scheduler import SchedulerCancelledError

    services = _offline_services()
    services.runtime = type("OnlineRuntime", (), {"is_online": lambda self: True})()
    pending_worker = SimpleNamespace(id=7, done=threading.Event())

    class CancelledScheduler:
        def submit(self, *_args, **_kwargs):
            raise SchedulerCancelledError(pending_worker, "running")

    services.scheduler = CancelledScheduler()
    result = services._generate("fast", "bounded request", "", 64, 0.0,
                                source="delegate:general", priority=5)
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["cleanup_unconfirmed"] is True
    assert result.get("cancelled") is not True


def test_generation_failure_retains_last_actual_scheduler_admission():
    services = _offline_services()
    services.runtime = type("OnlineRuntime", (), {"is_online": lambda self: True})()
    class RejectingScheduler:
        def __init__(self):
            self.models = []
        def submit(self, model, *_args, **_kwargs):
            self.models.append(model)
            raise QueueFullError("insufficient VRAM for model admission", admission={
                "state": "rejected", "reason": "vram_budget", "retryable": True})
    services.scheduler = RejectingScheduler()
    result = services._generate("fast", "bounded request", "", 64, 0.0,
                                source="second-opinion", priority=5)
    assert result["success"] is False
    assert result["last_admission_state"] == "rejected"
    assert result["last_admission_reason"] == "vram_budget"
    assert result["last_admission_model"] == services.scheduler.models[-1]


def test_generation_does_not_invent_scheduler_admission():
    services = _offline_services()
    services.runtime = type("OnlineRuntime", (), {"is_online": lambda self: True})()
    class BrokenScheduler:
        def submit(self, *_args, **_kwargs):
            raise RuntimeError("transport unavailable")
    services.scheduler = BrokenScheduler()
    result = services._generate("fast", "bounded request", "", 64, 0.0,
                                source="second-opinion", priority=5)
    assert result["success"] is False
    assert not any(key.startswith("last_admission_") for key in result)


def test_model_length_stop_is_partial_not_success_or_retry():
    from contextlib import nullcontext
    services = _offline_services()
    calls = []
    class Runtime:
        def is_online(self): return True
        def request(self, *_args, **_kwargs):
            calls.append("request")
            return {"response": "A partial answer", "done": True, "done_reason": "length"}
    class Scheduler:
        def submit(self, _model, *, execute, **_kwargs): return execute()
    services.runtime = Runtime()
    services.scheduler = Scheduler()
    services.inference_admission = lambda _action: nullcontext(None)
    result = services._generate("fast", "bounded request", "", 64, 0.0,
                                source="delegate:general", priority=5)
    assert result["success"] is False and result["output_truncated"] is True
    assert result["stop_reason"] == "length" and result["text"] == "A partial answer"
    assert result["terminal"] is True and result["retryable"] is False
    assert result["_lah_backend_completed"] is True
    assert "_cacheable" not in result and calls == ["request"]


def test_completed_preprocess_draft_truncation_uses_configured_primary_once():
    from contextlib import nullcontext

    services = _offline_services()
    draft_model = "fixture-preprocess:draft"
    primary_model = "qwen3.5:4b-q4_K_M"
    services.config["preprocessing"] = {
        "model": primary_model,
        "draft_model": draft_model,
    }
    services.model_policy = ModelExecutionPolicy(services.config)
    requested_models = []

    class Runtime:
        def is_online(self):
            return True

        def request_stream(self, _endpoint, payload, _on_chunk, **_kwargs):
            model = str(payload.get("model", ""))
            requested_models.append(model)
            if model == draft_model:
                return {"response": '{"purpose":', "done": True, "done_reason": "length"}
            return {"response": '{"purpose":"grounded"}', "done": True, "done_reason": "stop"}

    class Scheduler:
        def submit(self, _model, *, execute, **_kwargs):
            return execute()

    services.runtime = Runtime()
    services.scheduler = Scheduler()
    services.inference_admission = lambda _action: nullcontext(None)

    result = LocalAIServices._generate(
        services, draft_model, "bounded facts", "", 64, 0.0,
        source="preprocess:draft-card", priority=0, allow_model_fallback=True,
    )

    assert result["success"] is True
    assert result["model"] == primary_model
    assert result["fallback_used"] is True
    assert requested_models == [draft_model, primary_model]


def test_preprocess_truncation_without_confirmed_backend_completion_does_not_fallback():
    from contextlib import nullcontext

    services = _offline_services()
    draft_model = "fixture-preprocess:draft"
    primary_model = "qwen3.5:4b-q4_K_M"
    services.config["preprocessing"] = {
        "model": primary_model,
        "draft_model": draft_model,
    }
    services.model_policy = ModelExecutionPolicy(services.config)
    requested_models = []

    class Runtime:
        def is_online(self):
            return True

        def request_stream(self, _endpoint, payload, _on_chunk, **_kwargs):
            requested_models.append(str(payload.get("model", "")))
            return {"response": '{"purpose":', "done": False, "done_reason": "length"}

    class Scheduler:
        def submit(self, _model, *, execute, **_kwargs):
            return execute()

    services.runtime = Runtime()
    services.scheduler = Scheduler()
    services.inference_admission = lambda _action: nullcontext(None)

    result = LocalAIServices._generate(
        services, draft_model, "bounded facts", "", 64, 0.0,
        source="preprocess:draft-card", priority=0, allow_model_fallback=True,
    )

    assert result["success"] is False
    assert result["output_truncated"] is True
    assert result.get("_lah_backend_completed") is not True
    assert requested_models == [draft_model]


@pytest.mark.parametrize("reason", ["stop", None])
def test_model_normal_or_unreported_stop_does_not_invent_truncation(reason):
    from contextlib import nullcontext
    services = _offline_services()
    class Runtime:
        def is_online(self): return True
        def request(self, *_args, **_kwargs):
            return {"response": "Complete answer.", **({"done_reason": reason} if reason else {})}
    class Scheduler:
        def submit(self, _model, *, execute, **_kwargs): return execute()
    services.runtime = Runtime()
    services.scheduler = Scheduler()
    services.inference_admission = lambda _action: nullcontext(None)
    result = services._generate("fast", "bounded request", "", 64, 0.0,
                                source="delegate:general", priority=5)
    assert result["success"] is True and result.get("output_truncated") is not True


@pytest.mark.parametrize("done", [None, False, 1, "true"])
def test_length_without_boolean_completion_does_not_claim_backend_completed(done):
    from contextlib import nullcontext
    services = _offline_services()
    class Runtime:
        def is_online(self): return True
        def request(self, *_args, **_kwargs): return {"response": "partial", "done_reason": "length", "done": done}
    class Scheduler:
        def submit(self, _model, *, execute, **_kwargs): return execute()
    services.runtime = Runtime()
    services.scheduler = Scheduler()
    services.inference_admission = lambda _action: nullcontext(None)
    result = services._generate("fast", "bounded request", "", 64, 0.0,
                                source="delegate:general", priority=5)
    assert result["success"] is False and result["output_truncated"] is True
    assert result.get("_lah_backend_completed") is not True


def test_generate_preserves_unresolved_scheduler_timeout_metadata() -> None:
    services = _offline_services()
    services.runtime = type("OnlineRuntime", (), {"is_online": lambda self: True})()
    services.scheduler = _TimeoutScheduler()

    result = LocalAIServices._generate(
        services,
        "fast",
        "A bounded test request",
        "",
        64,
        0.0,
        source="delegate:general",
        priority=5,
    )

    assert result["success"] is False
    assert result["retryable"] is False
    assert result["terminal"] is False
    assert result["error_code"] == "scheduler_caller_timeout"
    assert result["scheduler_job_id"] == 17
    assert result["scheduler_state"] == "running"
    assert result["outcome_unknown"] is True
    assert result["in_progress"] is True
    assert "job 17 did not finish" in result["error"]
    assert services.scheduler.calls == 1  # do not start a fallback beside a timed-out job
    assert len(services.scheduler.cancel_events) == 1
    assert services.scheduler.cancel_events[0].is_set()


@pytest.mark.parametrize("allow_model_fallback", [True, False])
def test_generate_fallback_does_not_downgrade_model_tier(allow_model_fallback) -> None:
    services = _offline_services()
    requested_model = "qwen2.5-coder:7b"
    fallback_model = "qwen2.5-coder:14b"
    services.config["resilience"]["model_fallbacks"] = {requested_model: [fallback_model]}
    services.config["models"] = {
        "fast_code": "qwen2.5-coder:3b",
        "general": "qwen2.5-coder:3b",
        "heavy_code": requested_model,
        "reasoning": fallback_model,
    }
    services.model_policy = ModelExecutionPolicy(services.config)
    requested_models: list[str] = []

    class _FailingRuntime:
        def is_online(self) -> bool:
            return True

        def request_stream(self, _endpoint, payload, _on_chunk, **_kwargs):
            from local_ai_hub.execution_admission import admit_transport

            model = str(payload.get("model", ""))
            requested_models.append(model)
            assert admit_transport(self, _endpoint, payload, provider="ollama") is None
            mismatch = admit_transport(self, _endpoint, {**payload, "model": "other"}, provider="ollama")
            assert mismatch is not None and mismatch["error_code"] == "model_route_mismatch"
            if model == requested_model:
                return {
                    "_lah_repetition_loop_detected": True,
                    "_lah_partial_response": True,
                    "_lah_backend_completed": True,
                    "outcome_unknown": False,
                    "error": "model output repetition loop detected",
                }
            return {"response": "No actionable defects found."}

    class _InlineScheduler:
        def submit(self, _model, *, source, execute, **_kwargs):
            return execute()

    services.runtime = _FailingRuntime()
    services.scheduler = _InlineScheduler()

    result = LocalAIServices._generate(
        services,
        requested_model,
        "Review this large patch for correctness and evidence.",
        "",
        64,
        0.0,
        source="review",
        priority=5,
        allow_model_fallback=allow_model_fallback,
    )

    assert result["success"] is allow_model_fallback, result
    assert requested_models == ([requested_model, fallback_model] if allow_model_fallback else [requested_model])
    if allow_model_fallback:
        assert result["fallback_used"] is True
        assert result["model"] == fallback_model
    else:
        assert result["error_code"] == "model_repetition_detected"


@pytest.mark.parametrize("extra", [
    {"_lah_backend_completed": False}, {"outcome_unknown": True},
    {"cleanup_unconfirmed": True}, {"terminal": False}, {"retryable": False},
])
def test_repetition_fallback_requires_confirmed_completion(extra):
    services = _offline_services()
    services.config["models"] = {"heavy_code": "code:7b", "reasoning": "reason:14b"}
    services.config["resilience"]["model_fallbacks"] = {"code:7b": ["reason:14b"]}
    services.model_policy = ModelExecutionPolicy(services.config)
    calls = []

    def request_stream(_endpoint, payload, _on_chunk, **_kwargs):
        calls.append(payload["model"])
        return {"error": "repetition", "_lah_repetition_loop_detected": True,
                "_lah_partial_response": True, "_lah_backend_completed": True, **extra}

    services.runtime = SimpleNamespace(is_online=lambda: True, request_stream=request_stream)
    services.scheduler = SimpleNamespace(submit=lambda _model, *, execute, **_kwargs: execute())
    result = LocalAIServices._generate(services, "code:7b", "Review code", "", 64, 0.0,
                                       source="review", priority=5, allow_model_fallback=True, use_cache=False)
    assert result["success"] is False
    assert calls == ["code:7b"]


def _scheduler_harness(*, max_queue: int = 4) -> AffinityScheduler:
    scheduler = object.__new__(AffinityScheduler)
    scheduler.runtime = SimpleNamespace(resource_status=fresh_gpu_resource)
    scheduler.unload_others = True
    scheduler.config = {"scheduler": {}}
    scheduler._cond = threading.Condition()
    scheduler._pending = []
    scheduler._job_id = 0
    scheduler._model_blocked_until = {}
    scheduler._model_last_error = {}
    scheduler._stats = {
        "submitted": 0,
        "background_submitted": 0,
        "queue_rejections": 0,
        "caller_timeouts": 0,
        "cancelled_pending": 0,
    }
    scheduler.max_queue = max_queue
    scheduler.max_caller_wait_timeout = 0.05
    scheduler.default_caller_wait_timeout = 0.05
    scheduler._foreground_preempt_hook = None
    scheduler._foreground_preempting = False
    scheduler._background_gpu_lease = False
    scheduler._external_gpu_path = None
    scheduler._external_gpu_token = None
    scheduler._external_gpu_owned = False
    scheduler._internal_gpu_digest = None
    scheduler._internal_gpu_uncertain = False
    scheduler._gpu_prepare_in_progress = False
    scheduler._switch_not_started = False
    scheduler._foreground_generation = 0
    scheduler._last_foreground_activity = time.monotonic()
    scheduler._active_model = "model"
    scheduler.background_idle_grace = 0.0
    return scheduler


def test_scheduler_rejects_global_queue_overflow() -> None:
    global_limited = _scheduler_harness(max_queue=1)
    global_limited.enqueue("model", source="test", execute=lambda: {})
    with pytest.raises(QueueFullError):
        global_limited.enqueue("model", source="other-source", execute=lambda: {})
    assert len(global_limited._pending) == 1


@pytest.mark.parametrize(("requested", "effective"), [(None, 0.05), (0.01, 0.01), (0.5, 0.05)])
def test_scheduler_pending_timeout_releases_queue_slot(requested, effective) -> None:
    scheduler = _scheduler_harness(max_queue=1)

    with pytest.raises(SchedulerTimeoutError) as timeout:
        scheduler.submit("model", source="test", execute=lambda: {}, wait_timeout=requested)

    assert timeout.value.state == "pending"
    assert timeout.value.wait_timeout == effective
    assert scheduler._pending == []
    assert scheduler._stats["cancelled_pending"] == 1
    replacement = scheduler.enqueue("model", source="test", execute=lambda: {})
    assert scheduler._pending == [replacement]


def test_expired_pending_job_does_not_block_ready_background_job() -> None:
    scheduler = _scheduler_harness()
    now = time.monotonic()
    expired = Job(id=1, model="model", source="test", priority=9, execute=lambda: {}, deadline=now)
    ready = Job(id=2, model="model", source="test", priority=1, execute=lambda: {}, background=True)
    scheduler._pending = [expired, ready]

    assert scheduler._eligible_jobs(now) == [ready]


def test_scheduler_priority_aging_eventually_serves_old_foreground_job() -> None:
    scheduler = _scheduler_harness()
    now = time.monotonic()
    old = Job(id=1, model="model", source="test", priority=0, execute=lambda: {})
    old.created_at = now - 400
    fresh = Job(id=2, model="model", source="test", priority=9, execute=lambda: {})

    selected = scheduler._choose_job_for_active_model(now, [fresh, old])

    assert selected is old


def test_scheduler_timeout_signals_running_job_and_keeps_capacity_until_exit() -> None:
    scheduler = _scheduler_harness()
    scheduler.max_caller_wait_timeout = 0.3
    scheduler.default_caller_wait_timeout = 0.3
    scheduler._inflight = 0
    scheduler._inflight_background = 0
    scheduler._inflight_jobs = {}
    scheduler._stats.update({"completed": 0, "failed": 0, "background_completed": 0, "background_failed": 0})
    cancel_event = threading.Event()
    execute_started = threading.Event()
    cancel_observed = threading.Event()
    allow_finish = threading.Event()
    submit_errors: list[BaseException] = []

    def execute() -> dict[str, bool]:
        execute_started.set()
        if cancel_event.wait(timeout=2.0):
            cancel_observed.set()
        allow_finish.wait(timeout=2.0)
        return {"success": True}

    def submit() -> None:
        try:
            scheduler.submit("model", source="test", execute=execute, wait_timeout=0.3, cancel_event=cancel_event)
        except BaseException as exc:
            submit_errors.append(exc)

    submitter = threading.Thread(target=submit, daemon=True)
    submitter.start()
    runner: threading.Thread | None = None
    try:
        deadline = time.monotonic() + 1.0
        with scheduler._cond:
            while not scheduler._pending and time.monotonic() < deadline:
                scheduler._cond.wait(timeout=0.01)
            assert scheduler._pending
            job = scheduler._pending.pop(0)
            job.dispatched_at = time.monotonic()
            scheduler._inflight = 1
            scheduler._inflight_jobs[job.id] = job

        runner = threading.Thread(target=scheduler._run_job, args=(job,), daemon=True)
        runner.start()
        assert execute_started.wait(timeout=1.0)
        submitter.join(timeout=1.0)

        assert not submitter.is_alive()
        assert len(submit_errors) == 1
        assert isinstance(submit_errors[0], SchedulerTimeoutError)
        assert submit_errors[0].state == "running"
        assert cancel_event.is_set()
        assert cancel_observed.wait(timeout=1.0)
        with scheduler._cond:
            assert scheduler._inflight == 1
            assert job.id in scheduler._inflight_jobs
    finally:
        allow_finish.set()
        if runner is not None:
            runner.join(timeout=2.0)
        submitter.join(timeout=2.0)


def test_scheduler_external_cancel_removes_pending_job_promptly() -> None:
    scheduler = _scheduler_harness()
    scheduler.max_caller_wait_timeout = 0.8
    scheduler.default_caller_wait_timeout = 0.8
    cancel_event = threading.Event()
    submit_done = threading.Event()
    submit_errors: list[BaseException] = []

    def submit() -> None:
        try:
            scheduler.submit(
                "model", source="test", execute=lambda: {},
                wait_timeout=0.8, cancel_event=cancel_event,
            )
        except BaseException as exc:
            submit_errors.append(exc)
        finally:
            submit_done.set()

    submitter = threading.Thread(target=submit, daemon=True)
    submitter.start()
    try:
        deadline = time.monotonic() + 0.5
        with scheduler._cond:
            while not scheduler._pending and time.monotonic() < deadline:
                scheduler._cond.wait(timeout=0.01)
            assert scheduler._pending

        cancel_event.set()

        assert submit_done.wait(timeout=0.25), "external cancellation did not wake the queued caller promptly"
        assert scheduler._pending == []
        assert len(submit_errors) == 1
        assert isinstance(submit_errors[0], InterruptedError)
        assert getattr(submit_errors[0], "state", None) == "pending"
        assert scheduler._stats["cancelled_pending"] == 1
    finally:
        cancel_event.set()
        submitter.join(timeout=1.0)

    assert scheduler._pending == []


def test_scheduler_prepare_cancel_keeps_same_model_waiters_and_avoids_cooldown() -> None:
    scheduler = _scheduler_harness()
    scheduler._stats.update({
        "switch_time_ms": 0.0,
        "evictions": 0,
        "model_switch_failures": 0,
        "model_switches": 0,
    })
    scheduler.switch_failure_cooldown = 1.0
    scheduler._active_model = "previous"
    scheduler._active_since = time.monotonic()
    scheduler._switching = True

    first_cancel = threading.Event()
    second_cancel = threading.Event()
    first = scheduler.enqueue("target", source="test", execute=lambda: {})
    second = scheduler.enqueue("target", source="test", execute=lambda: {})
    expired = scheduler.enqueue("target", source="test", execute=lambda: {})
    first.cancel_event = first_cancel
    second.cancel_event = second_cancel
    expired.cancel_event = threading.Event()
    expired.deadline = time.monotonic() - 1.0

    class _CancelledPreparation(InterruptedError):
        preparation_cancelled = True

    class _Runtime:
        def prepare_model(self, _model, *, unload_others=True, should_stop=None, deadline=None):
            assert callable(should_stop)
            assert should_stop() is False
            first_cancel.set()
            assert should_stop() is False, "one cancelled waiter must not stop shared preparation"
            second_cancel.set()
            assert should_stop() is True, "preparation should stop after the final waiter cancels"
            raise _CancelledPreparation("all target waiters cancelled")

    scheduler.runtime = _Runtime()
    scheduler._perform_switch(
        "target",
        should_stop=lambda: not scheduler._has_active_preparation_waiter("target"),
    )

    assert scheduler._stats["model_switch_failures"] == 0
    assert "target" not in scheduler._model_blocked_until
    assert scheduler._active_model is None
    assert scheduler._switching is False
    assert scheduler._pending == []


def test_prepare_model_propagates_cancel_and_deadline_to_llama_cpp() -> None:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"llama_cpp": {"model_load_timeout_seconds": 5.0}}
    stop_event = threading.Event()
    received: dict[str, object] = {}
    requested_deadline = time.monotonic() + 2.0

    class _LlamaCpp:
        def ensure_model(self, model, *, timeout=None, should_stop=None, deadline=None):
            received.update({
                "model": model,
                "timeout": timeout,
                "should_stop": should_stop,
                "deadline": deadline,
            })
            return True

    runtime.llama_cpp = _LlamaCpp()

    assert runtime.prepare_model(
        "model", should_stop=stop_event.is_set, deadline=requested_deadline,
    ) == []

    assert received["model"] == "model"
    assert callable(received["should_stop"])
    assert received["deadline"] <= requested_deadline
    assert received["deadline"] > time.monotonic()


def test_mixed_provider_admission_timeout_is_marked_not_started() -> None:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {
        "llama_cpp": {"managed_with_ollama": True, "model_load_timeout_seconds": 5.0}
    }
    runtime._mixed_provider_lock = threading.Lock()

    with pytest.raises(TimeoutError) as raised:
        runtime.prepare_model(
            "model", should_stop=lambda: False, deadline=time.monotonic() - 1.0,
        )

    assert getattr(raised.value, "operation_not_started", False) is True


def test_mixed_model_preparation_starts_managed_backend_before_inventory() -> None:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {
        "ollama": {"enabled": True},
        "llama_cpp": {
            "managed_with_ollama": True,
            "managed_model_logical": "candidate",
            "model_load_timeout_seconds": 5.0,
            "fallback_to_ollama": False,
        },
    }
    runtime._mixed_provider_lock = threading.Lock()
    calls: list[str] = []
    runtime.llama_cpp = SimpleNamespace(
        _entry=lambda _model: ({"context_length": 4096}, "http://127.0.0.1:12438"),
    )
    runtime.llama_cpp_managed = SimpleNamespace(
        is_online=lambda: False,
        ensure_running=lambda **_kwargs: calls.append("ensure_running") or True,
        status=lambda: {"online": False, "mode": ""},
    )
    runtime.loaded_model_inventory = lambda **_kwargs: calls.append("inventory") or {
        "complete": False,
        "models": [],
    }

    with pytest.raises(ollama_module.ModelPreparationAdmissionRejected) as raised:
        runtime.prepare_model(
            "candidate",
            post_unload_admission=lambda: {"state": "admitted"},
        )

    assert raised.value.admission["reason"] == "mixed_inventory_incomplete"
    assert calls == ["ensure_running", "inventory"]


def test_mixed_model_preparation_fails_fast_when_managed_start_fails() -> None:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {
        "ollama": {"enabled": True},
        "llama_cpp": {
            "managed_with_ollama": True,
            "managed_model_logical": "candidate",
            "model_load_timeout_seconds": 5.0,
            "fallback_to_ollama": False,
        },
    }
    runtime._mixed_provider_lock = threading.Lock()
    calls: list[str] = []
    runtime.llama_cpp = SimpleNamespace(
        _entry=lambda _model: ({"context_length": 4096}, "http://127.0.0.1:12438"),
    )
    runtime.llama_cpp_managed = SimpleNamespace(
        is_online=lambda: False,
        ensure_running=lambda **_kwargs: calls.append("ensure_running") or False,
        status=lambda: {"online": False, "mode": "", "last_error": "managed server failed to start"},
    )
    runtime.loaded_model_inventory = lambda **_kwargs: pytest.fail("offline backend inventory must not block model preparation")

    with pytest.raises(ollama_module.ModelPreparationAdmissionRejected) as raised:
        runtime.prepare_model(
            "candidate",
            post_unload_admission=lambda: {"state": "admitted"},
        )

    assert raised.value.admission["reason"] == "mixed_managed_backend_unavailable"
    assert "managed server failed to start" in raised.value.admission["detail"]
    assert calls == ["ensure_running"]


def test_mixed_provider_admission_cancel_is_marked_not_started() -> None:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {
        "llama_cpp": {"managed_with_ollama": True, "model_load_timeout_seconds": 5.0}
    }
    runtime._mixed_provider_lock = threading.Lock()

    with pytest.raises(InterruptedError) as raised:
        runtime.prepare_model("model", should_stop=lambda: True)

    assert getattr(raised.value, "preparation_cancelled", False) is True
    assert getattr(raised.value, "operation_not_started", False) is True


def test_interruptible_json_retries_http_5xx(monkeypatch) -> None:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 2, "retry_delay_seconds": 0}}
    runtime.base_url = "http://ollama"
    runtime.timeout = 2.0
    calls: list[int] = []

    class _Response:
        status = 200

        def __init__(self, body: bytes) -> None:
            self.body = body

        def read(self, _size: int = -1) -> bytes:
            body, self.body = self.body, b""
            return body

    @contextmanager
    def open_response(request, _deadline, _should_stop, *, on_dispatch=None):
        if on_dispatch is not None:
            on_dispatch()
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            raise HTTPError(request.full_url, 503, "temporarily unavailable", {}, BytesIO(b"retry"))
        yield _Response(b'{"loaded":true}')

    monkeypatch.setattr(ollama_module, "_open_interruptible_response", open_response)
    result = runtime.request(
        "/api/ps", should_stop=lambda: False, deadline=time.monotonic() + 2.0,
    )

    assert calls == [1, 2]
    assert result["loaded"] is True
    assert result["_lah_retry_count"] == 1


def test_loaded_model_details_does_not_probe_adapter_after_cancel() -> None:
    runtime = object.__new__(OllamaRuntime)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = lambda *_args, **_kwargs: {"preempted": True, "error": "cancelled"}

    class _LlamaCpp:
        def loaded_model_details(self):
            raise AssertionError("cancelled preparation must not start an adapter probe")

    runtime.llama_cpp = _LlamaCpp()

    with pytest.raises(InterruptedError):
        runtime.loaded_model_details(should_stop=lambda: False, deadline=time.monotonic() + 2.0)


def test_loaded_model_details_passes_controls_to_adapter_fallback() -> None:
    runtime = object.__new__(OllamaRuntime)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = lambda *_args, **_kwargs: {"error": "Ollama unavailable"}
    stop = lambda: False
    deadline = time.monotonic() + 2.0
    received: dict[str, object] = {}

    class _LlamaCpp:
        def loaded_model_details(self, *, should_stop=None, deadline=None):
            received.update({"should_stop": should_stop, "deadline": deadline})
            return [{"name": "adapter-model"}]

    runtime.llama_cpp = _LlamaCpp()

    assert runtime.loaded_model_details(should_stop=stop, deadline=deadline) == [{"name": "adapter-model"}]
    assert received == {"should_stop": stop, "deadline": deadline}

@pytest.mark.parametrize("unknown", [False, True])
def test_completed_cancelled_worker_preserves_cleanup_state(unknown, monkeypatch):
    from local_ai_hub.scheduler import SchedulerCancelledError

    services = _offline_services()
    services.runtime = type("OnlineRuntime", (), {"is_online": lambda self: True})()
    done = threading.Event()
    done.set()
    worker = SimpleNamespace(
        id=19, done=done, gpu_outcome_unknown=unknown,
        result={"outcome_unknown": True} if unknown else {"operation_not_started": True},
    )

    class CancelledScheduler:
        def submit(self, *_args, **_kwargs):
            raise SchedulerCancelledError(worker, "running" if unknown else "pending")

    services.scheduler = CancelledScheduler()
    monkeypatch.setattr(services.breakers, "failure", lambda *a, **k: pytest.fail("cancellation penalized model"))
    result = services._generate("fast", "bounded request", "", 64, 0.0,
                                source="delegate:general", priority=5)
    assert result["cancelled"] is True and result["retryable"] is False
    assert bool(result.get("outcome_unknown")) is unknown
    if unknown:
        assert result["cleanup_unconfirmed"] is True and result["scheduler_job_id"] == 19
    else:
        assert result["operation_not_started"] is True

def test_scheduler_timeout_does_not_cancel_sibling_requests():
    from local_ai_hub.scheduler import SchedulerTimeoutError

    services = _offline_services()
    services.runtime = type("OnlineRuntime", (), {"is_online": lambda self: True})()
    caller_cancel = threading.Event()
    worker = SimpleNamespace(id=23, done=threading.Event())
    child_events = []

    class TimeoutScheduler:
        def submit(self, *_args, cancel_event=None, **_kwargs):
            child_events.append(cancel_event)
            raise SchedulerTimeoutError(worker, "running", 0.05)

    services.scheduler = TimeoutScheduler()
    result = services._generate("fast", "bounded request", "", 64, 0.0,
                                source="delegate:general", priority=5, cancel_event=caller_cancel)
    assert result["outcome_unknown"] is True
    assert len(child_events) == 1 and child_events[0].is_set()
    assert not caller_cancel.is_set()
