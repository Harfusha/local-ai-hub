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


def test_background_memory_admission_respects_cgroup_limit(monkeypatch):
    from local_ai_hub.background_gpu import _host_memory_admission

    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
    def cgroup_path(path):
        value = str(4 * 1024**3 if path.endswith("memory.max") else 4 * 1024**3 - 100 * 1024**2)
        return SimpleNamespace(exists=lambda: True, read_text=lambda **_kwargs: value)
    monkeypatch.setattr("local_ai_hub.background_gpu.Path", cgroup_path)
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


@pytest.mark.parametrize("values", [("broken", "0"), ("0", "0"), ("max", "broken")])
def test_background_memory_admission_fails_closed_on_invalid_cgroup(monkeypatch, values):
    from local_ai_hub.background_gpu import _host_memory_admission

    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))

    def cgroup_path(path):
        value = values[0] if path.endswith("memory.max") else values[1]
        return SimpleNamespace(exists=lambda: True, read_text=lambda **_kwargs: value)

    monkeypatch.setattr("local_ai_hub.background_gpu.Path", cgroup_path)
    assert _host_memory_admission() == "system_memory_telemetry_unavailable"


def test_background_memory_admission_fails_closed_on_partial_cgroup(monkeypatch):
    from local_ai_hub.background_gpu import _host_memory_admission

    monkeypatch.setattr("local_ai_hub.hardware._memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))

    def cgroup_path(path):
        def read(**_kwargs):
            if path.endswith("memory.current"):
                raise OSError("missing counter")
            return str(4 * 1024**3)
        return SimpleNamespace(exists=lambda: True, read_text=read)

    monkeypatch.setattr("local_ai_hub.background_gpu.Path", cgroup_path)
    assert _host_memory_admission() == "system_memory_telemetry_unavailable"


def test_queued_background_inference_rechecks_host_ram(monkeypatch):
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: "system_memory_pressure")
    # No runtime or scheduler is installed: the guard must return before either is touched.
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    result = worker._generate_one_admitted({"prompt": "queued"})
    assert result["error_code"] == "system_memory_pressure"
    assert result["retryable"] is True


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
