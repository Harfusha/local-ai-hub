import sqlite3
import threading
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import (
    ProjectPreprocessor, _NonRetryablePreprocessingError, _RetryablePreprocessingError,
)


@pytest.mark.parametrize("reason,started,delay", [
    ("gpu_reservation_busy", False, 10),
    ("gpu_reservation_busy", True, 60),
    ("gpu_capacity_lease_blocked", False, 10),
    ("gpu_capacity_lease_blocked", True, 60),
    ("capacity_telemetry_unavailable", False, 60),
])
def test_rag_gpu_busy_backoff(tmp_path, reason, started, delay):
    database = tmp_path / "test.sqlite"

    def connect():
        connection = sqlite3.connect(database)
        connection.row_factory = sqlite3.Row
        return connection

    with closing(connect()) as connection:
        connection.execute("""CREATE TABLE file_refs (
            root, path, content_hash, needs_hash, rag_hash, last_accessed_at,
            centrality_score, size)""")
        connection.execute("INSERT INTO file_refs VALUES ('root','a.py','hash',0,NULL,0,0,1)")
        connection.commit()
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.cfg = {"rag_files_per_step": 1}
    pre._db_lock = threading.RLock()
    pre._stats_lock = threading.Lock()
    pre._stats = {"rag_steps": 0}
    pre._connect = connect
    pre._yield = lambda: False
    pre.deterministic = None
    pre._audit_rag_sync_batch = lambda *_: None
    pre._rag_reindex_paths = lambda *args, **kwargs: []
    pre.rag = SimpleNamespace(index_paths_step=lambda *args, **kwargs: {
        "success": False, "retryable": True, "error_code": "gpu_reserved",
        "gpu_admission_reason": reason, "operation_not_started": not started,
    })
    if started and reason in {"gpu_reservation_busy", "gpu_capacity_lease_blocked"}:
        with pytest.raises(_NonRetryablePreprocessingError) as error:
            pre._step_rag({"root": "root", "workspace": "workspace"})
        assert error.value.error_code == "rag_outcome_unknown"
        return
    with pytest.raises(_RetryablePreprocessingError) as error:
        pre._step_rag({"root": "root", "workspace": "workspace"})
    assert error.value.retry_after_seconds == delay


def test_due_gpu_contention_waiting_project_reenters_gpu_queue(tmp_path):
    now = time.time()
    database = tmp_path / "scheduler.sqlite"

    class Scheduler(ProjectPreprocessor):
        PHASES = ("inventory", "rag", "complete")

        def __init__(self):
            self.path = database
            self._db_lock = threading.RLock()
            self._step_locks_guard = threading.Lock()
            self._step_locks = {}

        def _connect(self):
            connection = sqlite3.connect(self.path)
            connection.row_factory = sqlite3.Row
            return connection

        def _project_limit(self):
            return 4

        def _write_retry(self, operation, **_kwargs):
            with closing(self._connect()) as connection, connection:
                return operation(connection)

    scheduler = Scheduler()
    with closing(scheduler._connect()) as connection, connection:
        connection.execute("""CREATE TABLE projects (
            root TEXT, status TEXT, phase TEXT, paused INTEGER, retry_after REAL,
            last_requested_at REAL, updated_at REAL, force_refresh INTEGER,
            next_check_at REAL DEFAULT 0, last_error TEXT,
            inventory_request_generation INTEGER, inventory_completed_generation INTEGER
        )""")
        connection.execute("CREATE TABLE file_refs(root, needs_hash)")
        connection.execute(
            "INSERT INTO projects VALUES (?, 'waiting', 'rag', 0, ?, 0, ?, 0, 0, NULL, 0, 0)",
            ("project", now + 10, now),
        )

    assert scheduler._next_gpu_project(rag_only=True) is None
    with closing(scheduler._connect()) as connection, connection:
        connection.execute("UPDATE projects SET retry_after=? WHERE root='project'", (now - 1,))

    row = scheduler._next_gpu_project(rag_only=True)
    assert row is not None
    assert row["root"] == "project"
    assert row["status"] == "queued"
