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
