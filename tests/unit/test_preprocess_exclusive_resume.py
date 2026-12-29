from contextlib import closing
import sqlite3
import threading

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin
from local_ai_hub.service_review import ServiceReviewMixin


class Registry(PreprocessRegistryMixin):
    enabled = True

    def __init__(self, path):
        self.path = path
        self.pause_marker = path.with_suffix(".pause")
        self.battery_pause_marker = path.with_suffix(".battery")
        self._paused = threading.Event()
        self._control_lock = threading.RLock()
        self.writes = self.reads = self.wakes = self.rebalances = 0

        self.retry_scopes = []
        self.invalidations = 0

    def _write_retry(self, fn, **kwargs):
        self.writes += 1
        with closing(sqlite3.connect(self.path)) as con, con:
            return fn(con)

    def _retry_exhausted_card_failures(self, con, now, root=None, *, roots=None):
        self.retry_scopes.append(tuple(roots) if roots is not None else (root,))

    def _invalidate_status_cache(self):
        self.invalidations += 1

    def _rebalance_processing_slots(self, con, **kwargs):
        self.rebalances += 1

    def _wake_all(self):
        self.wakes += 1

    def status(self):
        self.reads += 1
        return {"success": True}


def test_exclusive_resume_requeues_completed_in_one_transaction(tmp_path):
    registry = Registry(tmp_path / "queue.sqlite")
    registry._paused.set()
    registry.pause_marker.touch()
    with closing(sqlite3.connect(registry.path)) as con, con:
        con.execute("""CREATE TABLE projects (
            root TEXT, paused INTEGER, status TEXT, phase TEXT, retry_after REAL,
            next_check_at REAL, updated_at REAL, inventory_request_generation INTEGER DEFAULT 0,
            force_refresh INTEGER DEFAULT 0, last_error TEXT, stats_json TEXT DEFAULT '{}'
        )""")
        con.executemany("INSERT INTO projects(root,paused,status,phase,retry_after,next_check_at,updated_at) VALUES (?, 1, ?, ?, 9, 9, 9)",
                        [("done", "complete", "complete"), ("active", "paused", "rag")])
    assert registry.start_exclusive()["success"]
    assert (registry.writes, registry.reads, registry.wakes, registry.rebalances) == (1, 1, 1, 1)
    assert len(registry.retry_scopes) == 1
    assert sorted(registry.retry_scopes[0]) == ["active", "done"]
    assert not registry._paused.is_set()
    assert not registry.pause_marker.exists()
    with closing(sqlite3.connect(registry.path)) as con:
        rows = con.execute("SELECT root, paused, status, phase FROM projects ORDER BY root").fetchall()
    assert rows == [("active", 0, "queued", "inventory"), ("done", 0, "queued", "inventory")]

def test_battery_resume_does_not_override_manual_pause(tmp_path):
    registry = Registry(tmp_path / "queue.sqlite")
    registry._paused.set()
    registry.pause_marker.touch()
    registry.battery_pause_marker.touch()
    assert registry.resume(source="battery")["success"]
    assert registry._paused.is_set()
    assert registry.pause_marker.exists()
    assert not registry.battery_pause_marker.exists()
    assert registry.writes == 0


def test_regular_resume_does_not_reindex_completed_projects(tmp_path):
    registry = Registry(tmp_path / "queue.sqlite")
    with closing(sqlite3.connect(registry.path)) as con, con:
        con.execute("CREATE TABLE projects (root TEXT, paused INTEGER, status TEXT, phase TEXT, retry_after REAL, next_check_at REAL, updated_at REAL, inventory_request_generation INTEGER DEFAULT 0, force_refresh INTEGER DEFAULT 0, last_error TEXT, stats_json TEXT DEFAULT '{}')")
        con.execute("INSERT INTO projects(root,paused,status,phase,retry_after,next_check_at,updated_at) VALUES ('done', 0, 'complete', 'complete', 0, 0, 0)")
    registry.resume()
    with closing(sqlite3.connect(registry.path)) as con:
        assert con.execute("SELECT status, phase FROM projects").fetchone() == ("complete", "complete")


def test_global_pause_resume_rechecks_paused_inventory_with_watcher(tmp_path):
    registry = Registry(tmp_path / "queue.sqlite")
    registry._watcher_active = True
    registry._db_maintenance_lock = threading.RLock()
    with closing(sqlite3.connect(registry.path)) as con, con:
        con.execute("""CREATE TABLE projects (
            root TEXT, paused INTEGER, status TEXT, phase TEXT, retry_after REAL,
            next_check_at REAL, updated_at REAL, inventory_request_generation INTEGER DEFAULT 0,
            force_refresh INTEGER DEFAULT 0, last_error TEXT, stats_json TEXT DEFAULT '{}')""")
        con.executemany("INSERT INTO projects(root,paused,status,phase,retry_after,next_check_at,updated_at) VALUES (?,0,?,?,7,123,0)",
                        [("done", "complete", "complete"), ("active", "running", "rag")])
    assert registry.pause()["success"]
    assert registry.resume()["success"]
    with closing(sqlite3.connect(registry.path)) as con:
        rows = con.execute("SELECT root,paused,status,phase,retry_after,next_check_at,inventory_request_generation,force_refresh FROM projects ORDER BY root").fetchall()
    assert rows[0][:5] == ("active", 0, "queued", "inventory", 0)
    assert rows[0][-2:] == (1, 1)
    assert rows[1][:5] == ("done", 0, "queued", "inventory", 0)
    assert rows[1][-2:] == (1, 1)
    with closing(sqlite3.connect(registry.path)) as con, con:
        con.execute("UPDATE projects SET status='error',retry_after=999,next_check_at=999 WHERE root='active'")
    assert registry.resume()["success"]
    with closing(sqlite3.connect(registry.path)) as con:
        retry, check = con.execute("SELECT retry_after,next_check_at FROM projects WHERE root='active'").fetchone()
    assert retry == 0 and check != 999


def test_scoped_resume_leaves_unpaused_complete_project_unchanged(tmp_path):
    registry = Registry(tmp_path / "queue.sqlite")
    registry._root = lambda root: root
    registry.status = lambda root=None: {"success": True}
    registry._db_maintenance_lock = threading.RLock()
    with closing(sqlite3.connect(registry.path)) as con, con:
        con.execute("""CREATE TABLE projects (
            root TEXT, paused INTEGER, status TEXT, phase TEXT, retry_after REAL,
            next_check_at REAL, updated_at REAL, last_requested_at REAL,
            inventory_request_generation INTEGER DEFAULT 0, force_refresh INTEGER DEFAULT 0, last_error TEXT)""")
        con.execute("INSERT INTO projects VALUES ('done',0,'complete','complete',7,123,1,2,4,0,NULL)")
        con.execute("ALTER TABLE projects ADD COLUMN stats_json TEXT DEFAULT '{}'")
    assert registry.resume("done")["success"]
    assert registry.retry_scopes == [("done",)]
    assert registry.invalidations == 1
    assert registry.rebalances == 0
    with closing(sqlite3.connect(registry.path)) as con:
        assert con.execute("SELECT root,paused,status,phase,retry_after,next_check_at,updated_at,last_requested_at,"
                           "inventory_request_generation,force_refresh,last_error FROM projects").fetchone() == (
                               "done", 0, "complete", "complete", 7, 123, 1, 2, 4, 0, None)
    assert registry.pause("done")["success"]
    with closing(sqlite3.connect(registry.path)) as con:
        assert con.execute("SELECT paused,status,phase FROM projects").fetchone() == (1, "complete", "complete")
    assert registry.resume("done")["success"]
    with closing(sqlite3.connect(registry.path)) as con:
        assert con.execute("SELECT paused,status,phase,retry_after,inventory_request_generation FROM projects").fetchone() == (0, "queued", "inventory", 0, 5)
    assert registry.rebalances == 1


def test_scoped_controls_reject_missing_and_cleanup_pending_projects(tmp_path):
    registry = Registry(tmp_path / "queue.sqlite")
    registry._root = lambda root: root
    registry._db_maintenance_lock = threading.RLock()
    registry.status = lambda root=None: {"success": True}
    with closing(sqlite3.connect(registry.path)) as con, con:
        con.execute("CREATE TABLE projects(root TEXT, paused INTEGER, status TEXT, phase TEXT, last_error TEXT, updated_at REAL)")
        con.execute("INSERT INTO projects VALUES ('pending',1,'error','inventory','project_cleanup_pending',1)")
    for action in (registry.pause, registry.resume, registry.cancel):
        assert action("missing")["error_code"] == "project_not_registered"
        assert action("pending")["error_code"] == "project_cleanup_pending"
    assert registry.rebalances == 0
    with closing(sqlite3.connect(registry.path)) as con:
        assert con.execute("SELECT paused,status,last_error FROM projects").fetchone() == (1, "error", "project_cleanup_pending")


def test_recheck_all_service_rejects_scoped_requests():
    from types import SimpleNamespace
    from unittest.mock import Mock

    service = SimpleNamespace(config={}, preprocessor=SimpleNamespace(start_exclusive=Mock(return_value={"success": True})))
    assert ServiceReviewMixin.preprocess(service, {"action": "recheck_all"})["status_code"] == 403
    assert ServiceReviewMixin.preprocess(service, {"action": "recheck_all", "root": "project"}, local_operator=True)["success"] is False
    service.preprocessor.start_exclusive.assert_not_called()
    assert ServiceReviewMixin.preprocess(service, {"action": "recheck_all"}, local_operator=True)["success"] is True
    service.preprocessor.start_exclusive.assert_called_once_with()
