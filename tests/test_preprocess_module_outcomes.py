from threading import Condition, Lock
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import (
    ProjectPreprocessor,
    _NonRetryablePreprocessingError,
    _RetryablePreprocessingError,
)


def make_preprocessor(results):
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.cfg = {}
    prep.config = {"preprocessing": {"model": "local"}}
    prep.deterministic = None
    prep._stats_lock = Lock()
    prep._stats = {"module_generations": 0}
    prep._modules_needing_card = lambda _root, *, prefix_limit=None, needed_limit=None: [
        ("first", "r1", []), ("second", "r2", []),
    ]
    prep._derived_epistemic_class = lambda _cards: "deterministic_fact"
    prep.background_gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda *_a, **_kw: results)
    prep._generated_card_data = lambda result: dict(result["data"])
    stored = []
    prep._store_module_card = lambda _root, module, revision, data: stored.append((module, revision, data))
    return prep, stored


@pytest.mark.parametrize("flags,code", [
    ({"outcome_unknown": True}, "backend_outcome_unknown"),
    ({"output_truncated": True}, "backend_output_truncated"),
    ({"stop_reason": "length"}, "backend_output_truncated"),
    ({"success": False, "terminal": True, "retryable": False}, "backend_generation_failed"),
])
def test_module_never_publishes_incomplete_results(flags, code):
    prep, stored = make_preprocessor([
        {"success": True, "data": {"summary": "complete"}},
        {"success": True, "data": {"summary": "partial"}, **flags},
    ])
    with pytest.raises(_NonRetryablePreprocessingError) as error:
        prep._step_module({"root": "synthetic"})
    assert error.value.error_code == code
    assert [item[0] for item in stored] == ["first"]


def test_module_defers_confirmed_resource_rejection_after_preserving_completed_work():
    prep, stored = make_preprocessor([
        {"success": False, "terminal": True, "retryable": False, "operation_not_started": True,
         "last_admission_state": "rejected", "last_admission_reason": "system_memory_pressure"},
        {"success": True, "data": {"summary": "complete"}},
    ])
    with pytest.raises(_RetryablePreprocessingError) as error:
        prep._step_module({"root": "synthetic"})
    assert error.value.retry_after_seconds == 60
    assert [item[0] for item in stored] == ["second"]


def test_sequential_module_generation_stops_after_unknown_result():
    prep, stored = make_preprocessor([])
    prep.background_gpu = None
    calls = []

    def generate(_model, prompt, *_args):
        calls.append(prompt)
        return {"success": False, "outcome_unknown": True}

    prep._run_background_generate = generate
    with pytest.raises(_NonRetryablePreprocessingError) as error:
        prep._step_module({"root": "synthetic"})
    assert error.value.error_code == "backend_outcome_unknown"
    assert len(calls) == 1
    assert stored == []


@pytest.mark.parametrize("backend", ["worker", "service"])
@pytest.mark.parametrize("failure", ["exception", "missing"])
def test_background_generation_without_confirmed_result_is_not_retried(backend, failure):
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.config = {"server": {}, "preprocessing": {}}
    prep.cfg = {}
    prep._gpu_yield = lambda: False
    prep._record_model_failure_trace = lambda *_args: None

    def generate(*_args, **_kwargs):
        if failure == "exception":
            raise OSError("connection lost after dispatch")
        return None

    prep.background_gpu = (SimpleNamespace(model="local", enabled=True, ready=lambda: True, generate=generate)
                           if backend == "worker" else None)
    prep.services = SimpleNamespace(_generate=generate)
    result = prep._run_background_generate("local", "prompt", "system", {}, 20, "preprocess:module")
    assert result["outcome_unknown"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert result["error_code"] == "backend_outcome_unknown"


@pytest.mark.parametrize("kind,state,unknown", [
    ("admission", "pending", False),
    ("cancel", "pending", False),
    ("cancel", "running", True),
    ("cancel", "dispatching", True),
    ("timeout", "running", True),
])
def test_scheduler_interruption_only_retries_confirmed_unstarted_work(kind, state, unknown):
    from local_ai_hub.scheduler import SchedulerAdmissionTimeoutError, SchedulerCancelledError

    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.config = {"server": {}, "preprocessing": {}}
    prep.cfg = {}
    prep.background_gpu = None
    prep.services = SimpleNamespace()
    prep._gpu_yield = lambda: False
    prep._record_model_failure_trace = lambda *_args: None

    def submit(*_args, **_kwargs):
        if kind == "admission":
            raise SchedulerAdmissionTimeoutError("expired before enqueue")
        if kind == "cancel":
            raise SchedulerCancelledError(SimpleNamespace(id="job"), state)
        raise TimeoutError("unclassified timeout")

    prep.scheduler = SimpleNamespace(submit=submit)
    result = prep._run_background_generate("local", "prompt", "system", {}, 20, "preprocess:module")
    assert bool(result.get("outcome_unknown")) is unknown
    assert bool(result.get("operation_not_started")) is (not unknown)


def test_scheduler_expired_budget_is_confirmed_before_enqueue(monkeypatch):
    from local_ai_hub.scheduler import AffinityScheduler, SchedulerAdmissionTimeoutError
    import local_ai_hub.request_budget as request_budget

    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = Condition()
    scheduler.default_caller_wait_timeout = 30
    scheduler.max_caller_wait_timeout = 60
    monkeypatch.setattr(request_budget, "remaining_request_seconds", lambda: 0)
    with pytest.raises(SchedulerAdmissionTimeoutError):
        scheduler.submit("local", source="preprocess:module", execute=lambda: pytest.fail("must not dispatch"))
    assert scheduler._submit_admissions == 0


@pytest.mark.parametrize("terminal", [False, True])
def test_sequential_module_deferral_preserves_completed_prefix(terminal):
    prep, stored = make_preprocessor([])
    prep.background_gpu = None
    prep._modules_needing_card = lambda _root, *, prefix_limit=None, needed_limit=None: [
        ("first", "r1", []), ("second", "r2", []), ("third", "r3", []),
    ]
    calls = []

    def generate(_model, prompt, *_args):
        calls.append(prompt)
        if len(calls) == 1:
            return {"success": True, "data": {"summary": "complete"}}
        if terminal:
            raise _NonRetryablePreprocessingError("cancelled", error_code="cancelled")
        raise _RetryablePreprocessingError("busy", retry_after_seconds=30)

    prep._run_background_generate = generate
    expected = _NonRetryablePreprocessingError if terminal else _RetryablePreprocessingError
    with pytest.raises(expected):
        prep._step_module({"root": "synthetic"})
    assert len(calls) == 2
    assert [item[0] for item in stored] == ["first"]


@pytest.mark.parametrize("configured,ready,yielded", [(False, True, True), (True, False, True), (True, True, False)])
def test_preprocess_foreground_yields_unless_cpu_fallback_is_ready(configured, ready, yielded):
    from threading import Event

    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep._stop, prep._paused = Event(), Event()
    prep._background_work_allowed = lambda: True
    prep.scheduler = SimpleNamespace(foreground_busy=lambda: True)
    prep.cpu_runs_during_foreground = configured
    prep.background_gpu = SimpleNamespace(cpu_fallback_enabled=True, ready=lambda: ready)
    assert prep._gpu_yield() is yielded


@pytest.mark.parametrize("source,purpose", [
    ("preprocess:file-card", "file_card"),
    ("preprocess:draft-card", "draft_card"),
    ("preprocess:module", "module_card"),
    ("preprocess:project", "project_card"),
    ("preprocess:project_business_page", "project_business_logic"),
    ("preprocess:other", "preprocess"),
])
def test_preprocessing_service_receives_actual_stage_route(source, purpose):
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.config = {"server": {}, "preprocessing": {}}
    prep.cfg = {}
    prep.background_gpu = None
    prep._gpu_yield = lambda: False
    prep._record_model_failure_trace = lambda *_args: None
    routes = []

    def generate(*_args, **kwargs):
        routes.append(kwargs["route"])
        return {"success": True, "text": "{}"}

    prep.services = SimpleNamespace(_generate=generate)
    result = prep._run_background_generate("local", "prompt", "system", {}, 20, source)
    assert result["success"] is True
    assert routes[0]["task_kind"] == "preprocess"
    assert routes[0]["purpose"] == purpose
