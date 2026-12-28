import json

from local_ai_hub.benchmark import HardwareBenchmarkRunner


def test_failed_benchmark_retains_safe_scheduler_evidence(tmp_path, monkeypatch):
    history = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(history, runtime=object())
    monkeypatch.setattr(runner, "_run_attempt", lambda **kwargs: {
        "success": False,
        "error": "SchedulerTimeoutError",
        "error_code": "scheduler_caller_timeout",
        "scheduler_state": "pending",
        "wait_reason": "gpu-capacity",
        "job_id": "job_123",
        "request_not_sent": True,
        "operation_not_started": True,
        "outcome_unknown": False,
        "retryable": False,
    })
    runner.run(model="fixture-model", prompt="private prompt")
    record = json.loads(history.read_text(encoding="utf-8"))[-1]
    assert record["error_code"] == "scheduler_caller_timeout"
    assert record["scheduler_state"] == "pending"
    assert record["wait_reason"] == "gpu-capacity"
    assert record["job_id"] == "job_123"
    assert "private prompt" not in json.dumps(record)


def test_failed_benchmark_does_not_persist_freeform_scheduler_text(tmp_path, monkeypatch):
    history = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(history, runtime=object())
    monkeypatch.setattr(runner, "_run_attempt", lambda **kwargs: {
        "success": False,
        "scheduler_state": "pending",
        "wait_reason": "private text from a provider",
        "job_id": "private path: C:/secret",
    })
    runner.run(model="fixture-model")
    record = json.loads(history.read_text(encoding="utf-8"))[-1]
    assert record["scheduler_state"] == "pending"
    assert "wait_reason" not in record
    assert "job_id" not in record
