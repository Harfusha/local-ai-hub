import threading
import pytest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.scheduler import AffinityScheduler


@pytest.fixture(autouse=True)
def clear_system_memory_sample_cache(monkeypatch):
    from local_ai_hub import hardware

    hardware._memory_bytes_for_bucket.cache_clear()
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
    monkeypatch.setattr(hardware, "_windows_memory_status", lambda: SimpleNamespace(
        ullTotalPageFile=32 * 1024**3, ullAvailPageFile=8 * 1024**3,
    ))
    yield
    hardware._memory_bytes_for_bucket.cache_clear()


def test_available_memory_sample_cache_reuses_two_second_bucket_and_refreshes(monkeypatch):
    from local_ai_hub import hardware

    clock = {"seconds": 10.0, "available": 8 * 1024**3}
    samples = []

    def sample_memory():
        samples.append(clock["seconds"])
        return 16 * 1024**3, clock["available"]

    monkeypatch.setattr(
        hardware,
        "time",
        SimpleNamespace(monotonic=lambda: clock["seconds"]),
    )
    monkeypatch.setattr(hardware, "_memory_bytes", sample_memory)

    assert hardware.available_memory_mb() == 8 * 1024
    clock["seconds"] = 11.99
    clock["available"] = 2 * 1024**3
    assert hardware.available_memory_mb() == 8 * 1024
    assert len(samples) == 1

    clock["seconds"] = 12.0
    assert hardware.available_memory_mb() == 2 * 1024
    assert len(samples) == 2


@pytest.mark.parametrize(
    ("memory", "reason"),
    [
        ((16 * 1024**3, 100 * 1024**2), "system_memory_pressure"),
        ((0, 0), "system_memory_telemetry_unavailable"),
        ((16 * 1024**3, 17 * 1024**3), "system_memory_telemetry_unavailable"),
    ],
)
def test_background_batch_defers_before_sidecar_on_host_memory_pressure(memory, reason, monkeypatch):
    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", lambda: memory)
    monkeypatch.setattr("local_ai_hub.background_gpu.Path", lambda _path: SimpleNamespace(exists=lambda: False))
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    # No setup lock, runtime, or lease is installed: attempting to start or
    # preempt anything would fail the test rather than hiding a side effect.
    results = worker.generate_many([{"prompt": "a"}, {"prompt": "b"}])
    assert len(results) == 2
    assert all(result["error_code"] == reason and result["retryable"] is True for result in results)


def test_background_windows_commit_pressure_defers_and_recovers_with_free_ram(monkeypatch):
    from local_ai_hub import hardware
    from local_ai_hub.background_gpu import _host_memory_admission

    monkeypatch.setattr("local_ai_hub.background_gpu.Path", lambda path: SimpleNamespace(exists=lambda: False))
    monkeypatch.setattr(hardware, "os", SimpleNamespace(name="nt"))
    status = SimpleNamespace(ullTotalPageFile=32 * 1024**3, ullAvailPageFile=128 * 1024**2)
    monkeypatch.setattr(hardware, "_windows_memory_status", lambda: status)
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    results = worker.generate_many([{"prompt": "one"}, {"prompt": "two"}])
    assert len(results) == 2
    assert all(r["error_code"] == "system_memory_pressure" and r["retryable"] for r in results)
    assert hardware.available_memory_mb() == 8192
    status.ullAvailPageFile = 8 * 1024**3
    assert _host_memory_admission() is None


@pytest.mark.parametrize("remaining,expected", [
    (0, "system_memory_pressure"),
    (33 * 1024**3, "system_memory_telemetry_unavailable"),
    (256 * 1024**2, None),
    (256 * 1024**2 - 1, "system_memory_pressure"),
])
def test_background_windows_commit_bounds(monkeypatch, remaining, expected):
    from local_ai_hub import hardware
    from local_ai_hub.background_gpu import _host_memory_admission

    monkeypatch.setattr(hardware, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(hardware, "_windows_memory_status", lambda: SimpleNamespace(
        ullTotalPageFile=32 * 1024**3, ullAvailPageFile=remaining,
    ))
    monkeypatch.setattr("local_ai_hub.background_gpu.Path", lambda path: SimpleNamespace(exists=lambda: False))
    assert _host_memory_admission() == expected


def test_background_memory_admission_respects_cgroup_limit(monkeypatch):
    from local_ai_hub.background_gpu import _host_memory_admission

    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
    monkeypatch.setattr("local_ai_hub.background_gpu.Path",
                        lambda _path: SimpleNamespace(exists=lambda: True))
    monkeypatch.setattr("local_ai_hub.hardware.linux_cgroup_headroom_bytes",
                        lambda: (True, 100 * 1024**2))
    assert _host_memory_admission() == "system_memory_pressure"


def test_background_memory_admission_allows_healthy_host(monkeypatch):
    from local_ai_hub.background_gpu import _host_memory_admission

    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
    monkeypatch.setattr("local_ai_hub.background_gpu.Path", lambda _path: SimpleNamespace(exists=lambda: False))
    assert _host_memory_admission() is None


def test_background_memory_admission_fails_closed_when_sensor_raises(monkeypatch):
    from local_ai_hub.background_gpu import _host_memory_admission

    def unavailable():
        raise OSError("memory telemetry unavailable")

    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", unavailable)
    assert _host_memory_admission() == "system_memory_telemetry_unavailable"


def test_background_memory_admission_fails_closed_when_cgroup_unavailable(monkeypatch):
    from local_ai_hub.background_gpu import _host_memory_admission

    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
    monkeypatch.setattr("local_ai_hub.background_gpu.Path",
                        lambda _path: SimpleNamespace(exists=lambda: True))
    monkeypatch.setattr("local_ai_hub.hardware.linux_cgroup_headroom_bytes",
                        lambda: (False, None))
    assert _host_memory_admission() == "system_memory_telemetry_unavailable"


def test_queued_background_inference_rechecks_host_ram(monkeypatch):
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: "system_memory_pressure")
    # No runtime or scheduler is installed: the guard must return before either is touched.
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    result = worker._generate_one_admitted({"prompt": "queued"})
    assert result["error_code"] == "system_memory_pressure"
    assert result["retryable"] is True


def test_background_context_budget_failure_is_actionable():
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.config = {}

    def reject_context(*args, **kwargs):
        raise ValueError("context cannot fit requested output, reserve and prompt")

    worker._generate_one_admitted = reject_context
    result = worker._generate_one({"prompt": "test"})
    assert result["error_code"] == "context_budget_exceeded"
    assert result["terminal"] is True and result["retryable"] is False

    def unexpected_error(*args, **kwargs):
        raise ValueError("unexpected failure")

    worker._generate_one_admitted = unexpected_error
    with pytest.raises(ValueError, match="unexpected failure"):
        worker._generate_one({"prompt": "test"})



@pytest.mark.parametrize("words,expected_context", [(4200, 32768), (9000, None)])
def test_owned_native_cpu_preprocessing_hint_uses_cpu_context_without_gpu_telemetry(monkeypatch, words, expected_context):
    from contextlib import nullcontext
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.inference_route import required_inference_device
    from local_ai_hub.model_policy import ModelExecutionPolicy

    model = "gemma4:e2b-it-qat-q4_0"
    cfg = {"_preprocessing_cpu": True, "llama_cpp": {"mode": "on", "models": {
        model: {"url": "http://127.0.0.1:12440", "served_model": "fixture", "context_length": 32768},
    }}, "model_execution": {"background": {"context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768, "background_context_tokens": 32768, "context_reserve_tokens": 2048,
        "max_prompt_tokens": 30720}}, "server": {"state_dir": "unused"}}
    calls = []
    def request(endpoint, payload, *args, **kwargs):
        calls.append((endpoint, payload, required_inference_device()))
        return {"done": True, "response": "{}"}
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.config = worker._bg_config = cfg
    worker.model = model
    worker.policy = ModelExecutionPolicy(cfg)
    worker.runtime = SimpleNamespace(cpu_route_device_for_model=lambda _: "none",
        managed_profile_status=lambda: {"managed": True}, request_interruptible=request)
    worker._cpu_threads = 2
    worker.supports_preprocessing_model = lambda _: True
    worker._foreground_requested = lambda: False
    worker.request_timeout = 75
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)
    monkeypatch.setattr("local_ai_hub.operational_mode.load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    monkeypatch.setattr("local_ai_hub.execution_admission.generation_boundary", lambda *a, **k: nullcontext())
    prompt = ("synthetic source " * words).strip()
    task = {"model": model, "source": "preprocess:file-card", "_compact_semantic": True,
            "prompt": prompt, "system": "Return a grounded result.", "schema": {"type": "object"}, "max_tokens": 3072}
    tokens = estimate_tokens(prompt)
    assert tokens > 11264
    result = worker._generate_one_admitted(task, preprocessing=True, preemptible=False)
    if expected_context is None:
        assert tokens > 27648
        assert result["success"] is False and result["error_code"] == "context_budget_exceeded" and not calls
    else:
        assert tokens < 27000
        assert result["success"] is True and len(calls) == 1, result
        endpoint, payload, device = calls[0]
        assert endpoint == "/api/generate" and device == "none"
        assert payload["options"]["num_ctx"] == expected_context
        assert payload["options"]["num_gpu"] == 0 and payload["prompt"] == prompt

class FakeTimer:
    instances = []

    def __init__(self, interval, callback):
        self.interval = interval
        self.callback = callback
        self.daemon = False
        self.cancelled = False
        self.instances.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


def make_worker(monkeypatch, stopped=True):
    monkeypatch.setattr(threading, "Timer", FakeTimer)
    FakeTimer.instances.clear()
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._setup_lock = threading.RLock()
    worker._lock = threading.RLock()
    worker._closed = False
    worker._lease = True
    worker._active = 0
    worker._idle_release_timer = None
    worker._idle_release_seconds = 30
    worker._stop_unconfirmed = False
    worker._last_error = None
    worker._model_details = []
    released = []
    worker.scheduler = SimpleNamespace(release_background_gpu=lambda: released.append(True))
    worker.runtime = SimpleNamespace(stop_managed_server=lambda: stopped)
    return worker, released


def test_idle_lease_releases_after_confirmed_shutdown(monkeypatch):
    worker, released = make_worker(monkeypatch)
    worker._schedule_idle_release()
    FakeTimer.instances[-1].callback()
    assert released == [True]
    assert worker._lease is False


def test_stale_timer_cannot_stop_new_work(monkeypatch):
    worker, released = make_worker(monkeypatch)
    worker._schedule_idle_release()
    old = FakeTimer.instances[-1]
    with worker._setup_lock:
        worker._cancel_idle_release_locked()
        worker._active = 1
    old.callback()
    assert old.cancelled
    assert released == []
    assert worker._lease is True


def test_idle_stop_failure_retains_fence(monkeypatch):
    worker, released = make_worker(monkeypatch, stopped=False)
    worker._schedule_idle_release()
    FakeTimer.instances[-1].callback()
    assert released == []
    assert worker._lease is True
    assert worker._stop_unconfirmed is True


def test_idle_fence_release_failure_is_reported(monkeypatch):
    worker, _ = make_worker(monkeypatch)
    worker.scheduler.release_background_gpu = lambda: False
    worker._schedule_idle_release()
    FakeTimer.instances[-1].callback()
    assert "release" in worker._last_error


def test_completed_batch_arms_idle_release(monkeypatch):
    import local_ai_hub.operational_mode as mode

    worker, released = make_worker(monkeypatch)
    worker.config = {"server": {"state_dir": "unused"}}
    worker.parallel = 1
    worker.policy = object()
    worker._bg_config = {}
    worker.cpu_runtime = object()
    worker.cpu_policy = object()
    worker._cpu_config = {}
    worker._cpu_slot = threading.Lock()
    worker._configure_parallel_for_mode = lambda: True
    worker._acquire_session = lambda: True
    worker._foreground_requested = lambda: False
    worker._generate_one = lambda *args, **kwargs: {"success": True}
    worker._stats = {"batches": 0, "submitted": 0, "completed": 0, "failed": 0}
    monkeypatch.setattr(mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker._executor = executor
        assert worker.generate_many([{"prompt": "test"}]) == [{"success": True}]
    assert worker._active == 0
    assert FakeTimer.instances[-1].interval == 30
    FakeTimer.instances[-1].callback()
    assert released == [True]


def test_background_executor_propagates_request_budget_and_deadline(monkeypatch):
    import local_ai_hub.operational_mode as mode
    from local_ai_hub.monotonic_deadline import current_deadline
    from local_ai_hub.request_budget import ExecutionBudget, current_execution_budget, execution_budget_scope
    worker, _released = make_worker(monkeypatch)
    worker.config = {"server": {"state_dir": "unused"}}
    worker.parallel = 1
    worker.policy = object()
    worker._bg_config = {}
    worker.cpu_runtime = worker.cpu_policy = object()
    worker._cpu_config = {}
    worker._cpu_slot = threading.Lock()
    worker._configure_parallel_for_mode = lambda: True
    worker._acquire_session = lambda: True
    worker._foreground_requested = lambda: False
    worker._stats = {"batches": 0, "submitted": 0, "completed": 0, "failed": 0}
    ledger = ExecutionBudget.from_request({})
    observed = []

    def generate(*args, **kwargs):
        observed.append((current_execution_budget(), current_deadline()))
        return {"success": True}

    worker._generate_one = generate
    monkeypatch.setattr(mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    with ThreadPoolExecutor(max_workers=1) as executor, execution_budget_scope(ledger):
        worker._executor = executor
        assert worker.generate_many([{"prompt": "test"}]) == [{"success": True}]
    assert observed == [(ledger, ledger.deadline)]


@pytest.mark.parametrize("allow_foreground", [False, True])
def test_cpu_background_session_yields_and_stops_on_foreground_arrival(monkeypatch, allow_foreground):
    import local_ai_hub.operational_mode as mode
    worker, _released = make_worker(monkeypatch)
    worker.config = {"server": {"state_dir": "unused"},
                     "preprocessing": {"cpu_runs_during_foreground": allow_foreground}}
    worker.parallel = 1
    worker.policy = worker.cpu_policy = worker.cpu_runtime = object()
    worker._bg_config = worker._cpu_config = {}
    worker._cpu_slot = threading.Lock()
    worker._configure_parallel_for_mode = lambda: True
    worker._acquire_session = lambda: False
    worker._acquire_cpu_session = lambda: True
    busy, stopped = [False], []
    worker._foreground_requested = lambda: busy[0]
    worker._stop_and_release_cpu = lambda: stopped.append(True) or True
    worker._stats = {"batches": 0, "submitted": 0, "completed": 0, "failed": 0}

    def generate(*args, **kwargs):
        busy[0] = True
        return {"success": False, "preempted": True}

    worker._generate_one = generate
    monkeypatch.setattr(mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker._executor = executor
        assert worker.generate_many([{"prompt": "test"}])[0]["preempted"] is True
    assert stopped == ([] if allow_foreground else [True])


@pytest.mark.parametrize("reason,retryable", [("system_memory_pressure", True), ("cpu_resource_request_invalid", False)])
def test_cpu_admission_rejection_reaches_batch_without_dispatch(monkeypatch, reason, retryable):
    import local_ai_hub.operational_mode as mode

    worker, _ = make_worker(monkeypatch)
    worker.config = {"server": {"state_dir": "unused"}}
    worker.parallel = 1
    worker.cpu_fallback_enabled = True
    worker.model = "test-model"
    worker._cpu_retry_after = 0
    worker._cpu_retry_interval = 10
    worker._cpu_slot = threading.Lock()
    worker._cpu_capacity_owner = "test-owner"
    worker._cpu_threads = 1
    worker._cpu_capacity_lease = None
    worker.cpu_runtime = SimpleNamespace(is_online=lambda: True, managed_profile_status=lambda: {"managed": True})
    worker.scheduler = SimpleNamespace(acquire_background_cpu=lambda *args, **kwargs: {
        "state": "rejected", "reason": reason, "retryable": retryable})
    worker._cpu_memory_requirement = lambda: (1024, None)
    worker._configure_parallel_for_mode = lambda: True
    worker._acquire_session = lambda: False
    worker._foreground_requested = lambda: False
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)
    monkeypatch.setattr(mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))

    results = worker.generate_many([{"prompt": "a"}, {"prompt": "b"}])
    assert len(results) == 2
    assert all(result["admission_reason"] == reason and result["retryable"] is retryable
               and result["operation_not_started"] is True for result in results)
    assert worker._cpu_slot.acquire(blocking=False)
    worker._cpu_slot.release()


def test_idle_release_clears_real_scheduler_fence(tmp_path, monkeypatch):
    worker, _ = make_worker(monkeypatch)
    scheduler = AffinityScheduler(
        SimpleNamespace(loaded_model_details=lambda: []),
        {"server": {"state_dir": str(tmp_path)}},
    )
    try:
        with scheduler._cond:
            assert scheduler._claim_internal_gpu()
            scheduler._background_gpu_lease = True
        worker.scheduler = scheduler
        worker._schedule_idle_release()
        FakeTimer.instances[-1].callback()
        status = scheduler.gpu_reservation_operation(action="status")
        assert status["state"] == "free"
        assert status["reservation_present"] is False
    finally:
        scheduler.close()


def test_real_idle_timer_releases_scheduler_fence(tmp_path, monkeypatch):
    real_timer = threading.Timer
    worker, _ = make_worker(monkeypatch)
    monkeypatch.setattr(threading, "Timer", real_timer)
    scheduler = AffinityScheduler(
        SimpleNamespace(loaded_model_details=lambda: []),
        {"server": {"state_dir": str(tmp_path)}},
    )
    released = threading.Event()
    try:
        with scheduler._cond:
            assert scheduler._claim_internal_gpu()
            scheduler._background_gpu_lease = True
        original_release = scheduler.release_background_gpu

        def signal_release():
            result = original_release()
            released.set()
            return result

        monkeypatch.setattr(scheduler, "release_background_gpu", signal_release)
        worker.scheduler = scheduler
        worker._idle_release_seconds = 0.02
        worker._schedule_idle_release()
        assert released.wait(2)
        assert scheduler.gpu_reservation_operation(action="status")["state"] == "free"
    finally:
        with worker._setup_lock:
            worker._cancel_idle_release_locked()
        scheduler.close()

def test_background_gpu_acquisition_fails_closed_when_inventory_is_unavailable(tmp_path):
    """Inventory uncertainty must clear the switching flag and release the fence."""
    import time

    scheduler = AffinityScheduler(
        SimpleNamespace(loaded_model_inventory=lambda **_kwargs: {"complete": False}),
        {"server": {"state_dir": str(tmp_path)}},
    )
    try:
        with scheduler._cond:
            scheduler._last_foreground_activity = time.monotonic() - 100
        assert scheduler.acquire_background_gpu(min_idle_seconds=0) is False
        assert scheduler._background_gpu_lease is False
        assert scheduler._switching is False
        assert scheduler._internal_gpu_digest is None
    finally:
        scheduler.close()


def test_background_gpu_acquisition_empty_verified_inventory(tmp_path):
    """Verified empty inventory may lend GPU without masking cleanup failures."""
    import time

    inventory = lambda **_kwargs: {"complete": True, "backend_available": True, "errors": {}, "models": []}
    scheduler = AffinityScheduler(
        SimpleNamespace(loaded_model_inventory=inventory),
        {"server": {"state_dir": str(tmp_path)}},
    )
    try:
        with scheduler._cond:
            scheduler._last_foreground_activity = time.monotonic() - 100
        assert scheduler.acquire_background_gpu(min_idle_seconds=0) is True
        assert scheduler._background_gpu_lease is True
        assert scheduler._switching is False
        assert scheduler.release_background_gpu() is True
    finally:
        scheduler.close()


def test_background_gpu_acquisition_allows_auto_with_no_configured_models(tmp_path):
    """Auto mode with no model map is an empty route graph, not an outage."""
    import time

    inventory = lambda **_kwargs: {
        "complete": True, "backend_available": False, "backends": {},
        "errors": {}, "models": [],
    }
    config = {
        "server": {"state_dir": str(tmp_path)},
        "ollama": {"enabled": False},
        "llama_cpp": {"mode": "auto", "models": {}},
        "basalt": {"enabled": False},
        "smart_ollama": {"enabled": False},
    }
    scheduler = AffinityScheduler(SimpleNamespace(loaded_model_inventory=inventory), config)
    try:
        with scheduler._cond:
            scheduler._last_foreground_activity = time.monotonic() - 100
        assert scheduler.acquire_background_gpu(min_idle_seconds=0) is True
        assert scheduler._background_gpu_lease is True
        assert scheduler.release_background_gpu() is True
    finally:
        scheduler.close()


def test_background_gpu_keeps_intentional_cpu_moe_offload():
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._closed = False
    worker.enabled = True
    worker.model = "moe-model"
    worker.config = {"server": {}}
    worker.idle_seconds = 0.0
    worker._startup_circuit_open = False
    worker._stop_unconfirmed = False
    worker._lock = threading.RLock()
    worker._setup_lock = threading.RLock()
    worker._lease = False
    worker._active = 0
    worker._cancel = threading.Event()
    worker._retry_after = 0.0
    worker.profile_retry_cooldown = 120.0
    worker._stats = {"sessions": 0, "profile_rejections": 0, "start_failures": 0}
    worker._first_card_session = None
    worker._last_error = None
    worker._consecutive_start_failures = 0
    worker.scheduler = SimpleNamespace(
        acquire_background_gpu=lambda *_args: True,
        release_background_gpu=lambda: pytest.fail("valid MoE placement released"),
    )
    worker._foreground_requested = lambda: False
    worker.runtime = SimpleNamespace(
        is_online=lambda: False,
        ensure_running=lambda: True,
        managed_profile_status=lambda: {"managed": True},
        prepare_model=lambda *_args, **_kwargs: [],
        loaded_model_details=lambda: [{
            "name": "moe-model", "cpu_offload_fraction": 0.42,
            "cpu_bytes": 9 * 1024**3, "vram_bytes": 12 * 1024**3,
        }],
    )
    worker._stop_and_release_gpu = lambda: pytest.fail("valid MoE placement stopped")

    assert worker._acquire_session() is True
    assert worker._lease is True
    assert worker._model_details[0]["cpu_offload_fraction"] == 0.42
    assert worker._stats["sessions"] == 1


def test_unmanaged_endpoint_backoff_clears_after_listener_disappears():
    """Retry immediately once the foreign listener is confirmed gone."""
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._closed = False
    worker.enabled = True
    worker.model = "background-model"
    worker._startup_circuit_open = False
    worker._stop_unconfirmed = False
    worker._lock = threading.RLock()
    worker._setup_lock = threading.RLock()
    worker._lease = False
    worker._cancel = threading.Event()
    worker._retry_after = 10**12
    worker._last_error = "background Ollama endpoint already in use by unmanaged process: test"
    worker._consecutive_start_failures = 1
    worker._stats = {"sessions": 0, "profile_rejections": 0, "start_failures": 1,
                     "unmanaged_endpoint_rejections": 1}
    worker.profile_retry_cooldown = 120.0
    worker._first_card_session = None
    worker.idle_seconds = 0.0
    worker.scheduler = SimpleNamespace(
        acquire_background_gpu=lambda *_args: True,
        release_background_gpu=lambda: True,
    )
    worker._foreground_requested = lambda: False
    worker.runtime = SimpleNamespace(
        is_online=lambda: False,
        ensure_running=lambda: True,
        managed_profile_status=lambda: {"managed": True},
        prepare_model=lambda *_args, **_kwargs: [],
        loaded_model_details=lambda: [{"name": "background-model"}],
    )

    assert worker._acquire_session() is True
    assert worker._lease is True
    assert worker._last_error is None
    assert worker._stats["sessions"] == 1


def test_background_transport_exception_does_not_reschedule_unknown_work(monkeypatch, tmp_path):
    from local_ai_hub.background_gpu import IdleGPUWorker
    from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope

    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)
    monkeypatch.setattr("local_ai_hub.operational_mode.load_operational_mode",
                        lambda _root: SimpleNamespace(mode="active", degraded=False))

    class Policy:
        def profile(self, *_args, **_kwargs):
            return SimpleNamespace(prompt_budget_tokens=4096)

        def apply_payload(self, _model, payload, **_kwargs):
            return payload, SimpleNamespace(prompt_budget_tokens=4096)

    class Runtime:
        def request_interruptible(self, *_args, **_kwargs):
            raise RuntimeError("unconfirmed transport failure")

    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.config = {"server": {"state_dir": str(tmp_path)}}
    worker._bg_config = worker.config
    worker.model = "synthetic-model"
    worker.runtime = Runtime()
    worker.policy = Policy()
    worker.request_timeout = 10
    worker._foreground_requested = lambda: False
    budget = ExecutionBudget.from_request(worker.config)
    with execution_budget_scope(budget):
        result = worker._generate_one_admitted({"prompt": "test", "system": "test", "max_tokens": 32})
    assert result["outcome_unknown"] and result["terminal"]
    assert result["retryable"] is False
    assert PreprocessCardStoreMixin._file_card_deferral_delay(result) is None
    assert budget.snapshot()["usage"]["physical_calls"] == 1


def test_uncertain_batch_does_not_dispatch_later_batches(monkeypatch):
    import local_ai_hub.operational_mode as mode

    worker, _released = make_worker(monkeypatch)
    worker.config = {"server": {"state_dir": "unused"}}
    worker.parallel = 1
    worker.policy = object()
    worker._bg_config = {}
    worker.cpu_runtime = object()
    worker.cpu_policy = object()
    worker._cpu_config = {}
    worker._cpu_slot = threading.Lock()
    worker._configure_parallel_for_mode = lambda: True
    worker._acquire_session = lambda: True
    worker._foreground_requested = lambda: False
    worker._stats = {"batches": 0, "submitted": 0, "completed": 0, "failed": 0}
    calls = []

    def generate(task, **_kwargs):
        calls.append(task["prompt"])
        return {"success": True, "outcome_unknown": True}

    worker._generate_one = generate
    monkeypatch.setattr(mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker._executor = executor
        results = worker.generate_many([{"prompt": "first"}, {"prompt": "second"}])
    assert calls == ["first"]
    assert results[0]["outcome_unknown"] is True
    assert results[1]["operation_not_started"] is True
    assert results[1]["preempted"] is True
    assert worker._stats["completed"] == 0
    assert worker._stats["failed"] == 1


@pytest.mark.parametrize("fallback,cpu_delayed,stop_unconfirmed,expected", [
    (True, False, False, True),
    (True, True, False, False),
    (False, False, False, False),
    (True, False, True, False),
])
def test_gpu_cooldown_does_not_block_independent_cpu_readiness(
        monkeypatch, fallback, cpu_delayed, stop_unconfirmed, expected):
    import local_ai_hub.operational_mode as mode

    worker, _released = make_worker(monkeypatch)
    worker.config = {"server": {"state_dir": "unused"}}
    worker.model = "local"
    worker.enabled = True
    worker.cpu_fallback_enabled = fallback
    worker._startup_circuit_open = False
    worker._stop_unconfirmed = stop_unconfirmed
    worker._retry_after = 20.0
    worker._cpu_retry_after = 20.0 if cpu_delayed else 0.0
    worker._lease = False
    worker.scheduler = SimpleNamespace(foreground_busy=lambda: False,
                                       status=lambda: {"gpu_admission_state": "available"})
    monkeypatch.setattr("local_ai_hub.background_gpu.time.monotonic", lambda: 10.0)
    monkeypatch.setattr(mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    monkeypatch.setattr(mode, "preprocessing_mode_ready", lambda *_: False)
    assert worker.ready() is expected


@pytest.mark.parametrize("allowed", [False, True])
def test_foreground_busy_uses_only_explicitly_enabled_cpu_fallback(monkeypatch, allowed):
    import local_ai_hub.operational_mode as mode

    worker, _released = make_worker(monkeypatch)
    worker.config = {"server": {"state_dir": "unused"},
                     "preprocessing": {"cpu_runs_during_foreground": allowed}}
    worker.cpu_fallback_enabled = True
    worker.model = "local"
    worker.enabled = True
    worker._startup_circuit_open = False
    worker._cpu_retry_after = 0
    worker.parallel = 1
    worker.policy = worker.cpu_policy = worker.cpu_runtime = object()
    worker._bg_config = worker._cpu_config = {}
    worker._cpu_slot = threading.Lock()
    worker.scheduler = SimpleNamespace(foreground_busy=lambda: True)
    worker._foreground_requested = lambda: True
    worker._configure_parallel_for_mode = lambda: True
    worker._acquire_session = lambda: pytest.fail("foreground GPU must not be acquired")
    worker._acquire_cpu_session = lambda: True
    worker._stop_and_release_cpu = lambda: True
    calls = []

    def generate(_task, **kwargs):
        calls.append(kwargs["runtime"])
        return {"success": True}

    worker._generate_one = generate
    worker._stats = {"batches": 0, "submitted": 0, "completed": 0, "failed": 0}
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)
    monkeypatch.setattr(mode, "load_operational_mode", lambda _: SimpleNamespace(mode="active", degraded=False))
    assert worker.ready() is allowed
    with ThreadPoolExecutor(max_workers=1) as executor:
        worker._executor = executor
        result = worker.generate_many([{"prompt": "test"}])[0]
    assert bool(result.get("success")) is allowed
    assert len(calls) == int(allowed)


@pytest.mark.parametrize("switch", [False, True])
@pytest.mark.parametrize("scenario", ["loaded", "igpu", "igpu_unverified", "loading", "missing", "wrong_alias", "wrong_endpoint", "wrong_backend", "ambiguous", "incomplete"])
def test_native_background_verifies_exact_opaque_residency(monkeypatch, switch, scenario):
    from copy import deepcopy
    from local_ai_hub.background_gpu import _native_preprocessing_alias
    from local_ai_hub.llama_cpp import LlamaCppRouter

    model = "qwen3.5:4b-q4_K_M"
    alias = _native_preprocessing_alias(model)
    cuda = scenario not in {"igpu", "igpu_unverified"}
    endpoint = "http://127.0.0.1:12441" if cuda else "http://127.0.0.1:12439"
    config = {
        "_preprocessing_cuda" if cuda else "_preprocessing_igpu": {"name": "fixture"},
        "llama_cpp": {"mode": "on", "models": {
            model: {"url": endpoint, "served_model": alias},
        }},
    }
    adapter_config = deepcopy(config)
    if scenario == "wrong_endpoint":
        adapter_config["llama_cpp"]["models"][model]["url"] = "http://127.0.0.1:12442"
    device = "CUDA0" if cuda else "SYCL0"
    if scenario == "wrong_backend":
        device = "none"
    # The current exclusive managed inventory requires the exact owned route
    # and unchanged process birth before and after the opaque alias read.
    managed = SimpleNamespace(status=lambda: {"mode": device},
        _configured_routes=lambda: (12441 if cuda else 12439, [(alias, model)]),
        process_identity=lambda: (42, 991))
    router = LlamaCppRouter(adapter_config, managed_runtime=managed)
    model_reads = []

    def model_info(url, **kwargs):
        model_reads.append((url, kwargs.get("force_refresh"), kwargs.get("strict")))
        if scenario == "incomplete":
            raise TimeoutError("synthetic inventory failure")
        if scenario == "missing":
            return {}
        key = "other-model" if scenario == "wrong_alias" else alias
        rows = {key: {"status": {"value": "loading" if scenario == "loading" else "loaded"}}}
        if scenario == "igpu":
            rows[key]["memory"] = {
                "status": "measured",
                "effective": {
                    "n_ctx": 8192,
                    "devices": [{
                        "kind": "device", "name": "SYCL0", "total": 8 * 1024**3,
                        "free": 4 * 1024**3, "model": 3_032_091_584,
                        "context": 512 * 1024**2, "compute": 256 * 1024**2,
                    }],
                },
            }
        if scenario == "ambiguous":
            rows["other-model"] = {"status": {"value": "loaded"}}
        return rows

    monkeypatch.setattr(router, "_model_info", model_info)
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._closed = False
    worker.enabled = True
    worker.model = model
    worker.config = {"server": {}}
    worker._bg_config = config
    worker.idle_seconds = 0.0
    worker._startup_circuit_open = False
    worker._stop_unconfirmed = False
    worker._lock = threading.RLock()
    worker._setup_lock = threading.RLock()
    worker._lease = switch
    worker._resident_model = "other-model" if switch else None
    worker._active = 0
    worker._cancel = threading.Event()
    worker._retry_after = 0.0
    worker.profile_retry_cooldown = 120.0
    worker.start_failure_retry_initial = 120.0
    worker.start_failure_retry_max = 900.0
    worker.start_failure_max_attempts = 3
    worker._stats = {"sessions": 0, "profile_rejections": 0, "start_failures": 0, "failed": 0}
    worker._first_card_session = None
    worker._last_error = None
    worker._consecutive_start_failures = 0
    worker.scheduler = SimpleNamespace(acquire_background_gpu=lambda *_args: True)
    worker._foreground_requested = lambda: False
    worker._cuda_preprocessing_fit = lambda _model: True
    worker._igpu_preprocessing_fit = lambda _model, **_kwargs: True
    worker.runtime = SimpleNamespace(
        is_online=lambda: switch, ensure_running=lambda: True,
        qualified_preprocessing_device=lambda: "SYCL0",
        managed_profile_status=lambda: {"managed": True},
        prepare_model=lambda *_args, **_kwargs: [],
        loaded_model_details=router.loaded_model_details, llama_cpp=router,
    )
    stops = []
    def stop():
        stops.append(True)
        worker._lease = False
        worker._resident_model = None
        return True
    worker._stop_and_release_gpu = stop

    accepted = scenario in {"loaded", "igpu"}
    assert worker._acquire_session() is accepted
    assert worker._lease is accepted
    assert worker._resident_model == (model if accepted else None)
    assert bool(stops) is not accepted
    assert len(model_reads) == 1 and model_reads[0][1:] == (True, True)
    if accepted:
        row = worker._model_details[0]
        assert row["name"] == row["model"] == model
        assert row["served_model"] == alias
        assert row["endpoint_url"] == endpoint and row["status"] == "loaded"
        assert row["backend"] == ("llama.cpp-cuda" if cuda else "llama.cpp-sycl")


@pytest.mark.parametrize("scenario,actual_ctx,lines,expected_ctx,expected_code", [
    ("loaded", 32768, 200, 32768, None),
    ("loaded", 65536, 200, 65536, None),
    ("loaded", 8192, 200, None, "context_budget_exceeded"),
    ("loaded", 8192, 5, 8192, None),
    ("loaded4k_high_bg", 4096, 5, None, "context_budget_exceeded"),
    ("loaded8k_high_bg", 8192, 5, 8192, None),
    ("loaded8k_high_bg", 8192, 200, None, "context_budget_exceeded"),
    ("loaded", 32768, 1200, None, "context_budget_exceeded"),
    ("unknown_context", None, 200, None, "native_preprocessing_context_unavailable"),
    ("unknown_context", None, 5, 8192, None),
    ("unknown_large_default", None, 200, None, "native_preprocessing_context_unavailable"),
    ("unknown_large_default", None, 5, 8192, None),
    ("unknown_battery", None, 5, None, "native_preprocessing_context_unavailable"),
    ("changed_context", 65536, 200, None, "native_preprocessing_context_unavailable"),
    ("changed_device", 65536, 200, None, "native_preprocessing_context_unavailable"),
    ("wrong_alias", 65536, 5, None, "native_preprocessing_context_unavailable"),
    ("missing", 65536, 5, None, "native_preprocessing_context_unavailable"),
    ("ambiguous", 65536, 5, None, "native_preprocessing_context_unavailable"),
    ("wrong_endpoint", 65536, 5, None, "native_preprocessing_context_unavailable"),
    ("wrong_backend", 65536, 5, None, "native_preprocessing_context_unavailable"),
    ("changed", 65536, 200, None, "native_preprocessing_context_unavailable"),
    ("module", 65536, 5, 8192, None),
])
def test_native_file_card_context_uses_only_exact_observed_residency(monkeypatch, scenario, actual_ctx, lines, expected_ctx, expected_code):
    from contextlib import nullcontext
    from local_ai_hub.background_gpu import _native_preprocessing_alias
    from local_ai_hub.model_policy import ModelExecutionPolicy
    model = "qwen3.5:4b-q4_K_M"
    alias = _native_preprocessing_alias(model)
    endpoint = "http://127.0.0.1:12441"
    cfg = {"_preprocessing_cuda": {"name": "fixture"}, "llama_cpp": {"mode": "on", "backend": "cuda", "models": {
        model: {"url": endpoint, "served_model": alias, "context_length": 65536},
    }}, "model_execution": {"background": {"context_tokens": 65536, "large_context_tokens": 65536,
        "max_context_tokens": 65536, "background_context_tokens": 8192, "context_reserve_tokens": 2048,
        "max_prompt_tokens": 61440}}, "server": {"state_dir": "unused"}}
    calls=[]; reads=[]
    def inventory(**kwargs):
        assert kwargs["force_refresh"] is True
        reads.append(True)
        row={"name":alias,"model":alias,"served_model":alias,"endpoint_url":endpoint,"status":"loaded",
             "backend":"llama.cpp-cuda","context_length":actual_ctx,"runner_memory_effective_state":"observed",
             "runner_memory_effective":{"context_length":actual_ctx},"placement_observed":True}
        if scenario.startswith("unknown"):
            row.update(context_length=None,runner_memory_effective_state="unknown",runner_memory_effective=None,placement_observed=False)
        if scenario=="changed_context" and len(reads)>1:
            row.update(context_length=32768,runner_memory_effective={"context_length":32768})
        if scenario=="wrong_alias" or (scenario=="changed" and len(reads)>1): row["served_model"]="wrong"
        if scenario=="wrong_endpoint":row["endpoint_url"]="http://127.0.0.1:12442"
        if scenario=="wrong_backend":row["backend"]="llama.cpp-sycl"
        return {"complete":True,"models":[] if scenario=="missing" else [row,row] if scenario=="ambiguous" else [row]}
    def request(endpoint,payload,*args,**kwargs):
        calls.append(payload);return {"done":True,"response":"{}"}
    if scenario in {"unknown_large_default", "loaded4k_high_bg", "loaded8k_high_bg"}:
        cfg["model_execution"]["background"]["background_context_tokens"]=32768
    worker=IdleGPUWorker.__new__(IdleGPUWorker);worker.config=worker._bg_config=cfg;worker.model=model
    worker.policy=ModelExecutionPolicy(cfg);worker.runtime=SimpleNamespace(
        qualified_preprocessing_device=lambda:None if scenario=="changed_device" and reads else "CUDA0",
        cpu_route_device_for_model=lambda _:"CUDA0",llama_cpp=SimpleNamespace(loaded_model_inventory=inventory),request_interruptible=request)
    if scenario=="unknown_battery":worker.runtime.vram_balancer=SimpleNamespace(status=lambda:{"battery_saver":True})
    worker.supports_preprocessing_model=lambda _:True;worker._foreground_requested=lambda:False;worker.request_timeout=75
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission",lambda:None)
    monkeypatch.setattr("local_ai_hub.operational_mode.load_operational_mode",lambda _:SimpleNamespace(mode="active",degraded=False))
    monkeypatch.setattr("local_ai_hub.execution_admission.generation_boundary",lambda *a,**k:nullcontext())
    source="\n".join(f"{i}: " + "fixture source line " * 6 for i in range(lines))
    task={"model":model,"source":"preprocess:module" if scenario=="module" else "preprocess:file-card","_compact_semantic":True,
          "prompt":"FILE: fixture.py\n\nCURRENT SOURCE (authority):\n"+source,"system":"Use complete lines only.","schema":{"type":"object"},"max_tokens":3072}
    result=worker._generate_one_admitted(task,preprocessing=True)
    if expected_code:
        assert result["success"] is False and result["error_code"]==expected_code and not calls
        if expected_code=="native_preprocessing_context_unavailable":
            from local_ai_hub.preprocess import ProjectPreprocessor
            assert result["retryable"] is True and result["operation_not_started"] is True
            assert ProjectPreprocessor._file_card_deferral_delay(result)==300
        else:
            assert result["terminal"] is True and result["retryable"] is False
            assert result["operation_not_started"] is True and result["request_not_sent"] is True
    else:
        assert result["success"] is True and len(calls)==1
        assert calls[0]["options"]["num_ctx"]==expected_ctx and calls[0]["prompt"]==task["prompt"]
    if scenario=="module":assert not reads



@pytest.mark.parametrize(("spec_options", "admitted"), [
    ({}, True),
    ({"spec_type": "none"}, True),
    ({"spec_type": "none", "spec_draft_n_max": 7}, True),
    ({"spec_type": "none", "spec_draft_model_filename": None,
      "spec_draft_model_sha256": None}, True),
    ({"spec_type": "draft-dflash2", "spec_draft_model_filename": "qwen-draft.gguf",
      "spec_draft_model_sha256": "a" * 64, "spec_draft_n_max": 7}, False),
    ({"spec_type": "draft-mtp", "spec_draft_model_filename": "gemma-assistant.gguf",
      "spec_draft_model_sha256": "b" * 64, "spec_draft_n_max": 3}, False),
    ({"spec_type": "draft-mtp"}, False),
    ({"spec_type": "unknown"}, False),
    ({"spec_type": False}, False),
    ({"spec_type": None}, False),
    ({"spec_type": "none", "spec_draft_model_filename": "unexpected.gguf"}, False),
    ({"spec_draft_model_sha256": "c" * 64}, False),
])
def test_cuda_full_weight_admission_never_uses_target_only_bound_for_drafts(
    monkeypatch, spec_options, admitted,
):
    from local_ai_hub import backend_execution_identity, hardware

    target = object()
    path_calls = []
    estimate_calls = []

    class SyntheticPath:
        def __truediv__(self, filename):
            assert filename == "target.gguf"
            return self

        def resolve(self):
            return target

    def fake_path(path):
        path_calls.append(path)
        assert path == "synthetic-root"
        return SyntheticPath()

    def estimate(path, context, *, slots):
        estimate_calls.append((path, context, slots))
        return {"required_memory_bytes": 2048 * 1024**2}

    monkeypatch.setattr("local_ai_hub.background_gpu.Path", fake_path)
    monkeypatch.setattr(backend_execution_identity, "inspect_gguf_cpu_memory", estimate)
    monkeypatch.setattr(hardware, "_nvidia", lambda: [{"name": "sample", "vram_free_mb": 8192}])

    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._bg_config = {
        "_preprocessing_cuda": {"name": "sample", "model_dir": "synthetic-root"},
        "llama_cpp": {"models": {"prep": {
            "model_filename": "target.gguf", "context_length": 4096, **spec_options,
        }}},
    }
    expected = 3072 * 1024**2 if admitted else None
    assert worker._cuda_preprocessing_required_bytes("prep") == expected
    assert worker._cuda_preprocessing_fit("prep") is admitted
    assert estimate_calls == ([(target, 4096, 1)] * 2 if admitted else [])
    assert path_calls == (["synthetic-root"] * 2 if admitted else [])
    if not admitted:
        # The shared caller emits this exact denial when the cold bound is
        # unknown. Without a physical budget it must not plan a fallback.
        # No runtime is installed in this fixture.
        assert worker._plan_partial_shared_cuda("prep", {
            "state": "rejected", "reason": "model_memory_unknown",
        }) is None


def test_cuda_dflash_admission_counts_target_and_draft_at_named_context(monkeypatch, tmp_path):
    from local_ai_hub import backend_execution_identity, hardware
    from local_ai_hub.preprocessing_speculative_presets import short_speculation_parameters

    params = short_speculation_parameters("qwen3.5:4b-q4_K_M", profile="long-q4")
    entry = {
        **params,
        "model_filename": "Qwen3.5-4B-Q4_K_M.gguf",
        "model_sha256": "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
        "spec_draft_model_filename": "qwen3.5-4b-dflash2-Q4_K_M.gguf",
        "spec_draft_model_sha256": "1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636",
    }
    estimates = []

    def estimate(path, context, *, slots):
        estimates.append((path.name, context, slots))
        return {"required_memory_bytes": 2 * 1024**3 if path.name.startswith("Qwen") else 512 * 1024**2}

    monkeypatch.setattr(backend_execution_identity, "inspect_gguf_cpu_memory", estimate)
    monkeypatch.setattr(hardware, "_nvidia", lambda: [{"name": "sample", "vram_free_mb": 8192}])
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._bg_config = {
        "_preprocessing_cuda": {"name": "sample", "model_dir": str(tmp_path)},
        "llama_cpp": {"models": {"qwen3.5:4b-q4_K_M": entry}},
    }

    assert worker._cuda_preprocessing_required_bytes("qwen3.5:4b-q4_K_M") == 3584 * 1024**2
    assert worker._cuda_preprocessing_fit("qwen3.5:4b-q4_K_M") is True
    assert estimates == [
        ("Qwen3.5-4B-Q4_K_M.gguf", 65536, 1),
        ("qwen3.5-4b-dflash2-Q4_K_M.gguf", 65536, 1),
        ("Qwen3.5-4B-Q4_K_M.gguf", 65536, 1),
        ("qwen3.5-4b-dflash2-Q4_K_M.gguf", 65536, 1),
    ]

    monkeypatch.setattr(hardware, "_nvidia", lambda: [{"name": "sample", "vram_free_mb": 3500}])
    assert worker._cuda_preprocessing_fit("qwen3.5:4b-q4_K_M") is False
