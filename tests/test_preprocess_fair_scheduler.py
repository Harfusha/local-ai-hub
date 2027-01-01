import concurrent.futures
import sqlite3
import threading
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import (
    ProjectPreprocessor, _NonRetryablePreprocessingError, _RetryablePreprocessingError,
)
from local_ai_hub.preprocess_write_actor import PreprocessWriteActor
from local_ai_hub.sqlite_support import initialize_wal


@pytest.mark.parametrize("batched", [True, False])
@pytest.mark.parametrize("deferred", [True, False])
@pytest.mark.parametrize("code", [sqlite3.SQLITE_FULL, sqlite3.SQLITE_BUSY])
def test_failure_state_write_backs_off_on_full_storage(deferred, code, batched):
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker.cfg = {"max_error_backoff_seconds": 20}
    waits = []
    worker._stop = SimpleNamespace(wait=waits.append)
    worker._stats_lock = threading.Lock()
    worker._stats = {"yields": 0, "errors": 0}
    worker._project_row = lambda root: None
    worker._record_failure_telemetry = lambda *args: None

    def failed_commit(*args, **kwargs):
        error = sqlite3.OperationalError("commit failed")
        error.sqlite_errorcode = code
        if batched:
            futures = [concurrent.futures.Future() for _ in range(2)]
            PreprocessWriteActor._fail_batch([(lambda con: None, f) for f in futures], error)
            assert all(f.done() for f in futures)
            futures[1].result()
        raise error

    worker._set_project = failed_commit
    if deferred:
        worker._defer_project_step("fixture", _RetryablePreprocessingError("busy", retry_after_seconds=1), 0.2)
    else:
        worker._record_project_step_failure("fixture", RuntimeError("indexing failed"), 0.2)
    assert waits == ([20] if code == sqlite3.SQLITE_FULL else [0.2])


def test_gpu_worker_survives_transient_selection_writer_failure():
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker.cfg = {"startup_delay_seconds": 0, "poll_seconds": 0.2}
    worker._stop = threading.Event()
    worker._paused = threading.Event()
    worker._gpu_wakeup = threading.Event()
    worker._stats_lock = threading.Lock()
    worker._stats = {"yields": 0}
    worker.background_gpu = SimpleNamespace(ready=lambda: True)
    worker._background_work_allowed = lambda: True
    selections = []

    def select():
        selections.append(True)
        if len(selections) == 1:
            raise _RetryablePreprocessingError("writer busy", retry_after_seconds=1)
        worker._stop.set()
        return None

    worker._next_gpu_project = select
    worker._gpu_loop()
    assert len(selections) == 2 and worker._stats["yields"] == 1


@pytest.mark.parametrize("retryable", [True, False])
def test_gpu_worker_records_project_failure(retryable):
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker.cfg = {"startup_delay_seconds": 0, "poll_seconds": 0.2}
    worker._stop = threading.Event()
    worker._paused = threading.Event()
    worker._gpu_wakeup = threading.Event()
    worker._stats_lock = threading.Lock()
    worker._stats = {"yields": 0, "errors": 0}
    worker.background_gpu = SimpleNamespace(ready=lambda: True)
    worker._background_work_allowed = lambda: True
    worker._next_gpu_project = lambda: {"root": "synthetic"}
    worker._project_row = lambda root: None
    worker._record_failure_telemetry = lambda *args: None
    recorded = []

    def run(row):
        if retryable:
            raise _RetryablePreprocessingError("capacity busy", retry_after_seconds=2)
        raise _NonRetryablePreprocessingError("invalid input")

    def record(root, **fields):
        recorded.append((root, fields))
        worker._stop.set()

    worker._run_project_step = run
    worker._set_project = record
    worker._gpu_loop()
    assert recorded[0][0] == "synthetic"
    assert recorded[0][1]["status"] == ("waiting" if retryable else "error")
    if not retryable:
        assert recorded[0][1]["paused"] is True


@pytest.mark.parametrize("retryable", [True, False])
def test_project_failure_is_recorded_before_releasing_step_owner(retryable):
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker.cfg = {"poll_seconds": 0.2}
    worker._paused = threading.Event()
    worker._background_work_allowed = lambda: True
    worker._step_locks_guard = threading.Lock()
    worker._step_locks = {}
    worker._stats_lock = threading.Lock()
    worker._speed_tracker = {}
    worker._project_row = lambda root: {"root": root, "phase": "rag", "status": "queued",
                                        "registered_at": 10, "workspace": "test"}
    observed = []

    def fail(row):
        if retryable:
            raise _RetryablePreprocessingError("busy", retry_after_seconds=2)
        raise _NonRetryablePreprocessingError("invalid")

    def record(root, exc, poll, registration):
        assert registration == (10, "test")
        assert type(exc) is (_RetryablePreprocessingError if retryable else _NonRetryablePreprocessingError)
        observed.append(worker._step_locks[root].locked())

    worker._step = fail
    worker._defer_project_step = record
    worker._record_project_step_failure = record
    assert worker._run_project_step({"root": "synthetic", "phase": "rag", "status": "queued"}) is None
    assert observed == [True]
    assert not worker._step_locks["synthetic"].locked()


@pytest.mark.parametrize("progressed", [True, False])
def test_recovery_is_recorded_only_for_progress_under_step_owner(progressed):
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker._stats_lock = threading.Lock()
    worker._speed_tracker = {}
    worker._paused = threading.Event()
    worker._background_work_allowed = lambda: True
    worker._step_locks_guard = threading.Lock()
    worker._step_locks = {}
    worker._project_row = lambda root: {"root": root, "phase": "rag", "status": "queued"}
    worker._step = lambda row: progressed
    observed = []
    worker._mark_step_recovered = lambda root: observed.append(worker._step_locks[root].locked())
    assert worker._run_project_step({"root": "synthetic", "phase": "rag", "status": "queued"}) is progressed
    assert observed == ([True] if progressed else [])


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
            last_error TEXT, stats_json TEXT DEFAULT '{}', inventory_request_generation INTEGER NOT NULL DEFAULT 0,
            inventory_completed_generation INTEGER NOT NULL DEFAULT 0,
            inventory_content_recheck_generation INTEGER NOT NULL DEFAULT 0
        )""")
        con.execute("""CREATE TABLE file_refs (
            root TEXT, path TEXT, content_hash TEXT DEFAULT '', card_key TEXT, size INTEGER NOT NULL DEFAULT 0,
            needs_hash INTEGER DEFAULT 0,
            updated_at REAL DEFAULT 0, PRIMARY KEY(root,path)
        )""")
        con.execute("CREATE TABLE project_cards (root TEXT PRIMARY KEY, card_json TEXT)")
        con.commit()

    instance = ProjectPreprocessor.__new__(ProjectPreprocessor)

    instance.cfg = {"disable_llm_card_synthesis": True}
    instance._sqlite_busy_seconds = 5.0
    instance.db_path = db
    instance._connect = connect
    instance._db_lock = threading.RLock()
    instance._sqlite_write_retries = 1
    instance.max_preprocessing_projects = 4
    instance._watcher_active = True
    instance._dirty_lock = threading.Lock()
    instance._missed_watch_events = {}
    now = [1_000_000.0]
    monkeypatch.setattr("local_ai_hub.preprocess.time.time", lambda: now[0])
    instance._test_now = now
    return instance, connect


def add(connect, root, phase, *, updated_at, last_requested_at, status="running"):
    with closing(connect()) as con:
        con.execute(
            "INSERT INTO projects(root,status,phase,updated_at,last_requested_at) VALUES(?,?,?,?,?)",
            (root, status, phase, updated_at, last_requested_at),
        )
        con.commit()


def test_active_inventory_precedes_hash_even_when_hash_is_older(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "hash-active", "hash", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "inventory-active", "inventory", updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_cpu_project()["root"] == "inventory-active"


@pytest.mark.parametrize(
    "failure",
    [
        TimeoutError("writer busy"),
        _RetryablePreprocessingError("writer queue saturated", retry_after_seconds=30.0),
    ],
    ids=["timeout", "queue-saturated"],
)
def test_cpu_selection_survives_a_busy_slot_rebalance_writer(scheduler, failure):
    instance, connect = scheduler
    add(connect, "runnable", "inventory", updated_at=0, last_requested_at=0, status="queued")
    submitted = {}

    def timed_out_write(operation, **kwargs):
        submitted.update(kwargs)
        raise failure

    instance._write_retry = timed_out_write

    assert instance._next_cpu_project(rebalance=True)["root"] == "runnable"
    assert submitted["actor_timeout"] < 1.0


def test_active_base_layer_precedes_rag(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "rag-active", "rag", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "deterministic-active", "deterministic", updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_cpu_project()["root"] == "deterministic-active"


def test_active_rag_precedes_files_within_second_layer(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "files-active", "files", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "rag-active", "rag", updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_cpu_project()["root"] == "rag-active"


def test_cpu_selection_does_not_auto_unpause_rebuild_required_state(scheduler):
    instance, connect = scheduler
    instance.rag = None
    add(connect, "needs-rebuild", "rag", updated_at=0, last_requested_at=0, status="error")
    with closing(connect()) as con:
        con.execute(
            "UPDATE projects SET paused=1,last_error='embedding_space_rebuild_required' WHERE root=?",
            ("needs-rebuild",),
        )
        con.commit()

    assert instance._next_cpu_project() is None
    with closing(connect()) as con:
        row = con.execute("SELECT status,paused,last_error FROM projects WHERE root=?", ("needs-rebuild",)).fetchone()
    assert tuple(row) == ("error", 1, "embedding_space_rebuild_required")


def test_unwatched_complete_projects_still_get_periodic_inventory(scheduler):
    instance, connect = scheduler
    instance.rag = None
    instance._watched_roots = frozenset({"watched"})
    add(connect, "watched", "complete", updated_at=0, last_requested_at=0, status="complete")
    assert instance._next_cpu_project(rebalance=False) is None
    add(connect, "unwatched", "complete", updated_at=0, last_requested_at=0, status="complete")
    assert instance._watcher_covers("watched")
    assert not instance._watcher_covers("unwatched")
    assert instance._next_cpu_project(rebalance=False)["root"] == "unwatched"


@pytest.mark.parametrize("lane", ["periodic", "unwatched", "rag", "synthesis"])
def test_completed_maintenance_skips_unavailable_and_owned_heads(scheduler, tmp_path, lane):
    from types import SimpleNamespace

    instance, connect = scheduler
    instance.max_preprocessing_projects = 2
    instance._watcher_active = lane != "periodic"
    missing = tmp_path / "missing"
    alias = tmp_path / ".codex" / "worktrees" / "alias"
    (alias / ".serena").mkdir(parents=True)
    locked, uncertain, ready = (tmp_path / name for name in ("locked", "uncertain", "ready"))
    for root in (locked, uncertain, ready):
        root.mkdir()
    roots = [str(path) for path in (missing, alias, locked, uncertain, ready)]
    lock = threading.Lock()
    instance._step_locks_guard = threading.Lock()
    instance._step_locks = {str(locked): lock}
    instance._unconfirmed_writes = {str(uncertain)}
    instance._watched_roots = frozenset(roots) if lane == "rag" else frozenset()
    instance.rag = None
    probes = []
    if lane == "rag":
        instance.deterministic = None
        instance._project_phase_allowed = lambda *_: True
        instance.rag = SimpleNamespace(indexed_paths=lambda **kw: probes.append(kw["workspace"]) or set())
    for root in roots:
        add(connect, root, "complete", updated_at=0, last_requested_at=0, status="complete")
    with closing(connect()) as con, con:
        con.execute("ALTER TABLE projects ADD COLUMN workspace TEXT")
        con.execute("ALTER TABLE projects ADD COLUMN registered_at REAL DEFAULT 10")
        con.execute("ALTER TABLE projects ADD COLUMN generation INTEGER DEFAULT 1")
        con.execute("ALTER TABLE file_refs ADD COLUMN rag_hash TEXT")
        for index, root in enumerate(roots):
            con.execute("UPDATE projects SET next_check_at=?,workspace=root WHERE root=?", (index, root))
            if lane == "synthesis":
                con.execute("INSERT INTO project_cards VALUES(?, '{}')", (root,))
            if lane == "rag":
                con.execute("INSERT INTO file_refs(root,path,content_hash,rag_hash) VALUES(?,'a.py','h','h')", (root,))

    with lock:
        selected = instance._next_cpu_project(rebalance=False)
    if lane == "synthesis":
        assert selected is None
    else:
        assert selected is not None and selected["root"] == str(ready)
    assert probes == ([str(ready)] if lane == "rag" else [])
    with closing(connect()) as con:
        rows = con.execute("SELECT root,phase,next_check_at FROM projects ORDER BY rowid").fetchall()
        assert [(row["phase"], row["next_check_at"]) for row in rows[:-1]] == [("complete", i) for i in range(4)]
        assert rows[-1]["phase"] == {"rag": "rag", "synthesis": "project"}.get(lane, "complete")


@pytest.mark.parametrize("outcome", ["repair", "healthy", "failure"])
@pytest.mark.parametrize("changed", [
    "registered_at", "workspace", "inventory_completed_generation", "inventory_request_generation",
    "generation", "retry_after", None,
])
def test_completed_rag_rechecks_snapshot_before_publication(scheduler, tmp_path, outcome, changed):
    from types import SimpleNamespace

    instance, connect = scheduler
    now = instance._test_now[0]
    root = str(tmp_path)
    instance._watcher_active = False
    instance.deterministic = None
    instance._project_phase_allowed = lambda *_: True
    add(connect, root, "complete", updated_at=100, last_requested_at=0, status="complete")
    with closing(connect()) as con, con:
        con.execute("ALTER TABLE projects ADD COLUMN workspace TEXT DEFAULT 'ws'")
        con.execute("ALTER TABLE projects ADD COLUMN registered_at REAL DEFAULT 10")
        con.execute("ALTER TABLE projects ADD COLUMN generation INTEGER DEFAULT 1")
        con.execute("ALTER TABLE file_refs ADD COLUMN rag_hash TEXT")
        con.execute("INSERT INTO file_refs(root,path,content_hash,rag_hash) VALUES(?,'a.py','h','h')", (root,))

    probes = []

    def indexed_paths(*, workspace, paths):
        probes.append((workspace, paths))
        with closing(connect()) as con, con:
            if changed == "workspace":
                con.execute("UPDATE projects SET workspace='other'")
            elif changed == "retry_after":
                con.execute("UPDATE projects SET retry_after=?", (now + 600,))
            elif changed:
                con.execute({
                    "registered_at": "UPDATE projects SET registered_at=registered_at+1",
                    "generation": "UPDATE projects SET generation=generation+1",
                    "inventory_completed_generation": "UPDATE projects SET inventory_completed_generation=1",
                    "inventory_request_generation": "UPDATE projects SET inventory_request_generation=1",
                }[changed])
        if outcome == "failure":
            raise RuntimeError("interrupted probe")
        return set(paths) if outcome == "healthy" else set()

    instance.rag = SimpleNamespace(indexed_paths=indexed_paths, indexed_chunk_paths=lambda **kw: set(kw["paths"]))
    result = instance._next_cpu_project(rebalance=False)
    assert probes == [("ws", ["a.py"])]
    with closing(connect()) as con:
        row = con.execute("SELECT status,phase,next_check_at,updated_at FROM projects").fetchone()
        rag_hash = con.execute("SELECT rag_hash FROM file_refs").fetchone()[0]
    if changed:
        assert tuple(row) == ("complete", "complete", 0, 100)
        assert result is None and rag_hash == "h"
    elif outcome == "repair":
        assert result["phase"] == "rag" and row["status"] == "queued" and rag_hash is None
    else:
        assert row["next_check_at"] == now + (300 if outcome == "failure" else 1800)
        assert rag_hash == "h"
        assert (result is None) == (outcome == "failure")


def test_active_files_precede_optional_phases(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "modules-active", "modules", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "files-active", "files", updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_cpu_project()["root"] == "files-active"


@pytest.mark.parametrize(
    ("earlier", "later"),
    [
        ("hash", "code_index"),
        ("code_index", "deterministic"),
        ("deterministic", "lexical"),
        ("lexical", "rag"),
        ("rag", "files"),
        ("files", "serena_optional"),
        ("serena_optional", "modules"),
        ("modules", "project"),
        ("project", "hot_queries"),
    ],
)
def test_phase_order_beats_small_timestamp_differences(scheduler, earlier, later):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "later-phase", later, updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "earlier-phase", earlier, updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_cpu_project()["root"] == "earlier-phase"


def test_retired_serena_checkpoint_is_not_schedulable(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "retired-serena", "serena", updated_at=now - 10, last_requested_at=now - 5)

    instance.rag = None
    assert "serena" not in instance.phases()
    assert instance._next_cpu_project() is None


def test_new_projects_enter_lexical_directly_after_deterministic(scheduler):
    instance, _connect = scheduler
    transitions = []
    instance.deterministic = None
    instance._set_project = lambda root, **values: transitions.append((root, values))

    assert instance._step_deterministic({"root": "repo", "generation": 0}) is True
    assert transitions[-1][1]["phase"] == "lexical"


def test_deterministic_batch_timeout_splits_and_keeps_progress(scheduler):
    instance, connect = scheduler
    with closing(connect()) as con:
        con.executemany(
            "INSERT INTO file_refs(root,path,content_hash,needs_hash) VALUES(?,?,?,0)",
            [("repo", f"file_{index}.py", f"hash_{index}") for index in range(4)],
        )
        con.commit()

    class TimedBatch:
        def __init__(self):
            self.calls = []
            self.completed = []

        def prune(self, _root, _paths):
            return None

        def _connect(self):
            con = sqlite3.connect(":memory:")
            con.execute("CREATE TABLE files(root TEXT, path TEXT, content_hash TEXT)")
            return con

        def update_files_batch(self, _root, items):
            paths = [path for path, _digest in items]
            self.calls.append(paths)
            if len(paths) > 1:
                raise TimeoutError
            self.completed.extend(paths)
            return {"updated": 1, "cached": 0}

    deterministic = TimedBatch()
    progress = []
    instance.cfg = {"deterministic_files_per_step": 4}
    instance.deterministic = deterministic
    instance._missing_refs_checked_generations = set()
    instance._prune_missing_file_refs = lambda _root: None
    instance._stats_lock = threading.Lock()
    instance._stats = {"deterministic_files": 0}
    instance._record_progress = lambda root, count: progress.append((root, count))
    instance._set_project = lambda *_args, **_values: pytest.fail("successful split batches should not wait")

    assert instance._step_deterministic({"root": "repo", "generation": 0}) is True
    assert [len(batch) for batch in deterministic.calls] == [4, 2, 1, 1, 2, 1, 1]
    assert deterministic.completed == [f"file_{index}.py" for index in range(4)]
    assert instance._stats["deterministic_files"] == 4
    assert progress == [("repo", 4)]


def test_file_phase_enters_optional_serena_checkpoint(scheduler):
    instance, _connect = scheduler
    transitions = []
    instance.config = {"background_gpu": {}}
    instance.cfg = {"auto_recheck_seconds": 1800}
    instance._file_card_enrichment_enabled = lambda: False
    instance._find_next_files = lambda _root, _limit, **_kwargs: []
    instance._set_project = lambda root, **values: transitions.append((root, values))

    assert instance._step_file_card({"root": "repo", "phase": "files"}) is True
    assert transitions[-1][1]["phase"] == "serena_optional"


def test_optional_serena_checkpoint_routes_to_modules(scheduler, tmp_path):
    instance, _connect = scheduler
    root = tmp_path / "serena_optional"
    root.mkdir()
    add(_connect, str(root), "serena_optional", updated_at=0, last_requested_at=0, status="queued")
    transitions = []
    instance._background_work_allowed = lambda: True
    instance._yield = lambda: False
    project_transitions = []
    instance._set_project = lambda root, **values: project_transitions.append((root, values))
    instance._step_external_index = lambda _row, backend, next_phase: transitions.append((backend, next_phase)) or True

    assert instance._step({"root": str(root), "phase": "serena_optional", "status": "queued"}) is True
    assert transitions == [("serena", "modules")]
    assert project_transitions == []
    with closing(_connect()) as con:
        assert con.execute("SELECT status FROM projects WHERE root=?", (str(root),)).fetchone()[0] == "running"


@pytest.mark.parametrize("phase", ["unknown", "serena", None, ""])
def test_invalid_checkpoint_phase_fails_closed(scheduler, tmp_path, phase):
    instance, _connect = scheduler
    root = tmp_path / "unknown"
    root.mkdir()
    instance._set_project = lambda *_args, **_kwargs: pytest.fail("unsupported phase must not mutate state")
    with pytest.raises(ValueError, match="unsupported preprocessing phase"):
        instance._step({"root": str(root), "phase": phase, "status": "queued"})


def test_gpu_worker_can_process_files_while_cpu_layer_is_pending(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "files-active", "files", updated_at=now - 5, last_requested_at=now - 5)
    add(connect, "inventory-active", "inventory", updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_gpu_project()["root"] == "files-active"


def test_gpu_can_reconcile_rag_while_cpu_owns_the_head(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "cpu-index", "code_index", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "rag-index", "rag", updated_at=now - 10, last_requested_at=now - 5)
    lock = threading.Lock()
    instance._step_locks_guard = threading.Lock()
    instance._step_locks = {"cpu-index": lock}

    with lock:
        assert instance._next_gpu_project()["root"] == "rag-index"
    assert instance._next_gpu_project()["root"] == "rag-index"


def test_embedding_worker_does_not_require_generation_readiness(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "cpu-index", "code_index", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "file-cards", "files", updated_at=now - 15, last_requested_at=now - 5)
    add(connect, "rag-index", "rag", updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_gpu_project(rag_only=True)["root"] == "rag-index"


def test_embedding_selection_filters_before_limit(scheduler):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    # A previous slot allocation may still have several running projects.
    instance._rebalance_processing_slots = lambda con: None
    now = instance._test_now[0]
    add(connect, "cpu-index", "code_index", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "rag-index", "rag", updated_at=now - 10, last_requested_at=now - 5)
    assert instance._next_gpu_project(rag_only=True)["root"] == "rag-index"


def test_embedding_only_does_not_schedule_generation_enrichment(scheduler):
    instance, _ = scheduler
    instance._file_card_enrichment_enabled = lambda: pytest.fail("generation path inspected")
    assert instance._next_gpu_project(rag_only=True) is None


def test_gpu_skips_locked_head_within_preferred_phase(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "locked-files", "files", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "available-files", "files", updated_at=now - 10, last_requested_at=now - 5)
    instance._project_limit = lambda: 2
    lock = threading.Lock()
    lock.acquire()
    instance._step_locks_guard = threading.Lock()
    instance._step_locks = {"locked-files": lock}

    try:
        assert instance._next_gpu_project()["root"] == "available-files"
    finally:
        lock.release()


def test_gpu_skips_locked_phase_when_another_project_can_run(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "locked-files", "files", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "available-modules", "modules", updated_at=now - 10, last_requested_at=now - 5)
    instance._project_limit = lambda: 2
    lock = threading.Lock()
    lock.acquire()
    instance._step_locks_guard = threading.Lock()
    instance._step_locks = {"locked-files": lock}

    try:
        assert instance._next_gpu_project()["root"] == "available-modules"
    finally:
        lock.release()


def test_project_expires_at_24_hours_and_foreground_touch_reactivates_it(scheduler, tmp_path):
    instance, connect = scheduler
    now = instance._test_now[0]
    active_root = str(tmp_path / "active")
    inactive_root = str(tmp_path / "inactive")
    (tmp_path / "active").mkdir()
    (tmp_path / "inactive").mkdir()
    add(connect, active_root, "inventory", updated_at=now - 10, last_requested_at=now - 86_400 + 1)
    add(connect, inactive_root, "inventory", updated_at=now - 11, last_requested_at=now - 86_400 - 1)

    assert instance._next_cpu_project()["root"] == active_root

    instance._test_now[0] += 2
    assert instance._next_cpu_project()["root"] == inactive_root

    instance._touch_lock = threading.Lock()
    instance._last_touch = {}
    instance._touch_debounce_seconds = 15.0

    def write_retry(attempt, **_kwargs):
        with closing(connect()) as con:
            cur = attempt(con)
            con.commit()
            return cur

    instance._write_retry = write_retry
    assert instance.touch_if_registered(active_root) is True
    assert instance._next_cpu_project()["root"] == active_root


def test_touch_updates_only_matching_absolute_root(scheduler, tmp_path):
    instance, connect = scheduler
    now = instance._test_now[0]
    root_a = str(tmp_path / "project-a")
    root_b = str(tmp_path / "project-b")
    (tmp_path / "project-a").mkdir()
    (tmp_path / "project-b").mkdir()
    old = now - 86_401
    add(connect, root_a, "inventory", updated_at=now - 10, last_requested_at=old)
    add(connect, root_b, "inventory", updated_at=now - 10, last_requested_at=old)
    instance._touch_lock = threading.Lock()
    instance._last_touch = {}
    instance._touch_debounce_seconds = 15.0

    def write_retry(attempt, **_kwargs):
        with closing(connect()) as con:
            cur = attempt(con)
            con.commit()
            return cur

    instance._write_retry = write_retry

    assert instance.touch_if_registered(root_a) is True
    with closing(connect()) as con:
        rows = {str(row["root"]): float(row["last_requested_at"]) for row in con.execute(
            "SELECT root,last_requested_at FROM projects"
        )}
    assert rows[root_a] == now
    assert rows[root_b] == old


def test_background_step_does_not_refresh_foreground_activity(scheduler, tmp_path):
    instance, connect = scheduler
    root = str(tmp_path / "repo")
    (tmp_path / "repo").mkdir()
    now = instance._test_now[0]
    add(connect, root, "inventory", updated_at=now - 10, last_requested_at=now - 100)
    instance._background_work_allowed = lambda: True
    instance._yield = lambda: False
    instance._set_project = lambda *_args, **_kwargs: None
    instance._step_inventory = lambda _row: True
    instance.touch_if_registered = lambda _root: pytest.fail("background step refreshed foreground activity")

    assert instance._step({"root": root, "phase": "inventory", "status": "queued"}) is True

    with closing(connect()) as con:
        row = con.execute("SELECT last_requested_at FROM projects WHERE root=?", (root,)).fetchone()
    assert float(row[0]) == now - 100


def test_project_limit_bounds_candidates_and_does_not_skip_locked_head(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "locked-head", "inventory", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "over-limit", "inventory", updated_at=now - 10, last_requested_at=now - 5)
    instance._rebalance_processing_slots = lambda _con, preferred_root=None: None
    instance._project_limit = lambda: 1
    lock = threading.Lock()
    lock.acquire()
    instance._step_locks_guard = threading.Lock()
    instance._step_locks = {"locked-head": lock}

    try:
        assert instance._next_cpu_project() is None
    finally:
        lock.release()


def test_stale_project_ages_ahead_of_new_active_work(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "new-active", "inventory", updated_at=now - 10, last_requested_at=now - 5)
    add(connect, "aged-inactive", "modules", updated_at=now - 301, last_requested_at=now - 86_401)

    assert instance._next_cpu_project()["root"] == "aged-inactive"


def test_active_project_precedes_inactive_even_when_inactive_phase_is_earlier(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "inactive-base", "inventory", updated_at=now - 20, last_requested_at=now - 86_401)
    add(connect, "active-optional", "modules", updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_cpu_project()["root"] == "active-optional"


def test_inactive_force_refresh_does_not_jump_active_layer(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "inactive-forced", "inventory", updated_at=now - 20, last_requested_at=now - 86_401)
    add(connect, "active-normal", "modules", updated_at=now - 10, last_requested_at=now - 5)
    with closing(connect()) as con:
        con.execute("UPDATE projects SET force_refresh=1 WHERE root='inactive-forced'")
        con.commit()

    assert instance._next_cpu_project()["root"] == "active-normal"


def test_recent_foreground_activity_boosts_project_within_its_layer(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "recently-used", "inventory", updated_at=now - 30, last_requested_at=now - 1)
    add(connect, "older-use", "inventory", updated_at=now - 10, last_requested_at=now - 120)

    assert instance._next_cpu_project()["root"] == "recently-used"


def test_scheduler_alternates_projects_after_durable_progress(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "project-a", "hash", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "project-b", "hash", updated_at=now - 20, last_requested_at=now - 5)

    first = instance._next_cpu_project()
    assert first["root"] == "project-a"
    with closing(connect()) as con:
        con.execute("UPDATE projects SET updated_at=? WHERE root=?", (now, first["root"]))
        con.commit()

    assert instance._next_cpu_project()["root"] == "project-b"


def test_restart_resumes_from_persisted_phase(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "resumed", "hash", updated_at=now - 10, last_requested_at=now - 5)

    resumed = ProjectPreprocessor.__new__(ProjectPreprocessor)

    resumed._sqlite_busy_seconds = 5.0
    resumed._connect = connect
    resumed._db_lock = threading.RLock()
    resumed._sqlite_write_retries = 1
    resumed.max_preprocessing_projects = 4

    row = resumed._next_cpu_project()
    assert row["root"] == "resumed"
    assert row["phase"] == "hash"


def test_retry_after_defers_phase_without_blocking_other_projects(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "deferred", "inventory", updated_at=now - 30, last_requested_at=now - 5)
    add(connect, "ready", "hash", updated_at=now - 10, last_requested_at=now - 5)
    with closing(connect()) as con:
        con.execute("UPDATE projects SET retry_after=? WHERE root='deferred'", (now + 60,))
        con.commit()

    assert instance._next_cpu_project()["root"] == "ready"


@pytest.mark.parametrize("worker", ["_next_cpu_project", "_next_gpu_project"])
@pytest.mark.parametrize("status", ["running", "queued", "waiting"])
def test_unowned_checkpoint_in_backoff_releases_only_slot(scheduler, worker, status):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    now = instance._test_now[0]
    add(connect, "deferred", "files", status=status, updated_at=now - 2000, last_requested_at=now - 10)
    add(connect, "ready", "files", status="waiting", updated_at=now - 10, last_requested_at=0)
    with closing(connect()) as con:
        con.execute("UPDATE projects SET retry_after=? WHERE root='deferred'", (now + 60,))
        con.commit()

    lock = threading.Lock()
    instance._step_locks_guard = threading.Lock()
    instance._step_locks = {"deferred": lock}
    instance._file_card_enrichment_enabled = lambda: False
    with lock:
        assert getattr(instance, worker)() is None
    assert getattr(instance, worker)()["root"] == "ready"
    with closing(connect()) as con:
        checkpoint = con.execute("SELECT status,retry_after FROM projects WHERE root='deferred'").fetchone()
        assert tuple(checkpoint) == ("waiting", now + 60)
    instance._test_now[0] += 60
    assert getattr(instance, worker)()["root"] == "deferred"


@pytest.mark.parametrize("worker", ["_next_cpu_project", "_next_gpu_project"])
def test_due_error_needs_an_admitted_slot_even_when_peer_is_locked(scheduler, worker):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    instance._file_card_enrichment_enabled = lambda: False
    now = instance._test_now[0]
    add(connect, "owner", "files", updated_at=now, last_requested_at=now)
    add(connect, "retry", "files", status="error", updated_at=now - 2000, last_requested_at=0)
    with closing(connect()) as con:
        con.execute("""UPDATE projects SET retry_after=?,last_error='transient',
                       stats_json='{"consecutive_errors":2}' WHERE root='retry'""", (now - 1,))
        con.commit()
    lock = threading.Lock()
    instance._step_locks_guard = threading.Lock()
    instance._step_locks = {"owner": lock}
    with lock:
        assert getattr(instance, worker)() is None
        assert not instance._claim_project_step("retry", "files")
    selected = getattr(instance, worker)()
    assert selected["root"] == "retry"
    assert selected["last_error"] == "transient"
    assert selected["stats_json"] == '{"consecutive_errors":2}'


@pytest.mark.parametrize("invalid_retry", ["broken", float("inf"), -1])
def test_bad_retry_does_not_break_admission_or_lose_checkpoint(scheduler, invalid_retry):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    now = instance._test_now[0]
    add(connect, "broken", "files", status="waiting", updated_at=now - 2000, last_requested_at=0)
    add(connect, "ready", "files", status="waiting", updated_at=now, last_requested_at=0)
    with closing(connect()) as con:
        con.execute("UPDATE projects SET retry_after=? WHERE root='broken'", (invalid_retry,))
        con.commit()
    assert instance._next_cpu_project()["root"] == "ready"
    with closing(connect()) as con:
        row = con.execute("SELECT status,paused,retry_after FROM projects WHERE root='broken'").fetchone()
        assert tuple(row) == ("error", 1, invalid_retry)


def test_backoff_error_leaves_capacity_for_periodic_inventory(scheduler):
    instance, connect = scheduler
    instance.max_preprocessing_projects = 1
    instance.rag = None
    now = instance._test_now[0]
    add(connect, "retry", "files", status="error", updated_at=now, last_requested_at=0)
    add(connect, "unwatched", "complete", updated_at=0, last_requested_at=0, status="complete")
    with closing(connect()) as con:
        con.execute("UPDATE projects SET retry_after=? WHERE root='retry'", (now + 60,))
        con.commit()
    assert instance._next_cpu_project()["root"] == "unwatched"


def test_gpu_selector_respects_global_phase_order_and_files_precedes_modules(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    add(connect, "modules", "modules", updated_at=now - 20, last_requested_at=now - 5)
    add(connect, "files", "files", updated_at=now - 10, last_requested_at=now - 5)

    assert instance._next_gpu_project()["root"] == "files"


@pytest.mark.parametrize(
    ("selector", "kwargs", "blocks_on_rebalance"),
    [
        ("_next_cpu_project", {"rebalance": True}, True),
        ("_next_cpu_project", {"rebalance": False}, False),
        ("_next_gpu_project", {}, False),
    ],
)
def test_scheduler_selector_serializes_rebalance_with_writer_actor(
    scheduler, selector, kwargs, blocks_on_rebalance
):
    instance, connect = scheduler
    now = instance._test_now[0]
    with closing(connect()) as con:
        initialize_wal(con)
    for index in range(5):
        phase = "files" if selector == "_next_gpu_project" else "inventory"
        add(connect, f"project-{index}", phase, updated_at=now - 10, last_requested_at=now - 5)

    actor = PreprocessWriteActor(instance.db_path, timeout_seconds=10)
    actor.start()
    actor_started = threading.Event()
    selector_started = threading.Event()
    release_actor = threading.Event()
    selector_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    writer_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        instance._write_actor = actor

        def connect_with_short_timeout():
            con = sqlite3.connect(actor.db_path, timeout=0.01)
            con.row_factory = sqlite3.Row
            return con

        def hold_writer_transaction(con):
            con.execute("UPDATE projects SET updated_at=updated_at WHERE root='project-0'")
            actor_started.set()
            release_actor.wait(10.0)

        instance._connect = connect_with_short_timeout
        blocker = writer_pool.submit(
            actor.submit,
            hold_writer_transaction,
        )
        assert actor_started.wait(5.0)

        def select_project():
            selector_started.set()
            return getattr(instance, selector)(**kwargs)

        selected = selector_pool.submit(select_project)
        assert selector_started.wait(5.0)
        if blocks_on_rebalance:
            deadline = time.monotonic() + 5.0
            while actor._queue.qsize() == 0 and not selected.done() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert actor._queue.qsize() == 1
            if selected.done():
                selected.result()
            assert not selected.done()
        else:
            assert selected.result(timeout=5.0)["root"].startswith("project-")

        release_actor.set()
        blocker.result(timeout=5.0)
        if blocks_on_rebalance:
            selected.result(timeout=5.0)
    finally:
        release_actor.set()
        actor.stop()
        selector_pool.shutdown(wait=True)
        writer_pool.shutdown(wait=True)

@pytest.mark.parametrize("reason", ["operational_pause", "foreground_yield"])
def test_temporary_yield_returns_running_project_to_selectable_queue(scheduler, tmp_path, reason):
    instance, connect = scheduler
    now = instance._test_now[0]
    root = tmp_path / "yielded"
    root.mkdir()
    root = instance._root(str(root))
    add(connect, root, "rag", updated_at=now, last_requested_at=now)
    instance._background_work_allowed = lambda: reason != "operational_pause"
    instance._yield = lambda: reason == "foreground_yield"
    instance._first_unowned_project = lambda rows: rows[0]

    assert instance._step({"root": root, "phase": "rag", "status": "running"}) is False
    selected = instance._next_cpu_project(rebalance=False)
    assert selected is not None
    assert selected["root"] == root
    assert selected["status"] == "queued"
    assert selected["paused"] == 0

def test_rebalance_recovers_legacy_temporary_pause_but_respects_operator_pause(scheduler):
    instance, connect = scheduler
    now = instance._test_now[0]
    for root in ("temporary", "operator"):
        add(connect, root, "rag", updated_at=now, last_requested_at=now, status="paused")
    with closing(connect()) as con:
        con.execute("UPDATE projects SET paused=1 WHERE root='operator'")
        instance._rebalance_processing_slots(con)
        rows = {row["root"]: (row["status"], row["paused"]) for row in con.execute("SELECT * FROM projects")}
        con.commit()
    assert rows["temporary"] == ("queued", 0)
    assert rows["operator"] == ("paused", 1)
