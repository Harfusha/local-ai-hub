import sqlite3
import threading
from contextlib import closing

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError


@pytest.fixture
def scheduler(tmp_path, monkeypatch):
    db = tmp_path / "projects.sqlite"
    def connect():
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        return con
    with closing(connect()) as con:
        con.execute("""CREATE TABLE projects (
            root TEXT PRIMARY KEY, status TEXT, phase TEXT, paused INTEGER DEFAULT 0,
            force_refresh INTEGER DEFAULT 0, last_requested_at REAL DEFAULT 0,
            updated_at REAL DEFAULT 0, retry_after REAL DEFAULT 0, next_check_at REAL DEFAULT 0,
            last_error TEXT, stats_json TEXT NOT NULL DEFAULT '{}', inventory_request_generation INTEGER DEFAULT 0,
            inventory_completed_generation INTEGER DEFAULT 0,
            inventory_content_recheck_generation INTEGER NOT NULL DEFAULT 0
        )""")
        con.executescript("""
            CREATE TABLE file_refs (root TEXT, size INTEGER, card_key TEXT, content_hash TEXT, needs_hash INTEGER DEFAULT 0);
            CREATE TABLE content_cards (card_key TEXT, model TEXT);
            CREATE TABLE file_card_enrichment (
                content_hash TEXT, model TEXT, pipeline_version TEXT, status TEXT,
                attempts INTEGER, retry_after REAL, lease_until REAL, updated_at REAL
            );
        """)
        con.commit()
    instance = ProjectPreprocessor.__new__(ProjectPreprocessor)
    instance._sqlite_busy_seconds = 5.0
    instance._connect = connect
    instance._db_lock = threading.RLock()
    instance._control_lock = threading.RLock()
    instance._sqlite_write_retries = 6
    instance.max_preprocessing_projects = 2
    instance._watcher_active = True
    monkeypatch.setattr("local_ai_hub.preprocess.time.time", lambda: 10000.0)
    return instance, connect


def add(connect, root, status, updated, requested, phase="files"):
    with closing(connect()) as con:
        con.execute("INSERT INTO projects(root,status,phase,updated_at,last_requested_at) VALUES(?,?,?,?,?)",
                    (root, status, phase, updated, requested))
        con.commit()


def test_recent_repository_wins_next_step(scheduler):
    instance, connect = scheduler
    add(connect, "older", "running", 9990, 9000)
    add(connect, "active", "running", 9995, 9999)
    assert instance._next_cpu_project()["root"] == "active"
    assert instance._next_gpu_project()["root"] == "active"


def test_cpu_and_gpu_selection_rebalance_at_state_priority(scheduler):
    instance, connect = scheduler
    add(connect, "active", "running", 9999, 9999)
    priorities = []

    def write_retry(operation, *, actor_priority=1, **_kwargs):
        priorities.append(actor_priority)
        with closing(connect()) as con:
            result = operation(con)
            con.commit()
            return result

    instance._write_retry = write_retry

    assert instance._next_cpu_project()["root"] == "active"
    assert instance._next_gpu_project()["root"] == "active"
    assert priorities == [0, 0]


def test_cpu_selection_survives_retryable_rebalance_failure(scheduler):
    instance, connect = scheduler
    add(connect, "active", "running", 9999, 9999)

    def saturated(*_args, **_kwargs):
        raise _RetryablePreprocessingError("preprocessing write queue is saturated", 30.0)

    instance._write_retry = saturated
    assert instance._next_cpu_project()["root"] == "active"


def test_waiting_project_outside_admitted_slots_cannot_run_on_gpu(scheduler):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    instance._file_card_enrichment_enabled = lambda: True
    add(connect, "active", "running", 9999, 9999, phase="hash")
    add(connect, "waiting", "waiting", 9998, 9000)
    assert instance._next_gpu_project() is None


def test_recently_requested_project_gets_admitted_slot(scheduler):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    add(connect, "inactive", "queued", 9499, 0)
    add(connect, "active", "waiting", 9500, 9999)

    with closing(connect()) as con:
        instance._rebalance_processing_slots(con)
        con.commit()
        states = {row[0]: row[1] for row in con.execute("SELECT root,status FROM projects")}

    assert states == {"inactive": "waiting", "active": "queued"}


def test_reactivation_preserves_stale_priority_for_admission(scheduler):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    add(connect, "stale-oldest", "queued", 9000, 9990)
    add(connect, "stale", "queued", 9200, 0)
    add(connect, "reactivated", "waiting", 9500, 0)

    def write_retry(operation, **_kwargs):
        with closing(connect()) as con:
            result = operation(con)
            con.commit()
            return result

    instance._root = lambda root: root
    instance._write_retry = write_retry
    instance._wake_all = lambda: None
    instance.status = lambda root=None: {"root": root}

    instance.resume("reactivated")

    with closing(connect()) as con:
        updated_at = con.execute(
            "SELECT updated_at FROM projects WHERE root='reactivated'"
        ).fetchone()[0]
    assert updated_at == 9500

    assert instance._next_cpu_project()["root"] == "reactivated"


def test_recent_resume_reclaims_queued_slot_ahead_of_unowned_stale_work(scheduler):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    add(connect, "stale-waiting", "waiting", 9000, 9999)
    add(connect, "reactivated", "waiting", 9999, 0)

    def write_retry(operation, **_kwargs):
        with closing(connect()) as con:
            result = operation(con)
            con.commit()
            return result

    instance._root = lambda root: root
    instance._write_retry = write_retry
    instance._wake_all = lambda: None
    instance.status = lambda root=None: {"root": root}

    instance.resume("reactivated")

    assert instance._next_cpu_project()["root"] == "reactivated"


@pytest.mark.parametrize("phase", ["serena_optional", "diagnostics", "files", "rag", "modules", "project", "hot_queries", "file_card_enrichment"])
@pytest.mark.parametrize("index_only", [False, True])
def test_cpu_loop_only_defers_aged_work_that_gpu_worker_can_select(scheduler, monkeypatch, phase, index_only):
    from types import SimpleNamespace

    instance, connect = scheduler
    instance.cfg = {"startup_delay_seconds": 0}
    instance.cpu_priority = 0
    instance._stop = threading.Event()
    instance._paused = threading.Event()
    instance._stats_lock = threading.Lock()
    instance._stats = {"loops": 0, "steps": 0}
    instance.cpu_runs_during_foreground = False
    instance._background_work_allowed = lambda: True
    instance._scheduler_background_allowed = lambda: not index_only
    instance._cpu_index_allow_foreground = lambda: True
    instance.scheduler = SimpleNamespace(acquire_background_cpu=lambda **kw: None,
                                         background_cpu_admission=lambda **kw: {"state": "accepted"})
    monkeypatch.setattr("local_ai_hub.preprocess.set_current_thread_priority", lambda _: None)
    add(connect, "aged", "queued", 9000, 8000, phase=phase)
    add(connect, "index", "queued", 9999, 9900, phase="hash")
    assert instance._next_cpu_project()["root"] == "aged"
    dispatched = []

    def step(row, **options):
        dispatched.append((row["root"], options.get("cpu_index_only", False)))
        instance._stop.set()
        return True

    instance._run_project_step = step
    instance._cpu_loop()
    if not index_only and phase in {"serena_optional", "diagnostics"}:
        assert dispatched == [("aged", False)]
    else:
        assert dispatched == [("index", True)]


def test_cpu_worker_survives_locked_queue_database(scheduler, monkeypatch):
    instance, _ = scheduler
    instance.cfg = {"startup_delay_seconds": 0, "poll_seconds": 0.2}
    instance.cpu_priority = 0
    instance._stop = threading.Event()
    instance._paused = threading.Event()
    instance._stats_lock = threading.Lock()
    instance._stats = {"loops": 0, "yields": 0}
    instance.cpu_runs_during_foreground = True
    instance._background_work_allowed = lambda: True

    class StopOnWait:
        def wait(self, _timeout):
            instance._stop.set()

        def clear(self):
            pass

    instance._cpu_wakeup = StopOnWait()

    def locked_queue(**_kwargs):
        raise sqlite3.OperationalError("database is locked")

    instance._next_cpu_project = locked_queue
    monkeypatch.setattr("local_ai_hub.preprocess.set_current_thread_priority", lambda _priority: None)

    instance._cpu_loop()

    assert instance._stats["yields"] == 1


def test_gpu_worker_survives_locked_queue_database(scheduler):
    instance, _ = scheduler
    instance.cfg = {"startup_delay_seconds": 0, "poll_seconds": 0.2}
    instance._stop = threading.Event()
    instance._paused = threading.Event()
    instance._background_work_allowed = lambda: True
    instance.background_gpu = type("ReadyGpu", (), {"ready": lambda _self: True})()

    class StopOnWait:
        def __init__(self):
            self.wait_count = 0

        def wait(self, _timeout):
            self.wait_count += 1
            instance._stop.set()

        def clear(self):
            pass

    instance._gpu_wakeup = StopOnWait()

    def locked_queue(**_kwargs):
        raise sqlite3.OperationalError("database is locked")

    instance._next_gpu_project = locked_queue

    instance._gpu_loop()

    assert instance._gpu_wakeup.wait_count == 1


def test_gpu_worker_survives_write_actor_timeout(scheduler):
    instance, _ = scheduler
    instance.cfg = {"startup_delay_seconds": 0, "poll_seconds": 0.2}
    instance._stop = threading.Event()
    instance._paused = threading.Event()
    instance._background_work_allowed = lambda: True
    instance.background_gpu = type("ReadyGpu", (), {"ready": lambda _self: True})()

    class StopAfterRetry:
        def __init__(self):
            self.wait_count = 0

        def wait(self, _timeout):
            self.wait_count += 1
            if self.wait_count == 2:
                instance._stop.set()

        def clear(self):
            pass

    instance._gpu_wakeup = StopAfterRetry()
    calls = []

    def timeout_then_empty():
        calls.append(True)
        if len(calls) == 1:
            raise TimeoutError()
        return None

    instance._next_gpu_project = timeout_then_empty
    instance._gpu_loop()

    assert len(calls) == 2


def test_stale_waiting_project_eventually_gets_slot(scheduler):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    add(connect, "active", "running", 9999, 9999)
    add(connect, "waiting", "waiting", 9600, 9000)
    assert instance._next_cpu_project()["root"] == "waiting"


def test_recent_activity_does_not_permanently_starve_another_project(scheduler, monkeypatch):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    now = [10000.0]
    monkeypatch.setattr("local_ai_hub.preprocess.time.time", lambda: now[0])
    add(connect, "active", "running", 9990, 9999)
    add(connect, "waiting", "waiting", 9990, 9000)
    assert instance._next_cpu_project()["root"] == "active"
    now[0] += 301
    with closing(connect()) as con:
        con.execute("UPDATE projects SET updated_at=?,last_requested_at=? WHERE root='active'", (now[0], now[0]))
        con.commit()
    assert instance._next_cpu_project()["root"] == "waiting"


def test_serviced_requests_release_single_slot_during_continuous_indexing(scheduler, monkeypatch):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    now = [10000.0]
    monkeypatch.setattr("local_ai_hub.preprocess.time.time", lambda: now[0])
    add(connect, "active", "queued", 9998, 9999, phase="hash")
    for phase in ("serena_optional", "diagnostics"):
        add(connect, phase, "waiting", 9990, 9000, phase=phase)

    dispatched = []
    for _ in range(16):
        root = instance._next_cpu_project()["root"]
        dispatched.append(root)
        now[0] += 30
        with closing(connect()) as con:
            con.execute("UPDATE projects SET updated_at=? WHERE root=?", (now[0], root))
            if root == "active":
                # Another request arrived while this step was in flight.
                con.execute("UPDATE projects SET last_requested_at=? WHERE root='active'", (now[0] - 1,))
            con.commit()
    assert dispatched[0] == "active"
    assert set(dispatched[10:12]) == {"serena_optional", "diagnostics"}


@pytest.mark.parametrize("slots", [1, 2])
def test_serviced_queued_root_loses_recent_request_priority_to_stale_peer(scheduler, slots):
    instance, connect = scheduler
    instance.max_preprocessing_projects = slots
    add(connect, "stale", "queued", 9000, 9000, phase="files")
    add(connect, "recently-served", "queued", 9999, 9990, phase="files")

    assert instance._next_cpu_project()["root"] == "stale"
    assert instance._next_gpu_project()["root"] == "stale"


@pytest.mark.parametrize("slots", [1, 3])
@pytest.mark.parametrize("worker", ["_next_cpu_project", "_next_gpu_project"])
def test_continuous_new_requests_cannot_starve_oldest_eligible_projects(scheduler, monkeypatch, slots, worker):
    instance, connect = scheduler
    instance.max_preprocessing_projects = slots
    now = [10000.0]
    monkeypatch.setattr("local_ai_hub.preprocess.time.time", lambda: now[0])
    add(connect, "active", "queued", 9999, 10000)
    add(connect, "oldest", "waiting", 8300, 0)
    add(connect, "second", "waiting", 8350, 0)
    add(connect, "cooldown", "waiting", 8000, 0)
    with closing(connect()) as con:
        con.execute("UPDATE projects SET retry_after=11000 WHERE root='cooldown'")
        con.commit()

    dispatched = []
    for _ in range(5):
        with closing(connect()) as con:
            con.execute("UPDATE projects SET last_requested_at=? WHERE root='active'", (now[0],))
            con.commit()
        root = getattr(instance, worker)()["root"]
        dispatched.append(root)
        with closing(connect()) as con:
            con.execute("UPDATE projects SET updated_at=? WHERE root=?", (now[0] + 1, root))
            con.commit()
        now[0] += 50
    assert dispatched == ["active", "active", "oldest", "second", "active"]


def test_gpu_does_not_select_a_project_in_retry_cooldown(scheduler):
    instance, connect = scheduler
    instance._file_card_enrichment_enabled = lambda: False
    add(connect, "cooldown", "error", 9990, 9999)
    with closing(connect()) as con:
        con.execute("UPDATE projects SET retry_after=10100 WHERE root='cooldown'")
        con.commit()
    assert instance._next_gpu_project() is None


def test_operator_admission_hold_does_not_change_paused_projects_or_exhausted_cards(scheduler, tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.background_admission_hold import BackgroundAdmissionHold
    from local_ai_hub.service_review import ServiceReviewMixin
    scheduler, _connect = scheduler
    scheduler.state_dir = tmp_path
    scheduler.background_admission_hold = BackgroundAdmissionHold()
    scheduler._wake_all = lambda: None
    service = SimpleNamespace(preprocessor=scheduler)
    with closing(scheduler._connect()) as con:
        con.executemany("INSERT INTO projects(root,status,phase,paused) VALUES(?,?,?,?)",
                        [(f"paused-{i}", "error", "cards", 1) for i in range(9)] +
                        [("running", "running", "cards", 0)])
        con.executemany("INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                        [(str(i), "local", "1", "terminal_failure", 3, 100, 0, 1) for i in range(88)])
        con.commit()
        before_projects = con.execute("SELECT * FROM projects ORDER BY root").fetchall()
        before_cards = con.execute("SELECT * FROM file_card_enrichment ORDER BY content_hash").fetchall()
        assert scheduler._background_work_allowed()
        acquired = ServiceReviewMixin.preprocess(service, {"action": "hold_admissions", "ttl_seconds": 60})
        assert acquired["success"] and not scheduler._background_work_allowed()
        assert scheduler.background_admission_hold.status()["held"]
        rejected = ServiceReviewMixin.preprocess(service, {"action": "release_admissions", "hold_id": "wrong"})
        assert rejected["status_code"] == 409 and not scheduler._background_work_allowed()
        assert ServiceReviewMixin.preprocess(service, {"action": "release_admissions", "hold_id": acquired["hold_id"]})["success"]
        assert scheduler._background_work_allowed()
        assert con.execute("SELECT * FROM projects ORDER BY root").fetchall() == before_projects
        assert con.execute("SELECT * FROM file_card_enrichment ORDER BY content_hash").fetchall() == before_cards


@pytest.mark.parametrize("force_refresh", [0, 1])
def test_pending_inventory_can_use_cpu_lane_from_rag(scheduler, force_refresh):
    instance, connect = scheduler
    add(connect, "pending", "queued", 9999, 9999, phase="rag")
    assert instance._next_cpu_project(rebalance=False, cpu_index_only=True) is None
    with closing(connect()) as con:
        con.execute("UPDATE projects SET inventory_request_generation=1 WHERE root='pending'")
        con.commit()
    row = instance._next_cpu_project(rebalance=False, cpu_index_only=True)
    assert row["root"] == "pending"
    instance._background_work_allowed = lambda: True
    instance._root = lambda root: root
    instance._invalidate_status_cache = lambda: None
    # An explicit force may arrive after selection. The inventory redirect
    # must neither invent one nor clear one from a newer request.
    with closing(connect()) as con:
        con.execute("UPDATE projects SET force_refresh=?, next_check_at=12000 WHERE root='pending'",
                    (force_refresh,))
        con.commit()
    assert instance._step(dict(row)) is True
    selected = instance._next_cpu_project(rebalance=False, cpu_index_only=True)
    assert selected["root"] == "pending"
    assert selected["phase"] == "inventory" and selected["status"] == "queued"
    assert selected["next_check_at"] == 0
    assert selected["force_refresh"] == force_refresh
    assert selected["inventory_request_generation"] == 1
    assert selected["inventory_completed_generation"] == 0
