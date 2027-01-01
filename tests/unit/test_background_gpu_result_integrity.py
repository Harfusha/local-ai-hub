from concurrent.futures import ThreadPoolExecutor
from threading import RLock
from types import SimpleNamespace

import pytest

from local_ai_hub.background_gpu import IdleGPUWorker


@pytest.fixture
def worker(monkeypatch):
    from local_ai_hub import background_gpu, operational_mode

    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    monkeypatch.setattr(operational_mode, "load_operational_mode",
                        lambda _: SimpleNamespace(mode="active", degraded=False))
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.config = {"server": {"state_dir": "unused"}}
    worker._setup_lock = worker._lock = RLock()
    worker._active = 0
    worker._stats = dict(batches=0, submitted=0, completed=0, failed=0)
    worker.parallel = 3
    worker.runtime = worker.policy = worker._bg_config = None
    worker._configure_parallel_for_mode = lambda: True
    worker._acquire_session = lambda: True
    worker._foreground_requested = lambda: False
    worker._cancel_idle_release_locked = lambda: None
    worker._schedule_idle_release = lambda: None

    return worker


def test_batch_preserves_unknown_worker_results_without_exposing_exceptions(worker):
    def generate(task, **kwargs):
        if task["kind"] == "exception":
            raise RuntimeError("private prompt")
        if task["kind"] == "missing":
            return None
        return {"success": True, "text": "confirmed"}

    worker._generate_one = generate
    with ThreadPoolExecutor(max_workers=3) as executor:
        worker._executor = executor
        results = worker.generate_many([{"kind": k} for k in ("exception", "missing", "ok")])
    for result in results[:2]:
        assert result["outcome_unknown"] is True
        assert result["terminal"] is True
        assert result["retryable"] is False
        assert "private prompt" not in str(result)
    assert results[2] == {"success": True, "text": "confirmed"}
    assert worker._active == 0
    assert worker._stats["failed"] == 2
    assert worker._stats["completed"] == 1


def test_submission_failure_fences_item_and_defers_unsubmitted_work(worker):
    class InterruptedExecutor:
        def __init__(self, executor):
            self.executor = executor
            self.calls = 0

        def submit(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("private failure")
            return self.executor.submit(*args, **kwargs)

    worker._generate_one = lambda task, **kwargs: {"success": True}
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker._executor = InterruptedExecutor(executor)
        results = worker.generate_many([{}, {}, {}])
    assert results[0]["success"] is True
    assert results[1]["outcome_unknown"] is True
    assert results[1]["retryable"] is False
    assert results[2]["operation_not_started"] is True
    assert results[2]["retryable"] is True
    assert worker._stats["submitted"] == 2
    assert worker._active == 0


def test_insufficient_fixed_context_is_terminal_before_dispatch(worker, monkeypatch):
    from local_ai_hub import background_gpu

    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    worker.model = "synthetic"
    worker._bg_config = {}
    worker.policy = SimpleNamespace(
        profile=lambda *args, **kwargs: SimpleNamespace(prompt_budget_tokens=1)
    )
    result = worker._generate_one_admitted({"system": "fixed", "prompt": "request"})
    assert result["error_code"] == "context_budget_exceeded"
    assert result["operation_not_started"] is True
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_admission_hold_drains_existing_batch_and_defers_new_work(worker):
    from threading import Event
    from local_ai_hub.background_admission_hold import BackgroundAdmissionHold
    hold = worker.admission_hold = BackgroundAdmissionHold()
    started, finish = Event(), Event()
    worker.parallel = 1
    worker._generate_one = lambda task, **kwargs: (started.set(), finish.wait(3), {"success": True})[-1]
    with ThreadPoolExecutor(max_workers=1) as executor, ThreadPoolExecutor(max_workers=1) as caller:
        worker._executor = executor
        active = caller.submit(worker.generate_many, [{"kind": "existing"}, {"kind": "next"}])
        assert started.wait(2)
        token = hold.acquire(60)["hold_id"]
        assert worker._active == 1
        assert worker._generate_one_admitted({"prompt": "queued"})["error_code"] == "background_admissions_held"
        assert not active.done()
        finish.set()
        completed, deferred = active.result(timeout=3)
        assert completed["success"] is True
        assert deferred["operation_not_started"] and deferred["preempted"]
        assert worker._active == 0
        assert hold.release(token)["success"]
        assert worker.generate_many([{"kind": "after"}]) == [{"success": True}]


@pytest.mark.parametrize(("transport", "expected"), [
    ({}, "success"),
    ({"done": True}, "success"),
    ({"done": False}, "unknown"),
    ({"done": True, "terminal": False}, "unknown"),
    ({"done": True, "complete": False}, "incomplete"),
    ({"done": True, "incomplete": True}, "incomplete"),
    ({"done": True, "cancelled": True}, "incomplete"),
    ({"done": True, "timed_out": True}, "incomplete"),
    ({"done": True, "final_response_produced": False}, "incomplete"),
    ({"done": True, "final_response_status": "empty"}, "incomplete"),
    ({"done": True, "success": False}, "incomplete"),
    ({"state": "running"}, "unknown"),
    ({"waiting": True, "done": True}, "unknown"),
    ({"done": True, "done_reason": "length"}, "truncated"),
    ({"response": "", "operation_not_started": True, "request_not_sent": True,
      "retryable": True}, "deferred"),
])
def test_preprocessing_transport_completion_survives_json_projection(worker, monkeypatch, transport, expected):
    from contextlib import nullcontext
    from local_ai_hub import background_gpu, execution_admission
    from local_ai_hub.cache import _completed_cache_result
    from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin, file_card_outcome_uncertain

    calls = []

    def request(endpoint, payload, *args, **kwargs):
        calls.append(endpoint)
        return {"response": '{}', **transport}

    profile = SimpleNamespace(prompt_budget_tokens=4096, cache_scope=lambda: {})
    worker.model = "synthetic"
    worker._bg_config = {}
    worker.runtime = SimpleNamespace(request_interruptible=request)
    worker.policy = SimpleNamespace(profile=lambda *a, **k: profile,
                                    apply_payload=lambda _model, payload, **kw: (payload, profile))
    worker.supports_preprocessing_model = lambda _: True
    worker.request_timeout = 5
    monkeypatch.setattr(background_gpu, "resource_device_for_model", lambda *a: "cpu")
    monkeypatch.setattr(execution_admission, "generation_boundary", lambda *a: nullcontext())
    result = worker._generate_one_admitted({
        "prompt": "synthetic", "system": "Return JSON", "schema": {"type": "object"},
        "source": "preprocess:file-card", "max_tokens": 64,
    }, preprocessing=True)
    assert calls == ["/api/generate"]
    if expected == "success":
        assert result["success"] is True and _completed_cache_result(result)
        return

    assert result["success"] is False and not _completed_cache_result(result)
    if expected == "deferred":
        assert result["operation_not_started"] is True and result["request_not_sent"] is True
        assert PreprocessCardStoreMixin._file_card_deferral_delay(result) is not None
        return

    assert result["retryable"] is False
    assert PreprocessCardStoreMixin._file_card_deferral_delay(result) is None
    if expected == "unknown":
        assert file_card_outcome_uncertain(result)
        assert result["terminal"] is False
    else:
        assert result["terminal"] is True and not file_card_outcome_uncertain(result)
        assert result["error_code"] == ("model_output_truncated" if expected == "truncated"
                                        else "backend_output_incomplete")
