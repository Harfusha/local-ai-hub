import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor


class CpuAdmission:
    def __init__(self):
        self.allowed = True
        self.owners = set()

    def acquire_background_cpu(self, owner, required_memory_bytes, cpu_threads, allow_during_foreground):
        assert required_memory_bytes == 512 * 1024**2
        assert cpu_threads == 1 and allow_during_foreground is False
        if not self.allowed:
            return {"state": "rejected", "reason": "cpu_pressure"}
        self.owners.add(owner)
        return {"state": "accepted", "lease_id": owner}

    def release_background_cpu(self, lease_id, owner):
        assert lease_id == owner
        self.owners.remove(owner)
        return True


def make_preprocessor(phase):
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.scheduler = CpuAdmission()
    pre.cpu_runs_during_foreground = False
    pre._cpu_index_step = threading.local()
    pre._paused, pre._stop = threading.Event(), threading.Event()
    pre._step_locks_guard = threading.Lock()
    pre._step_locks = {}
    pre._stats_lock, pre._stats = threading.Lock(), {}
    pre._background_work_allowed = lambda: True
    pre._project_row = lambda root: {"root": root, "phase": phase, "status": "queued"}
    pre._mark_step_recovered = lambda root: None
    return pre


def test_cpu_index_step_rechecks_and_releases_admission():
    pre = make_preprocessor("code_index")

    def step(row):
        assert pre.scheduler.owners and not pre._yield()
        pre.scheduler.allowed = False
        assert pre._yield()
        return False

    pre._step = step
    assert pre._run_project_step({"root": "repo", "phase": "code_index"}, cpu_index_only=True) is False
    assert not pre.scheduler.owners
    assert not getattr(pre._cpu_index_step, "owner", None)


def test_cpu_index_admission_never_runs_model_phases_or_denied_work():
    pre = make_preprocessor("file_card_enrichment")
    pre._step = lambda row: (_ for _ in ()).throw(AssertionError("unexpected step"))
    assert pre._run_project_step({"root": "repo", "phase": "file_card_enrichment"}, cpu_index_only=True) is None
    pre = make_preprocessor("inventory")
    pre.scheduler.allowed = False
    pre._step = lambda row: (_ for _ in ()).throw(AssertionError("unexpected step"))
    assert pre._run_project_step({"root": "repo", "phase": "inventory"}, cpu_index_only=True) is None
    assert not pre.scheduler.owners


def _create_slot_tables(con):
    con.execute("""CREATE TABLE projects(
        root,status,phase,paused,retry_after,force_refresh,last_requested_at,updated_at,
        next_check_at DEFAULT 0,last_error DEFAULT NULL,
        inventory_request_generation DEFAULT 0,inventory_completed_generation DEFAULT 0)""")
    con.execute("CREATE TABLE file_refs(root, needs_hash)")


def test_cpu_index_slots_prefer_cpu_work_over_blocked_model_work():
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.PHASES = ("inventory", "complete")
    pre._project_limit = lambda: 1
    pre._step_locks_guard = threading.Lock()
    pre._step_locks = {}
    with closing(sqlite3.connect(":memory:")) as con:
        con.row_factory = sqlite3.Row
        _create_slot_tables(con)
        con.executemany("INSERT INTO projects(root,status,phase,paused,retry_after,force_refresh,last_requested_at,updated_at) VALUES(?,?,?,0,0,0,0,?)", [
            ("model", "queued", "file_card_enrichment", 0), ("index", "waiting", "code_index", 1),
        ])
        pre._rebalance_processing_slots(con, cpu_index_only=True)
        assert dict(con.execute("SELECT root,status FROM projects")) == {"model": "waiting", "index": "queued"}


def test_blocked_gpu_phases_do_not_occupy_cpu_index_slots():
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.scheduler = SimpleNamespace(background_allowed=lambda: False)
    pre._scheduler_background_allowed = lambda: False
    pre._project_limit = lambda: 1
    pre._step_locks_guard = threading.Lock()
    pre._step_locks = {}
    with closing(sqlite3.connect(":memory:")) as con:
        con.row_factory = sqlite3.Row
        _create_slot_tables(con)
        con.executemany("INSERT INTO projects(root,status,phase,paused,retry_after,force_refresh,last_requested_at,updated_at) VALUES(?,?,?,0,0,0,0,?)", [
            ("model", "queued", "file_card_enrichment", 0), ("index", "waiting", "inventory", 1),
        ])
        pre._rebalance_processing_slots(con)
        assert dict(con.execute("SELECT root,status FROM projects")) == {"model": "waiting", "index": "queued"}


def test_mode_gate_closes_between_initial_check_and_project_lock_before_cpu_lease():
    pre = make_preprocessor("code_index")
    observations = []
    def mode_gate():
        observations.append(pre.has_active_project_step())
        return len(observations) == 1
    pre._background_work_allowed = mode_gate
    pre._step = lambda row: (_ for _ in ()).throw(AssertionError("late step must not run"))
    assert pre._run_project_step({"root": "repo", "phase": "code_index"}, cpu_index_only=True) is None
    assert observations == [False, True]
    assert not pre.scheduler.owners and not pre.has_active_project_step()
