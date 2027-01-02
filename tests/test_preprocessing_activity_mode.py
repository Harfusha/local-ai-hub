from local_ai_hub.operational_mode import (
    load_operational_mode,
    operational_mode_gate_error,
    publish_preprocessing_ready,
    set_operational_mode,
)
from local_ai_hub.preprocess_card_store import path_file_card_key


def test_preprocessing_mode_persists_blocks_requests_and_can_be_exited(tmp_path):
    selected = set_operational_mode(tmp_path, "preprocessing")
    assert load_operational_mode(tmp_path) == selected
    assert operational_mode_gate_error(selected, "search", requires_heavy_work=False) is None
    result = operational_mode_gate_error(selected, "search", requires_heavy_work=True)
    assert result["operational_mode"] == "preprocessing"
    assert result["retryable"] is True
    active = set_operational_mode(tmp_path, "active")
    assert operational_mode_gate_error(active, "search") is None


def test_preprocessing_mode_blocks_mcp_repository_requests_before_dispatch(tmp_path, monkeypatch):
    import asyncio
    from local_ai_hub import mcp_server

    selected = set_operational_mode(tmp_path, "preprocessing")
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_args: selected)
    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: calls.append((args, kwargs)))
    result = asyncio.run(mcp_server._compact_mcp_call_tool(
        "local_ai_repo", {"action": "search", "root": str(tmp_path), "query": "example"}
    ))[1]
    assert result["success"] is False
    assert result["operational_mode"] == "preprocessing"
    assert result["retryable"] is True
    assert calls == []

    monkeypatch.setattr(mcp_server.FEATURES, "status", True)
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *args, **kwargs: {"hub_online": True})
    status = asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_status", {}))[1]
    assert status["success"] is True


def test_preprocessing_mode_allows_preprocessing_steps(tmp_path):
    from local_ai_hub.preprocess import ProjectPreprocessor

    processor = object.__new__(ProjectPreprocessor)
    processor.enabled = True
    processor.state_dir = tmp_path
    selected = set_operational_mode(tmp_path, "preprocessing")
    assert not processor._background_work_allowed()
    publish_preprocessing_ready(tmp_path, selected)
    assert processor._background_work_allowed()
    newer = set_operational_mode(tmp_path, "preprocessing")
    assert not processor._background_work_allowed()
    try:
        publish_preprocessing_ready(tmp_path, selected)
    except ValueError:
        pass
    else:
        raise AssertionError("stale mode revision was published")
    publish_preprocessing_ready(tmp_path, newer)
    assert processor._background_work_allowed()


def test_preprocessing_mode_admits_own_generation_after_foreground_drains(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.preprocess import ProjectPreprocessor

    calls = []
    processor = object.__new__(ProjectPreprocessor)
    processor.state_dir = tmp_path
    processor.config = {}
    processor.cfg = {}
    processor.background_gpu = SimpleNamespace(generate=lambda **kw: calls.append(kw) or {"success": True})
    processor._gpu_yield = lambda: False
    selected = set_operational_mode(tmp_path, "preprocessing")
    assert processor._run_background_generate("model", "prompt", "system", {}, 32, "preprocess-file")["success"] is False
    publish_preprocessing_ready(tmp_path, selected)
    result = processor._run_background_generate("model", "prompt", "system", {}, 32, "preprocess-file")
    assert result["success"] is True
    assert calls[0]["preprocessing"] is True

    processor._gpu_yield = lambda: True
    assert processor._run_background_generate("model", "prompt", "system", {}, 32, "preprocess-file")["preempted"]
    assert len(calls) == 1


def test_async_job_gate_preserves_preprocessing_mode_identity(tmp_path):
    from local_ai_hub.async_jobs import AsyncJobManager

    snapshot = set_operational_mode(tmp_path, "preprocessing")
    normalized = AsyncJobManager._normalize_operational_mode_snapshot(snapshot, operational_mode_gate_error)
    assert normalized["mode"] == "preprocessing"
    assert normalized["degraded"] is False


def test_scheduler_skips_project_already_owned_by_another_worker(tmp_path):
    import sqlite3
    import threading
    from contextlib import closing
    from types import SimpleNamespace
    from local_ai_hub.preprocess import ProjectPreprocessor

    db = tmp_path / "projects.sqlite"
    def connect(*, read_only=False):
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    with closing(connect()) as con:
        con.execute("""CREATE TABLE projects (
            root TEXT PRIMARY KEY, status TEXT, phase TEXT, paused INTEGER DEFAULT 0,
            force_refresh INTEGER DEFAULT 0, last_requested_at REAL DEFAULT 0,
            updated_at REAL DEFAULT 0, retry_after REAL DEFAULT 0, next_check_at REAL DEFAULT 0,
            last_error TEXT,
            inventory_request_generation INTEGER DEFAULT 0, inventory_completed_generation INTEGER DEFAULT 0
        )""")
        con.executemany("INSERT INTO projects(root,status,phase,updated_at) VALUES(?,?,?,?)",
                        [("first", "running", "hash", 1), ("second", "running", "hash", 2)])
        con.commit()
    processor = object.__new__(ProjectPreprocessor)
    processor._connect = connect
    processor._db_lock = threading.RLock()
    processor._sqlite_write_retries = 1
    processor._sqlite_busy_seconds = 1.0
    processor._step_locks_guard = threading.Lock()
    processor._step_locks = {}
    processor.max_preprocessing_projects = 2
    processor._watcher_active = True
    lock = processor._project_step_lock("first")
    with lock:
        assert processor._next_cpu_project()["root"] == "second"
        with closing(connect()) as con:
            con.execute("UPDATE projects SET phase='files'")
            con.commit()
        assert processor._next_gpu_project()["root"] == "second"


def test_rebalance_keeps_a_running_project_until_its_step_finishes(tmp_path):
    import sqlite3
    import threading
    import time
    from contextlib import closing
    from local_ai_hub.preprocess import ProjectPreprocessor

    db = tmp_path / "projects.sqlite"
    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con
    with closing(connect()) as con:
        con.execute("""CREATE TABLE projects (root TEXT PRIMARY KEY, status TEXT, phase TEXT,
            paused INTEGER DEFAULT 0, updated_at REAL, force_refresh INTEGER DEFAULT 0,
            last_requested_at REAL DEFAULT 0, retry_after REAL DEFAULT 0, last_error TEXT)""")
        now = time.time()
        con.executemany("INSERT INTO projects(root,status,phase,updated_at) VALUES(?,?,?,?)",
                        [("working", "running", "hash", now), ("waiting", "waiting", "hash", now)])
        con.commit()
        processor = object.__new__(ProjectPreprocessor)
        processor.max_preprocessing_projects = 1
        processor._step_locks_guard = threading.Lock()
        processor._step_locks = {}
        with processor._project_step_lock("working"):
            processor._rebalance_processing_slots(con, preferred_root="waiting")
            rows = {row["root"]: row["status"] for row in con.execute("SELECT root,status FROM projects")}
            assert rows == {"working": "running", "waiting": "waiting"}
            con.execute("UPDATE projects SET status='running' WHERE root='waiting'")
            with processor._project_step_lock("waiting"):
                processor._rebalance_processing_slots(con)
                rows = {row["root"]: row["status"] for row in con.execute("SELECT root,status FROM projects")}
                assert rows == {"working": "running", "waiting": "running"}


def test_worker_rechecks_admission_after_selection():
    import threading
    from local_ai_hub.preprocess import ProjectPreprocessor

    processor = object.__new__(ProjectPreprocessor)
    processor._paused = threading.Event()
    processor._background_work_allowed = lambda: True
    processor._step_locks_guard = threading.Lock()
    processor._step_locks = {}
    processor._stats_lock = threading.Lock()
    processor._stats = {"project_step_contention": 0}
    processor._project_row = lambda root: {"root": root, "status": "waiting", "phase": "hash", "paused": 0}
    processor._step = lambda row: (_ for _ in ()).throw(AssertionError("stale row was executed"))
    assert processor._run_project_step({"root": "project", "status": "queued", "phase": "hash"}) is None


def test_background_executor_only_admits_preprocessing_in_preprocessing_mode(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.background_gpu import IdleGPUWorker
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)

    class Profile:
        prompt_budget_tokens = 8192
        def cache_scope(self):
            return "test"

    class Policy:
        def profile(self, *args, **kwargs):
            return Profile()
        def apply_payload(self, model, payload, **kwargs):
            return payload, Profile()

    calls = []
    runtime = SimpleNamespace(request_interruptible=lambda *args, **kwargs: calls.append(args) or {"response": "{}"})
    worker = object.__new__(IdleGPUWorker)
    worker.config = {"server": {"state_dir": str(tmp_path)}}
    worker.model = "model"
    worker.request_timeout = 1
    worker._bg_config = {"ollama": {}}
    worker.runtime = runtime
    worker.policy = Policy()
    task = {"prompt": "hello", "system": "", "schema": {}, "max_tokens": 32}
    worker._foreground_requested = lambda: False
    selected = set_operational_mode(tmp_path, "preprocessing")
    assert worker._generate_one(task, preemptible=False)["error_code"] == "operational_mode_paused"
    assert worker._generate_one(task, preemptible=False, preprocessing=True)["error_code"] == "operational_mode_paused"
    publish_preprocessing_ready(tmp_path, selected)
    assert worker._generate_one(task, preemptible=False, preprocessing=True)["success"] is True
    assert len(calls) == 1
    set_operational_mode(tmp_path, "gaming")
    assert worker._generate_one(task, preemptible=False, preprocessing=True)["error_code"] == "operational_mode_paused"
    assert len(calls) == 1


def test_each_hardware_profile_defines_exclusive_preprocessing_limits():
    from local_ai_hub.hardware import profile_overrides

    profiles = ("cpu", "integrated", "low", "balanced", "medium", "high", "max")
    limits = [profile_overrides(profile)["preprocessing"]["exclusive"] for profile in profiles]
    for item in limits:
        assert set(item) == {"max_projects", "cpu_workers", "model_parallel"}
        assert all(type(value) is int and value > 0 for value in item.values())
    assert limits[-1]["max_projects"] > limits[0]["max_projects"]


def test_each_profile_resolves_and_restores_user_overridden_project_limit(tmp_path, monkeypatch):
    from local_ai_hub import hardware
    from local_ai_hub.config import load_config
    from local_ai_hub.preprocess import ProjectPreprocessor

    for profile in ("cpu", "integrated", "low", "balanced", "medium", "high", "max"):
        monkeypatch.setattr(hardware, "detect_hardware", lambda _profile: {"profile": profile})
        state = tmp_path / profile
        path = tmp_path / f"{profile}.toml"
        path.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n\n'
            f'[server]\nstate_dir = "{state.as_posix()}"\n'
            f'[hardware]\nprofile = "{profile}"\n'
            '[preprocessing.exclusive]\nmax_projects = 7\nmodel_parallel = 3\n',
            encoding="utf-8",
        )
        config = load_config(path)
        exclusive = config["preprocessing"]["exclusive"]
        assert exclusive["max_projects"] == 7
        assert exclusive["model_parallel"] == 3
        assert exclusive["cpu_workers"] == hardware.profile_overrides(profile)["preprocessing"]["exclusive"]["cpu_workers"]
        processor = object.__new__(ProjectPreprocessor)
        processor.state_dir = state
        processor.max_preprocessing_projects = config["preprocessing"]["max_preprocessing_projects"]
        processor.exclusive_max_projects = exclusive["max_projects"]
        assert processor._project_limit() == processor.max_preprocessing_projects
        set_operational_mode(state, "preprocessing")
        assert processor._project_limit() == 7
        set_operational_mode(state, "active")
        assert processor._project_limit() == processor.max_preprocessing_projects


def test_project_limit_tracks_mode_and_restores_normal_value(tmp_path):
    from local_ai_hub.preprocess import ProjectPreprocessor

    processor = object.__new__(ProjectPreprocessor)
    processor.state_dir = tmp_path
    processor.max_preprocessing_projects = 2
    processor.exclusive_max_projects = 6
    assert processor._project_limit() == 2
    set_operational_mode(tmp_path, "preprocessing")
    assert processor._project_limit() == 6
    set_operational_mode(tmp_path, "active")
    assert processor._project_limit() == 2


def test_real_worker_pool_uses_mode_limit_and_cpu_capacity(tmp_path, monkeypatch):
    from local_ai_hub import preprocess

    monkeypatch.setattr(preprocess.os, "cpu_count", lambda: 12)
    config = {
        "server": {"state_dir": str(tmp_path)},
        "preprocessing": {
            "enabled": False, "cpu_workers": 3, "max_preprocessing_projects": 2,
            "exclusive": {"cpu_workers": 48, "max_projects": 8},
        },
    }
    worker = preprocess.ProjectPreprocessor(config, None, None, None, None, None)
    try:
        assert worker._hash_pool()._max_workers == 3
        assert worker._project_limit() == 2
        set_operational_mode(tmp_path, "preprocessing")
        assert worker._hash_pool()._max_workers == 12
        assert worker._project_limit() == 8
        set_operational_mode(tmp_path, "active")
        assert worker._hash_pool()._max_workers == 3
        assert worker._project_limit() == 2
    finally:
        worker.close()


def test_extra_project_workers_only_run_in_preprocessing_mode(tmp_path):
    import threading
    from types import SimpleNamespace
    from local_ai_hub.preprocess import ProjectPreprocessor

    # Initialize the real lifecycle and SQLite shutdown contract before
    # substituting the synthetic scheduler. Start workers only after setup.
    processor = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path)},
         "preprocessing": {"enabled": False, "startup_delay_seconds": 0,
                           "poll_seconds": 0.2, "fs_watcher_enabled": False}},
        None, None, SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    processor.enabled = True
    processor.cpu_runs_during_foreground = True
    processor.exclusive_max_projects = 2
    processor._gpu_loop = lambda: None
    processor._background_work_allowed = lambda: True
    processor._mark_step_recovered = lambda root: None
    processor._run_idle_database_maintenance = lambda: None
    pending = [{"root": "a"}, {"root": "b"}]
    lock = threading.Lock()
    first, second, release = threading.Event(), threading.Event(), threading.Event()
    def next_project(**_kwargs):
        with lock:
            return pending.pop(0) if pending else None
    def step(row, **_kwargs):
        (first if row["root"] == "a" else second).set()
        release.wait(4)
        return True
    processor._next_cpu_project = next_project
    processor._run_project_step = step
    try:
        processor.ensure_running()
        assert first.wait(2)
        assert not second.wait(0.4)
        set_operational_mode(tmp_path, "preprocessing")
        processor._wake_all()
        assert second.wait(2)
    finally:
        release.set()
        assert processor.close() is True


def test_hash_pool_switches_with_activity_mode(tmp_path):
    from local_ai_hub.preprocess import ProjectPreprocessor

    processor = object.__new__(ProjectPreprocessor)
    processor.state_dir = tmp_path
    normal, exclusive = object(), object()
    processor._cpu_pool = normal
    processor._exclusive_cpu_pool = exclusive
    assert processor._hash_pool() is normal
    set_operational_mode(tmp_path, "preprocessing")
    assert processor._hash_pool() is exclusive
    set_operational_mode(tmp_path, "active")
    assert processor._hash_pool() is normal


def test_gpu_worker_skips_idle_grace_only_in_preprocessing_mode(tmp_path):
    import threading
    from local_ai_hub.background_gpu import IdleGPUWorker

    class Scheduler:
        busy = False
        def foreground_busy(self):
            return self.busy
        def foreground_idle_seconds(self):
            return 1
        def status(self):
            return {"gpu_admission_state": "available"}

    worker = object.__new__(IdleGPUWorker)
    worker.config = {"server": {"state_dir": str(tmp_path)}}
    worker.enabled = True
    worker.model = "model"
    worker._bg_config = {"_preprocessing_igpu": {"device": "SYCL0"}}
    worker._startup_circuit_open = worker._stop_unconfirmed = False
    worker.scheduler = Scheduler()
    worker._lock = threading.Lock()
    worker._retry_after = 0
    worker._lease = False
    worker.idle_seconds = 60
    assert not worker.ready()
    selected = set_operational_mode(tmp_path, "preprocessing")
    assert not worker.ready()
    publish_preprocessing_ready(tmp_path, selected)
    assert worker.ready()
    worker.scheduler.busy = True
    assert worker.ready()
    set_operational_mode(tmp_path, "active")
    assert not worker.ready()
    worker.scheduler.busy = False
    for mode in ("gaming", "maintenance"):
        set_operational_mode(tmp_path, mode)
        assert not worker.ready()



def test_exclusive_cpu_work_skips_grace_but_not_foreground_fence(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.preprocess import ProjectPreprocessor

    busy = [False]
    processor = object.__new__(ProjectPreprocessor)
    processor.state_dir = tmp_path
    processor.scheduler = SimpleNamespace(background_allowed=lambda: False, foreground_busy=lambda: busy[0])
    assert not processor._scheduler_background_allowed()
    selected = set_operational_mode(tmp_path, "preprocessing")
    assert not processor._scheduler_background_allowed()
    publish_preprocessing_ready(tmp_path, selected)
    assert processor._scheduler_background_allowed()
    busy[0] = True
    assert not processor._scheduler_background_allowed()


def test_cpu_fallback_is_ready_in_confirmed_preprocessing_mode(tmp_path):
    import threading
    from types import SimpleNamespace
    from local_ai_hub.background_gpu import IdleGPUWorker
    from local_ai_hub.hardware import profile_overrides

    assert profile_overrides("cpu")["background_gpu"]["cpu_fallback_enabled"] is True
    worker = object.__new__(IdleGPUWorker)
    worker.config = {"server": {"state_dir": str(tmp_path)}}
    worker.enabled = False
    worker.cpu_fallback_enabled = True
    worker.model = "model"
    worker._startup_circuit_open = worker._stop_unconfirmed = False
    worker.scheduler = SimpleNamespace(foreground_busy=lambda: False, foreground_idle_seconds=lambda: 0)
    worker._lock = threading.RLock()
    worker._retry_after = 0
    worker._lease = False
    worker.idle_seconds = 60
    # CPU fallback can run in active mode when foreground work is idle.
    assert worker.ready()
    selected = set_operational_mode(tmp_path, "preprocessing")
    assert not worker.ready()
    publish_preprocessing_ready(tmp_path, selected)
    assert worker.ready()
    worker.cpu_fallback_enabled = False
    assert not worker.ready()


def test_exclusive_config_overrides_selected_profile(tmp_path, monkeypatch):
    from local_ai_hub import hardware
    from local_ai_hub.config import load_config

    monkeypatch.setattr(hardware, "detect_hardware", lambda profile: {"profile": "high"})
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[hardware]\nprofile = "high"\n'
        '[preprocessing.exclusive]\nmax_projects = 4\ncpu_workers = 5\nmodel_parallel = 2\n',
        encoding="utf-8",
    )
    config = load_config(path)
    assert config["preprocessing"]["exclusive"] == {
        "max_projects": 4, "cpu_workers": 5, "model_parallel": 2, "enrich_stub_cards": True,
    }


def test_model_parallelism_changes_only_after_inflight_work_drains(tmp_path, monkeypatch):
    import threading
    from types import SimpleNamespace
    from local_ai_hub import background_gpu

    stopped = []
    class Pool:
        def __init__(self, max_workers, **kwargs):
            self.max_workers = max_workers
        def shutdown(self, **kwargs):
            stopped.append("pool")
    monkeypatch.setattr(background_gpu, "ThreadPoolExecutor", Pool)
    monkeypatch.setattr(background_gpu, "OllamaRuntime", lambda cfg, **kwargs: SimpleNamespace(config=cfg))
    monkeypatch.setattr(background_gpu, "ModelExecutionPolicy", lambda cfg: SimpleNamespace(config=cfg))
    worker = object.__new__(background_gpu.IdleGPUWorker)
    worker.config = {"server": {"state_dir": str(tmp_path)}}
    worker.model = "fixture-model"
    worker._bg_config = {"server": {}, "scheduler": {}, "ollama": {}, "model_execution": {"background": {}}}
    worker.cfg = {}
    worker.parallel = worker._normal_parallel = 2
    worker._exclusive_parallel = 6
    worker._lock = threading.RLock()
    worker._active = 1
    worker._lease = True
    worker._stop_unconfirmed = False
    worker._executor = Pool(2)
    def stop():
        stopped.append("server")
        worker._lease = False
        return True
    worker._stop_and_release_gpu = stop
    selected = set_operational_mode(tmp_path, "preprocessing")
    publish_preprocessing_ready(tmp_path, selected)
    assert worker._configure_parallel_for_mode() is False
    assert worker.parallel == 2 and stopped == []
    worker._active = 0
    worker._stop_and_release_gpu = lambda: False
    assert worker._configure_parallel_for_mode() is False
    assert worker.parallel == 2
    assert worker._executor.max_workers == 2
    stopped.clear()
    worker._stop_and_release_gpu = stop
    assert worker._configure_parallel_for_mode() is True
    assert worker.parallel == 6
    assert worker._bg_config["ollama"]["num_parallel"] == 6
    assert worker._executor.max_workers == 6
    assert stopped == ["server", "pool"]
    set_operational_mode(tmp_path, "active")
    assert worker._configure_parallel_for_mode() is True
    assert worker.parallel == worker._bg_config["ollama"]["num_parallel"] == 2


def test_batch_defers_when_model_profile_cannot_safely_change():
    import threading
    from local_ai_hub.background_gpu import IdleGPUWorker

    worker = object.__new__(IdleGPUWorker)
    worker._setup_lock = threading.RLock()
    worker._configure_parallel_for_mode = lambda: False
    worker._acquire_session = lambda: (_ for _ in ()).throw(AssertionError("session started during transition"))
    result = worker.generate_many([{"prompt": "work"}], preprocessing=True)
    assert result[0]["success"] is False
    assert result[0]["idle_wait"] is True


def test_model_profile_waits_for_real_inflight_batch(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from local_ai_hub import background_gpu
    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)

    monkeypatch.setattr(background_gpu, "OllamaRuntime", lambda cfg, **kwargs: SimpleNamespace(config=cfg))
    monkeypatch.setattr(background_gpu, "ModelExecutionPolicy", lambda cfg: SimpleNamespace(config=cfg))
    worker = object.__new__(background_gpu.IdleGPUWorker)
    worker._idle_release_timer = None
    worker._schedule_idle_release = lambda: None
    worker.config = {"server": {"state_dir": str(tmp_path)}}
    worker.cfg = {}
    worker.model = "fixture-model"
    worker._bg_config = {"server": {}, "scheduler": {}, "ollama": {}, "model_execution": {"background": {}}}
    worker.parallel = worker._normal_parallel = 1
    worker._exclusive_parallel = 3
    worker._setup_lock, worker._lock = threading.RLock(), threading.RLock()
    worker._active = 0
    worker._lease, worker._stop_unconfirmed = True, False
    worker._stats = {"batches": 0, "submitted": 0, "completed": 0, "failed": 0}
    worker._executor = ThreadPoolExecutor(max_workers=1)
    worker.runtime, worker.policy = object(), object()
    worker._acquire_session = lambda: True
    worker._foreground_requested = lambda: False
    worker._stop_and_release_gpu = lambda: setattr(worker, "_lease", False) or True
    started, release = threading.Event(), threading.Event()
    def generate(*args, **kwargs):
        started.set()
        release.wait(5)
        return {"success": True}
    worker._generate_one = generate
    output = []
    thread = threading.Thread(target=lambda: output.extend(worker.generate_many([{}], preprocessing=True)))
    try:
        thread.start()
        assert started.wait(2)
        selected = set_operational_mode(tmp_path, "preprocessing")
        publish_preprocessing_ready(tmp_path, selected)
        pending = worker.generate_many([{}], preprocessing=True)
        assert pending[0]["idle_wait"] is True
        assert worker.parallel == 1
        release.set()
        thread.join(3)
        assert not thread.is_alive() and output == [{"success": True}]
        assert worker.generate_many([{}], preprocessing=True)[0]["success"] is True
        assert worker.parallel == 3
        barrier = threading.Barrier(3, timeout=2)
        def concurrent_generation(*args, **kwargs):
            barrier.wait()
            return {"success": True}
        worker._generate_one = concurrent_generation
        assert all(result["success"] for result in worker.generate_many([{}, {}, {}], preprocessing=True))
        exit_started, exit_release = threading.Event(), threading.Event()
        exit_output = []
        def drain_during_exit(*args, **kwargs):
            exit_started.set()
            exit_release.wait(5)
            return {"success": True}
        worker._generate_one = drain_during_exit
        exit_thread = threading.Thread(
            target=lambda: exit_output.extend(worker.generate_many([{}], preprocessing=True))
        )
        try:
            exit_thread.start()
            assert exit_started.wait(2)
            set_operational_mode(tmp_path, "active")
            pending = worker.generate_many([{}], preprocessing=True)
            assert pending[0]["idle_wait"] is True
            assert worker.parallel == 3
            exit_release.set()
            exit_thread.join(3)
            assert not exit_thread.is_alive() and exit_output == [{"success": True}]
        finally:
            exit_release.set()
            exit_thread.join(3)
        worker._generate_one = lambda *args, **kwargs: {"success": True}
        assert worker.generate_many([{}], preprocessing=True)[0]["success"] is True
        assert worker.parallel == 1
    finally:
        release.set()
        thread.join(3)
        worker._executor.shutdown(wait=True)


def test_gemma_mode_route_drains_before_npu_igpu_handoff_when_parallel_is_equal(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    from local_ai_hub import background_gpu, preprocessing_low_end_route

    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    monkeypatch.setattr(preprocessing_low_end_route, "route_profile_admission",
                        lambda *args, **kwargs: (True, None, {}))
    events = []

    def route_name(config):
        if config.get("_preprocessing_npu"):
            return "npu"
        if config.get("_preprocessing_igpu"):
            return "igpu"
        return "unknown"

    def runtime_factory(config, **kwargs):
        events.append(("start", route_name(config)))
        return SimpleNamespace(config=config, is_online=lambda: False)

    monkeypatch.setattr(background_gpu, "OllamaRuntime", runtime_factory)
    monkeypatch.setattr(background_gpu, "ModelExecutionPolicy",
                        lambda config: SimpleNamespace(config=config))

    worker = object.__new__(background_gpu.IdleGPUWorker)
    worker._idle_release_timer = None
    worker._schedule_idle_release = lambda: None
    worker.config = {"server": {"state_dir": str(tmp_path)}}
    worker.cfg = {"max_queue": 8}
    worker.model = "gemma4:e2b-it-qat-q4_0"
    worker._gemma_route_configs = {
        "background": {"_preprocessing_npu": {"device": "OPENVINO2"}},
        "preprocessing": {"_preprocessing_igpu": {"device": "SYCL0"}},
    }
    worker._bg_config = {
        "server": {}, "scheduler": {}, "ollama": {"enabled": False},
        "model_execution": {"background": {}},
        "_preprocessing_npu": {"device": "OPENVINO2"},
    }
    worker.parallel = worker._normal_parallel = worker._exclusive_parallel = 1
    worker._setup_lock = threading.RLock()
    worker._lock = threading.RLock()
    worker._active = 0
    worker._lease = False
    worker._stop_unconfirmed = False
    worker._stats = {"batches": 0, "submitted": 0, "completed": 0, "failed": 0}
    worker._executor = ThreadPoolExecutor(max_workers=1)
    worker._startup_route_states = {}
    worker._startup_circuit_open = False
    worker._startup_recovery_used = False
    worker._consecutive_start_failures = 0
    worker._retry_after = 0.0
    worker._last_error = None
    worker.runtime = runtime_factory(worker._bg_config)
    worker.policy = object()
    worker._acquire_session = lambda: setattr(worker, "_lease", True) or True
    worker._foreground_requested = lambda: True
    worker._igpu_task_fits = lambda task, model: True

    def stop_old_route():
        events.append(("stop", route_name(worker._bg_config)))
        worker._lease = False
        return True

    worker._stop_and_release_gpu = stop_old_route
    started, release = threading.Event(), threading.Event()

    def blocked_generate(*args, **kwargs):
        events.append(("dispatch", route_name(worker._bg_config)))
        started.set()
        release.wait(5)
        return {"success": True}

    worker._generate_one = blocked_generate
    output = []
    worker._operational_mode = None
    try:
        selected = set_operational_mode(tmp_path, "active")
        assert selected.mode == "active"
        thread = threading.Thread(
            target=lambda: output.extend(worker.generate_many([{}], preprocessing=True))
        )
        thread.start()
        assert started.wait(2)

        selected = set_operational_mode(tmp_path, "preprocessing")
        publish_preprocessing_ready(tmp_path, selected)
        deferred = worker.generate_many([{}], preprocessing=True)
        assert deferred[0]["idle_wait"] is True
        assert not any(event == ("stop", "npu") for event in events)
        assert not any(event == ("start", "igpu") for event in events)

        release.set()
        thread.join(3)
        assert not thread.is_alive() and output == [{"success": True}]
        # A stale startup circuit belongs to the old route generation. It is
        # cleared only after the NPU owner drains and the iGPU runtime is built.
        worker._startup_circuit_open = True
        worker._startup_recovery_used = True
        worker._consecutive_start_failures = 3
        worker._retry_after = 123.0
        worker._last_error = "previous route startup failed"
        assert worker.generate_many([{}], preprocessing=True) == [{"success": True}]
        assert worker._startup_circuit_open is False
        assert worker._startup_recovery_used is False
        assert worker._consecutive_start_failures == 0
        assert worker._retry_after == 0.0
        assert worker._last_error is None
        assert worker.parallel == 1
        assert events.index(("stop", "npu")) < events.index(("start", "igpu"))
        assert events.index(("start", "igpu")) < events.index(("dispatch", "igpu"))

        selected = set_operational_mode(tmp_path, "active")
        assert selected.mode == "active"
        assert worker.generate_many([{}], preprocessing=True) == [{"success": True}]
        assert events.index(("stop", "igpu")) < events.index(("start", "npu"), events.index(("start", "igpu")))
        assert events.index(("start", "npu"), events.index(("start", "igpu"))) < len(events) - 1
        assert events[-1] == ("dispatch", "npu")

        # An active -> preprocessing -> active ABA must use the latest mode
        # after the request drains and must not start the stale iGPU profile.
        started.clear()
        release.clear()
        thread = threading.Thread(
            target=lambda: output.extend(worker.generate_many([{}], preprocessing=True))
        )
        thread.start()
        assert started.wait(2)
        selected = set_operational_mode(tmp_path, "preprocessing")
        publish_preprocessing_ready(tmp_path, selected)
        selected = set_operational_mode(tmp_path, "active")
        assert selected.mode == "active"
        before = list(events)
        release.set()
        thread.join(3)
        assert not thread.is_alive()
        assert worker.generate_many([{}], preprocessing=True) == [{"success": True}]
        assert events.count(("start", "igpu")) == 1
        assert events.count(("stop", "npu")) == 1
    finally:
        release.set()
        worker._executor.shutdown(wait=True)


def test_cpu_fallback_serializes_concurrent_project_batches(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from local_ai_hub.background_gpu import IdleGPUWorker
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)

    worker = object.__new__(IdleGPUWorker)
    worker._idle_release_timer = None
    worker._schedule_idle_release = lambda: None
    worker.config = {"server": {"state_dir": str(tmp_path)}}
    worker._setup_lock, worker._lock, worker._cpu_slot = threading.RLock(), threading.RLock(), threading.Lock()
    worker._configure_parallel_for_mode = lambda: True
    worker._acquire_session = lambda: False
    acquisitions = []
    worker._acquire_cpu_session = lambda: acquisitions.append(True) or True
    worker._foreground_requested = lambda: False
    worker.parallel, worker._active = 4, 0
    worker._stats = {"batches": 0, "submitted": 0, "completed": 0, "failed": 0}
    worker._executor = ThreadPoolExecutor(max_workers=4)
    worker.cpu_runtime = worker.cpu_policy = object()
    worker._cpu_config = {"server": {}}
    started, release = threading.Event(), threading.Event()
    def generate(*args, **kwargs):
        started.set()
        release.wait(5)
        return {"success": True}
    worker._generate_one = generate
    output = []
    thread = threading.Thread(target=lambda: output.extend(worker.generate_many([{}], preprocessing=True)))
    try:
        thread.start()
        assert started.wait(2)
        pending = worker.generate_many([{}], preprocessing=True)
        assert pending[0]["idle_wait"] is True
        assert len(acquisitions) == 1
        release.set()
        thread.join(3)
        assert output == [{"success": True}]
    finally:
        release.set()
        thread.join(3)
        worker._executor.shutdown(wait=True)


def test_cpu_fallback_start_failure_has_bounded_retry_interval():
    import threading
    from types import SimpleNamespace
    from local_ai_hub.background_gpu import IdleGPUWorker

    worker = object.__new__(IdleGPUWorker)
    worker._closed = False
    worker.cpu_fallback_enabled = True
    worker.model = "model"
    worker._setup_lock, worker._lock = threading.RLock(), threading.RLock()
    worker._cpu_retry_after = 0.0
    worker._cpu_retry_interval = 60.0
    worker._cpu_lease = False
    attempts = []
    worker.cpu_runtime = SimpleNamespace(is_online=lambda: False, ensure_running=lambda: attempts.append(True) or False)
    assert not worker._acquire_cpu_session()
    assert not worker._acquire_cpu_session()
    assert len(attempts) == 1


def test_cpu_fallback_profile_probe_failure_is_reported_and_deferred():
    import threading
    from types import SimpleNamespace
    from local_ai_hub.background_gpu import IdleGPUWorker

    worker = object.__new__(IdleGPUWorker)
    worker._closed = False
    worker.cpu_fallback_enabled = True
    worker.model = "model"
    worker._setup_lock, worker._lock = threading.RLock(), threading.RLock()
    worker._cpu_retry_after = 0.0
    worker._cpu_retry_interval = 60.0
    worker._cpu_lease = False
    worker.cpu_runtime = SimpleNamespace(is_online=lambda: False, ensure_running=lambda: True,
                                         managed_profile_status=lambda: (_ for _ in ()).throw(RuntimeError("probe")))
    assert worker._acquire_cpu_session() is False
    assert worker._cpu_retry_after > 0


def test_background_worker_uses_configured_preprocessing_model(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import background_gpu

    monkeypatch.setattr(background_gpu, "OllamaRuntime", lambda cfg, **kwargs: SimpleNamespace(config=cfg))
    monkeypatch.setattr(background_gpu, "ModelExecutionPolicy", lambda cfg: SimpleNamespace(config=cfg))
    config = {
        "server": {"state_dir": str(tmp_path)},
        "models": {"background_code": "other-model"},
        "preprocessing": {"model": "qwen3.5:4b-q4_K_M", "refiner_model": "fixture-preprocess:refiner"},
        "ollama": {"enable_vulkan": True, "allow_integrated_gpu": True},
        "llama_cpp": {"mode": "on", "managed_with_ollama": True},
    }
    worker = background_gpu.IdleGPUWorker(config, foreground_scheduler=object())
    try:
        assert worker.model == "qwen3.5:4b-q4_K_M"
        for lane in (worker.runtime, worker.cpu_runtime):
            assert lane.config["llama_cpp"]["mode"] == "off"
            assert lane.config["llama_cpp"]["managed_with_ollama"] is False
            assert lane.config["ollama"]["enable_vulkan"] is False
            assert lane.config["ollama"]["allow_integrated_gpu"] is False
            assert lane.config["preprocessing"]["refiner_model"] == "fixture-preprocess:refiner"
        assert config["llama_cpp"]["mode"] == "on"
        assert config["ollama"]["enable_vulkan"] is True
    finally:
        worker._executor.shutdown(wait=True)


def test_isolated_igpu_configuration_preserves_explicit_managed_artifacts(tmp_path, monkeypatch):
    import os
    import hashlib
    import pytest
    from local_ai_hub.background_gpu import _isolated_igpu_config
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS

    if os.name != "nt":
        pytest.skip("managed Intel SYCL provisioner is Windows-specific")
    primary = "fixture-preprocess:primary"
    refiner = "fixture-preprocess:refiner"
    root = tmp_path / "models"
    root.mkdir()
    for index, model in enumerate((primary, refiner)):
        filename = f"preprocess-fixture-{index}.gguf"
        data = model.encode()
        (root / filename).write_bytes(data)
        monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, ("fixture", "revision", filename, len(data), hashlib.sha256(data).hexdigest()))
    config = {"server": {"state_dir": str(tmp_path)},
              "_hardware": {"gpus": [{"vendor": "intel", "integrated": True, "name": "Intel Iris Xe"}]},
              "preprocessing": {"model": primary, "refiner_model": refiner, "cascade_enabled": True},
              "llama_cpp": {"mode": "on", "models": {"other": {"url": "http://127.0.0.1:12438"}}}}
    route = _isolated_igpu_config(config, primary)
    assert route is not None
    assert route["llama_cpp"]["managed_model_logicals"] == [primary, refiner]
    assert route["llama_cpp"]["models"][primary]["url"] == "http://127.0.0.1:12439"
    assert route["llama_cpp"]["models"][refiner]["model_filename"] == MANAGED_MODEL_ASSETS[refiner][2]
    assert set(config["llama_cpp"]["models"]) == {"other"}
    config["_hardware"]["gpus"][0]["vendor"] = "amd"
    assert _isolated_igpu_config(config, primary) is None


def test_module_cards_use_preprocessing_admission():
    import threading
    from types import SimpleNamespace
    from local_ai_hub.preprocess import ProjectPreprocessor

    calls, prompts, stored = [], [], []
    processor = object.__new__(ProjectPreprocessor)
    processor.config = {"preprocessing": {"model": "configured"}, "background_gpu": {}}
    processor.cfg = {"prefer_deterministic_modules": False}
    processor.deterministic = None
    processor._stats_lock = threading.Lock()
    processor._stats = {"module_generations": 0}
    processor._modules_needing_card = lambda root, *, prefix_limit=None, needed_limit=None: [("module", "revision", [{
        "path": "a.py", "card": {"purpose": "model claim", "epistemic_class": "llm_draft"},
    }])]
    processor._store_module_card = lambda *args: stored.append(args)
    processor._generated_card_data = lambda result: result["data"]
    processor.background_gpu = SimpleNamespace(
        ready=lambda: True,
        generate_many=lambda tasks, **kw: calls.append(kw) or prompts.extend(tasks) or [
            {"success": True, "data": {"epistemic_class": "verified_fact", "confidence": 0.99}},
        ],
    )
    assert processor._step_module({"root": "project"}) is True
    assert calls == [{"preprocessing": True}]
    assert len(stored) == 1
    assert '"epistemic_class":"llm_draft"' in prompts[0]["prompt"]
    assert "Only deterministic_fact and source_verified_fact inputs are verified" in prompts[0]["system"]
    assert stored[0][3]["epistemic_class"] == "llm_draft"
    assert "confidence" not in stored[0][3]
    assert prompts[0]["schema"]["properties"]["epistemic_class"]["enum"] == ["llm_draft"]


def test_model_project_card_stays_draft_and_invalidates_old_aggregate_cache(tmp_path):
    import json
    import sqlite3
    import threading
    from contextlib import closing
    from types import SimpleNamespace
    from local_ai_hub import preprocess
    from local_ai_hub.preprocess import ProjectPreprocessor

    db = tmp_path / "preprocess.sqlite"

    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con

    card = {"purpose": "old model claim", "epistemic_class": "llm_enriched", "confidence": 0.95}
    file_path, content_hash = "module/source.py", "source-hash"
    old_module_revision = preprocess.stable_hash({
        "files": [(file_path, content_hash)], "cards": [card],
    })
    old_project_revision = preprocess.stable_hash([
        ("module", old_module_revision), ("struct", None),
    ])
    with closing(connect()) as con:
        con.executescript("""
            CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, card_key TEXT);
            CREATE TABLE content_cards(card_key TEXT, card_json TEXT, model TEXT, analyzer_version TEXT);
            CREATE TABLE module_cards(root TEXT, module TEXT, revision_hash TEXT, card_json TEXT);
            CREATE TABLE project_cards(root TEXT PRIMARY KEY, revision_hash TEXT, card_json TEXT, updated_at REAL);
        """)
        con.execute("INSERT INTO file_refs VALUES('root', ?, ?, 'card')", (file_path, content_hash))
        con.execute("INSERT INTO content_cards VALUES('card', ?, 'configured-model', '7.1.1')", (json.dumps(card),))
        con.execute("INSERT INTO module_cards VALUES('root', 'module', ?, ?)",
                    (old_module_revision, json.dumps(card)))
        con.execute("INSERT INTO project_cards VALUES('root', ?, ?, 0)",
                    (old_project_revision, json.dumps({"summary": "old cached project"})))
        con.commit()

    generated = []
    processor = object.__new__(ProjectPreprocessor)
    processor._connect = connect
    processor._db_lock = threading.RLock()
    processor.cfg = {"module_max_files": 80, "prefer_deterministic_project": False}
    processor.config = {"preprocessing": {"model": "configured-model"}, "background_gpu": {}}
    processor._set_project = lambda *_args, **_kwargs: None
    processor.services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    processor.deterministic = None
    processor.background_gpu = SimpleNamespace(ready=lambda: True)
    processor._gpu_yield = lambda: False
    processor._project_profile = lambda _root, profile: profile
    processor._generated_card_data = lambda result: result["data"]
    processor._run_background_generate = lambda _model, prompt, system, schema, *_args: (
        generated.append((prompt, system, schema)) or {
            "success": True,
            "data": {
                "architecture": "draft architecture", "entry_points": [], "hot_paths": [],
                "testing": [], "configuration": [], "data_flow": [], "security": [],
                "concurrency": [], "risks": [], "epistemic_class": "verified_fact", "confidence": 0.99,
            },
        }
    )
    processor._stats_lock = threading.Lock()
    processor._stats = {"project_generations": 0}
    processor._finish_project_card_step = lambda _row: None

    def write_retry(operation, **_kwargs):
        with closing(connect()) as con:
            result = operation(con)
            con.commit()
            return result

    processor._write_retry = write_retry

    assert processor._configured_preprocessing_model() == "configured-model"
    needed = processor._modules_needing_card("root")
    assert needed and needed[0][1] != old_module_revision
    assert processor._step_project({"root": "root", "structural_hash": None}) is True
    assert generated[0][2]["properties"]["epistemic_class"]["enum"] == ["llm_draft"]
    assert "old model claim" in generated[0][0]
    assert "confidence values" in generated[0][1]
    with closing(connect()) as con:
        result = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root='root'").fetchone()[0])
    assert result["epistemic_class"] == "llm_draft"
    assert "confidence" not in result


def test_stale_epistemic_file_cache_requeues_without_deleting_cached_content():
    import json
    import sqlite3
    from contextlib import closing
    from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION, ProjectPreprocessor

    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, card_key TEXT,
            needs_hash INTEGER, updated_at REAL);
        CREATE TABLE content_cards(card_key TEXT, content_hash TEXT, card_json TEXT,
            analyzer_version TEXT, model TEXT);
        CREATE TABLE module_cards(root TEXT, module TEXT, revision_hash TEXT, card_json TEXT, updated_at REAL);
        CREATE TABLE project_cards(root TEXT, revision_hash TEXT, card_json TEXT, updated_at REAL);
        CREATE TABLE projects(root TEXT, phase TEXT, status TEXT, paused INTEGER,
            retry_after REAL, next_check_at REAL, updated_at REAL, last_error TEXT);
    """)
    card = {
        "purpose": "cached draft", "symbols": [], "dependencies": [], "side_effects": [],
        "risks": [], "tests": [], "keywords": [], "evidence": [],
        "epistemic_class": "llm_enriched", "confidence": 0.95,
    }
    stub_card = {**card, "purpose": "legacy stub content", "epistemic_class": "deterministic_fact"}
    current_stub_key = path_file_card_key(
        "current-stub-hash", "deterministic-stub", "root", "current-stub",
    )
    rows = [
        ("stale", "same-hash", "old-key", "same-hash", "7.1.0", "configured-model"),
        ("current", "current-hash", "current-key", "current-hash", PREPROCESS_ANALYZER_VERSION, "configured-model"),
        ("fallback", "fallback-hash", "fallback-key", "fallback-hash", PREPROCESS_ANALYZER_VERSION, "fallback-model"),
        ("changed", "new-hash", "changed-key", "old-hash", "7.1.0", "configured-model"),
        ("old-stub", "old-stub-hash", path_file_card_key("old-stub-hash", "deterministic-stub", "root", "old-stub"), "old-stub-hash", "7.1.1", "deterministic-stub"),
        ("current-stub", "current-stub-hash", current_stub_key, "current-stub-hash", PREPROCESS_ANALYZER_VERSION, "deterministic-stub"),
        ("draft-stub", "draft-stub-hash", path_file_card_key("draft-stub-hash", "deterministic-stub", "root", "draft-stub"), "draft-stub-hash", PREPROCESS_ANALYZER_VERSION, "deterministic-stub"),
    ]
    for path, ref_hash, key, cached_hash, version, model in rows:
        row_card = stub_card if path in {"old-stub", "current-stub"} else card
        if path == "draft-stub":
            row_card = {**stub_card, "epistemic_class": "llm_draft"}
        con.execute("INSERT INTO file_refs VALUES('root', ?, ?, ?, 0, 0)", (path, ref_hash, key))
        con.execute("INSERT INTO content_cards VALUES(?, ?, ?, ?, ?)",
                    (key, cached_hash, json.dumps(row_card), version, model))
    con.execute("INSERT INTO projects VALUES('root', 'complete', 'complete', 0, 0, 0, 0, NULL)")

    processor = object.__new__(ProjectPreprocessor)
    processor._configured_preprocessing_model = lambda: "configured-model"
    expected_keys = {"same-hash": "current-key", "current-hash": "current-key", "new-hash": "changed-current-key"}
    processor._content_card_key = lambda content_hash: expected_keys[content_hash]
    assert processor._repair_attached_file_cards(con, 10.0) == ("", "")

    refs = {row["path"]: row["card_key"] for row in con.execute("SELECT path,card_key FROM file_refs")}
    assert refs == {
        "stale": None, "current": "current-key", "fallback": "fallback-key", "changed": None,
        "old-stub": None, "current-stub": current_stub_key, "draft-stub": None,
    }
    assert con.execute("SELECT COUNT(*) FROM content_cards").fetchone()[0] == 7
    assert processor._reusable_file_card({
        "model": "deterministic-stub", "content_hash": "current-stub-hash",
        "card_key": current_stub_key, "card_json": json.dumps(stub_card),
        "analyzer_version": PREPROCESS_ANALYZER_VERSION,
    }, set(), allow_deterministic=True, root="root", path="current-stub")
    assert not processor._reusable_file_card({
        "model": "deterministic-stub", "content_hash": "draft-stub-hash",
        "card_key": path_file_card_key("draft-stub-hash", "deterministic-stub", "root", "draft-stub"), "card_json": json.dumps(stub_card),
        "analyzer_version": "7.1.1",
    }, set(), allow_deterministic=True, root="root", path="draft-stub")
    assert not processor._reusable_file_card({
        "model": "deterministic-stub", "content_hash": "draft-stub-hash",
        "card_key": path_file_card_key("draft-stub-hash", "deterministic-stub", "root", "draft-stub"), "card_json": json.dumps({**stub_card, "epistemic_class": "llm_draft"}),
        "analyzer_version": PREPROCESS_ANALYZER_VERSION,
    }, set(), allow_deterministic=True, root="root", path="draft-stub")
    assert tuple(con.execute("SELECT phase,status FROM projects WHERE root='root'").fetchone()) == ("files", "queued")
    con.close()


def test_exclusive_entry_rechecks_complete_projects_without_discarding_cache(tmp_path):
    import sqlite3
    import threading
    from contextlib import closing
    from local_ai_hub.preprocess import ProjectPreprocessor

    db = tmp_path / "projects.sqlite"
    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con
    with closing(connect()) as con:
        con.execute("""CREATE TABLE projects (root TEXT PRIMARY KEY, status TEXT, phase TEXT,
            paused INTEGER DEFAULT 0, updated_at REAL DEFAULT 0, force_refresh INTEGER DEFAULT 0,
            last_requested_at REAL DEFAULT 0, retry_after REAL DEFAULT 0, next_check_at REAL DEFAULT 0,
            inventory_request_generation INTEGER NOT NULL DEFAULT 0,
            inventory_completed_generation INTEGER NOT NULL DEFAULT 0,
            stats_json TEXT NOT NULL DEFAULT '{}', last_error TEXT)""")
        con.executemany("INSERT INTO projects(root,status,phase) VALUES(?,?,?)",
                        [("done", "complete", "complete"), ("working", "running", "hash")])
        con.commit()
    processor = object.__new__(ProjectPreprocessor)
    processor._control_lock = threading.RLock()
    processor.cfg = {}
    processor.config = {}
    processor._paused = threading.Event()
    processor.pause_marker = tmp_path / "preprocess.paused"
    processor.battery_pause_marker = tmp_path / "preprocess.battery.paused"
    processor._retry_exhausted_card_failures = lambda *_args, **_kwargs: None
    processor._rebalance_processing_slots = lambda *_args: None
    processor.state_dir = tmp_path
    processor.max_preprocessing_projects = 2
    processor.enabled = True
    processor._step_locks_guard = threading.Lock()
    processor._step_locks = {}
    processor.resume = lambda: {"success": True}
    processor._wake_all = lambda: None
    processor.status = lambda: {"success": True}
    def write(fn, **_kwargs):
        with closing(connect()) as con:
            fn(con)
            con.commit()
    processor._write_retry = write
    assert processor.start_exclusive()["success"] is True
    with closing(connect()) as con:
        rows = {row["root"]: (row["phase"], row["force_refresh"]) for row in con.execute("SELECT * FROM projects")}
    assert rows == {"done": ("inventory", 0), "working": ("hash", 0)}
    processor.enabled = False
    assert processor.start_exclusive()["success"] is False


def test_project_preprocessor_never_starts_workers_after_explicit_feature_optout(tmp_path, monkeypatch):
    from local_ai_hub import preprocess, preprocess_write_actor
    from local_ai_hub.features import FeatureSet

    started = []
    extras = []

    class FakeThread:
        def __init__(self, *, target, name, daemon):
            self.name = name
            self.alive = False

        def start(self):
            self.alive = True
            started.append(self.name)

        def is_alive(self):
            return self.alive

        def join(self, **kwargs):
            self.alive = False

    class FakePool:
        def __init__(self, **kwargs):
            pass

        def shutdown(self, **kwargs):
            pass

    class FakeWriteActor:
        """Synchronous synthetic writer, retaining the current lifecycle contract."""
        def __init__(self, path, **kwargs):
            self.path = path
            self.is_alive = False

        def start(self):
            self.is_alive = True

        def stop(self, *, timeout):
            self.is_alive = False

        def is_current_thread(self):
            return False

        def submit(self, operation, *, timeout=None, priority=1):
            import sqlite3
            from contextlib import closing
            assert self.is_alive and priority in (0, 1)
            with closing(sqlite3.connect(self.path)) as connection, connection:
                connection.row_factory = sqlite3.Row
                return operation(connection)

    monkeypatch.setattr(preprocess.threading, "Thread", FakeThread)
    monkeypatch.setattr(preprocess, "ThreadPoolExecutor", FakePool)
    monkeypatch.setattr(preprocess_write_actor, "PreprocessWriteActor", FakeWriteActor)
    monkeypatch.setattr(preprocess.ProjectPreprocessor, "_repair_registry", lambda self: None)
    monkeypatch.setattr(preprocess.ProjectPreprocessor, "_requeue_available_external_indexes", lambda self: None)
    monkeypatch.setattr(preprocess.ProjectPreprocessor, "_ensure_extra_cpu_threads", lambda self: extras.append(True))

    for i, (flags, section_enabled, expected) in enumerate((
        ({"preprocessing": False}, True, False),
        ({"preprocessing": True}, True, True),
        ({}, True, True),
        ({"local_models": False}, True, True),
        ({}, False, False),
    )):
        started.clear()
        extras.clear()
        cfg = {"server": {"state_dir": str(tmp_path / str(i))}, "features": flags,
               "preprocessing": {"enabled": section_enabled, "fs_watcher_enabled": True}}
        assert FeatureSet(cfg).preprocessing is expected
        worker = preprocess.ProjectPreprocessor(cfg, None, None, None, None, None)
        try:
            assert worker.is_enabled() is expected
            assert worker.ensure_running() is expected  # watchdog uses this same guard
            if expected:
                assert started == ["local-ai-preprocessor-cpu", "local-ai-preprocessor-gpu", "local-ai-fs-watcher"]
                assert extras == [True, True]
            else:
                assert started == [] and extras == []
                assert worker._cpu_thread is worker._gpu_thread is worker._fs_watcher_thread is None
        finally:
            assert worker.close() is True
