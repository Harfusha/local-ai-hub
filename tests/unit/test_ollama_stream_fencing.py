import io
import json
import threading

from local_ai_hub import ollama


def runtime():
    instance = object.__new__(ollama.OllamaRuntime)
    instance.base_url = "http://127.0.0.1:1"
    instance.config = {"server": {}, "ollama": {"enabled": True, "request_attempts": 2}}
    instance.loaded_model_inventory = lambda **_kwargs: {"complete": True, "models": []}
    return instance


def test_cancel_after_stream_dispatch_preserves_unknown_outcome(monkeypatch):
    stop = threading.Event()
    calls = []

    def open_stream(request, timeout):
        calls.append(request)
        return io.BytesIO(json.dumps({"response": "partial", "done": False}).encode() + b"\n")

    monkeypatch.setattr(ollama, "urlopen", open_stream)
    attempts = []
    result = runtime()._request_stream_impl(
        "/api/generate", {"model": "fixture"}, lambda _: stop.set(), timeout=5, should_stop=stop.is_set,
        on_request_attempt=lambda _time, success, reason: attempts.append((success, reason)),
    )
    assert result["preempted"] is True
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert len(calls) == 1
    assert attempts == [(False, "cancelled")]


def test_missing_stream_completion_keeps_backend_outcome_unknown(monkeypatch):
    calls = []

    def open_stream(request, timeout):
        calls.append(request)
        return io.BytesIO(json.dumps({"response": "partial", "done": False}).encode() + b"\n")

    monkeypatch.setattr(ollama, "urlopen", open_stream)
    result = runtime()._request_stream_impl("/api/generate", {"model": "fixture"}, None, timeout=5)
    assert result["incomplete_stream"] is True
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert len(calls) == 1


def test_stream_read_timeout_keeps_backend_outcome_unknown(monkeypatch):
    class TimeoutStream(io.BytesIO):
        def __next__(self):
            raise TimeoutError("read timed out")

    monkeypatch.setattr(ollama, "urlopen", lambda request, timeout: TimeoutStream())
    result = runtime()._request_stream_impl("/api/generate", {"model": "fixture"}, None, timeout=5)
    assert result["timed_out"] is True
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False


def test_cancelled_and_incomplete_attempts_are_unknown_not_confirmed_failures():
    from local_ai_hub.telemetry_attempts import inference_attempt_error_type, inference_attempt_status

    for reason in ("cancelled", "incomplete_stream"):
        assert inference_attempt_status(False, reason) == "unknown"
        assert inference_attempt_error_type(False, reason) == reason

def test_cancelled_stream_keeps_scheduler_capacity_fenced(monkeypatch):
    from local_ai_hub.scheduler import AffinityScheduler, Job

    stop = threading.Event()
    attempts = []
    events = []
    monkeypatch.setattr(ollama, "urlopen", lambda request, timeout: io.BytesIO(
        json.dumps({"response": "partial", "done": False}).encode() + b"\n"
    ))
    scheduler = object.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._stats = {"completed": 0, "failed": 0}
    scheduler._inflight = 1
    scheduler._inflight_jobs = {}
    scheduler._last_foreground_activity = 0
    scheduler._active_model = None
    scheduler._idle_owned_model = "fixture"
    scheduler._mark_internal_gpu_uncertain_locked = lambda: events.append("fenced")
    scheduler.release_gpu_capacity_lease = lambda *args: events.append("released") or True
    lease = {"lease_id": "lease", "owner": "job", "generation": "generation"}

    def execute():
        return runtime()._request_stream_impl(
            "/api/generate", {"model": "fixture"}, lambda _: stop.set(), timeout=5,
            should_stop=stop.is_set,
            on_request_attempt=lambda _time, success, reason: attempts.append((success, reason)),
        )

    job = Job(id=1, model="fixture", source="test", priority=1, execute=execute, gpu_capacity_lease=lease)
    scheduler._run_job(job)
    assert job.result["outcome_unknown"] is True
    assert job.gpu_capacity_lease is lease
    assert scheduler._idle_owned_model is None
    assert events == ["fenced"]
    assert attempts == [(False, "cancelled")]
