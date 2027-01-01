from contextlib import closing
import sqlite3
import threading
import time
from types import SimpleNamespace

from local_ai_hub.preprocess_controls import PreprocessControlsMixin
from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin


class Selector(PreprocessSchedulerMixin, PreprocessControlsMixin):
    def __init__(self, path):
        self.path = path
        self._db_lock = threading.RLock()
        self._step_locks_guard = threading.Lock()
        self._step_locks = {}

    def _connect(self):
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        return con

    def _project_limit(self):
        return 4

    def _rebalance_processing_slots(self):
        pass

    def _write_retry(self, fn, **kwargs):
        return fn()


def test_gpu_selection_does_not_wait_for_unrelated_cpu_phase(tmp_path):
    selector = Selector(tmp_path / "queue.sqlite")
    now = time.time()
    with closing(selector._connect()) as con, con:
        con.execute("""CREATE TABLE projects (
            root TEXT, status TEXT, phase TEXT, paused INTEGER, retry_after REAL,
            last_requested_at REAL, updated_at REAL, force_refresh INTEGER
        )""")
        con.executemany("INSERT INTO projects VALUES (?, 'queued', ?, 0, 0, 0, ?, 0)",
                        [("cpu", "inventory", now), ("gpu", "rag", now)])
    row = selector._next_gpu_project()
    assert row is not None
    assert row["root"] == "gpu"
    assert selector._next_gpu_project(rag_only=True)["root"] == "gpu"

def test_locked_roots_do_not_hide_available_candidates(tmp_path):
    selector = Selector(tmp_path / "queue.sqlite")
    selector._project_limit = lambda: 2
    now = time.time()
    with closing(selector._connect()) as con, con:
        con.execute('''CREATE TABLE projects (
            root TEXT, status TEXT, phase TEXT, paused INTEGER, retry_after REAL,
            last_requested_at REAL, updated_at REAL, force_refresh INTEGER,
            inventory_request_generation INTEGER, inventory_completed_generation INTEGER
        )''')
        con.execute("CREATE TABLE file_refs(root, needs_hash)")
        con.executemany("INSERT INTO projects VALUES (?, 'queued', ?, 0, 0, 0, ?, 0, 0, 0)",
                        [("a", "rag", now), ("b", "rag", now)])
    lock = threading.Lock()
    lock.acquire()
    selector._step_locks["a"] = lock
    try:
        # Exercise selection against the already admitted pair.
        assert selector._next_cpu_project(rebalance=False)["root"] == "b"
        assert selector._next_gpu_project()["root"] == "b"
        assert selector._next_gpu_project(rag_only=True)["root"] == "b"
        selector._project_limit = lambda: 1
        assert selector._next_gpu_project(rag_only=True) is None
    finally:
        lock.release()


def test_fourteen_cpu_projects_do_not_starve_gpu_rag_project(tmp_path):
    selector = Selector(tmp_path / "queue.sqlite")
    selector._project_limit = lambda: 4
    now = time.time()
    cpu_roots = [f"project-{index:02d}" for index in range(14)]
    gpu_root = "project-14"
    with closing(selector._connect()) as con, con:
        con.execute('''CREATE TABLE projects (
            root TEXT, status TEXT, phase TEXT, paused INTEGER, retry_after REAL,
            last_requested_at REAL, updated_at REAL, force_refresh INTEGER
        )''')
        con.executemany(
            "INSERT INTO projects VALUES (?, 'queued', ?, 0, 0, 0, ?, 0)",
            [*((root, "inventory", now) for root in cpu_roots), (gpu_root, "rag", now)],
        )

    selected = selector._next_gpu_project(rag_only=True)
    assert selected is not None
    assert selected["root"] == gpu_root


def test_gpu_worker_dispatches_rag_behind_cpu_backlog_when_generation_is_unready(
    tmp_path, monkeypatch,
):
    import local_ai_hub

    selector = Selector(tmp_path / "gpu-worker.sqlite")
    selector._project_limit = lambda: 4
    selector.cfg = {"startup_delay_seconds": 0, "poll_seconds": 0.2}
    selector._stop = threading.Event()
    selector._paused = threading.Event()
    selector._gpu_wakeup = threading.Event()
    selector._stats_lock = threading.Lock()
    selector._stats = {"yields": 0, "gpu_card_steps": 0}
    selector.background_gpu = None
    selector.rag = object()
    selector._background_work_allowed = lambda: True
    selector._is_selection_io_error = lambda _error: False
    selector._is_locked_error = lambda _error: False
    dispatched = []

    now = time.time()
    cpu_roots = [f"project-{index:02d}" for index in range(14)]
    gpu_root = "project-14"
    with closing(selector._connect()) as con, con:
        con.execute("""CREATE TABLE projects (
            root TEXT, status TEXT, phase TEXT, paused INTEGER, retry_after REAL,
            last_requested_at REAL, updated_at REAL, force_refresh INTEGER
        )""")
        con.executemany(
            "INSERT INTO projects VALUES (?, 'queued', ?, 0, 0, 0, ?, 0)",
            [*((root, "inventory", now) for root in cpu_roots), (gpu_root, "rag", now)],
        )

    def run_project_step(row):
        dispatched.append(row["root"])
        selector._stop.set()
        return False

    selector._run_project_step = run_project_step
    monkeypatch.setattr(
        local_ai_hub,
        "preprocess",
        SimpleNamespace(
            time=time,
            closing=closing,
            _RetryablePreprocessingError=type("Retryable", (Exception,), {}),
            logger=SimpleNamespace(warning=lambda *_args, **_kwargs: None),
        ),
        raising=False,
    )

    selector._gpu_loop()

    assert dispatched == [gpu_root]
